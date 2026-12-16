"""Telemetry session lifecycle, event ingestion, and admin reporting."""

import json
import logging
from datetime import UTC, datetime
from math import ceil
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from ...database.models.main.main_model import Person
from ...database.models.telemetry.telemetry_model import Event, Session
from ...database.repositories.main.person_repository import get_valid_token_by_hash
from ...database.repositories.telemetry.session_repository import (
    create_events,
    create_session,
    end_session,
    get_session_by_token,
    link_session_person,
    list_events,
    list_sessions,
    update_session_last_seen,
)
from ...schemas.common import PaginationResponse
from ...schemas.telemetry import (
    EndSessionResponse,
    EventItemResponse,
    EventListQuery,
    EventListResponse,
    RecordEventsRequest,
    RecordEventsResponse,
    SessionItemResponse,
    SessionListQuery,
    SessionListResponse,
    SessionStartedResponse,
    StartSessionRequest,
    StartSessionResponse,
)
from ...utils.exceptions.exceptions import (
    ConflictException,
    ForbiddenException,
    InternalServerException,
    NotFoundException,
    UnauthorizedException,
)
from ...utils.security.jwt import JWTTokenProvider

logger = logging.getLogger(__name__)


def _naive_utc(value: datetime) -> datetime:
    """Convert an aware timestamp to the naive UTC format used by SQL Server."""
    if value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


class TelemetryService:
    """Persist client activity and expose telemetry reports to administrators."""

    def __init__(
        self,
        telemetry_database: AsyncSession,
        main_database: AsyncSession,
        jwt: JWTTokenProvider,
    ) -> None:
        self.telemetry_database = telemetry_database
        self.main_database = main_database
        self.jwt = jwt

    async def start_session(
        self,
        payload: StartSessionRequest,
        *,
        raw_token: str | None,
        ip_address: str | None,
        user_agent: str | None,
    ) -> StartSessionResponse:
        """Start an anonymous or authenticated visitor session."""
        person_id: int | None = None
        if raw_token is not None:
            person_id = (await self._get_person(raw_token)).person_id
        now = datetime.now(UTC).replace(tzinfo=None)
        record = Session(
            session_token=uuid4(),
            person_id=person_id,
            visitor_token=payload.visitor_token,
            ip_address=ip_address,
            user_agent=user_agent,
            device_type=payload.device_type,
            landing_path=payload.landing_path,
            referrer_url=payload.referrer_url,
            started_at=now,
            last_seen_at=now,
        )
        try:
            await create_session(self.telemetry_database, record)
            await self.telemetry_database.commit()
            await self.telemetry_database.refresh(record)
            logger.info(
                "Telemetry session started", extra={"session_id": record.session_id}
            )
            return StartSessionResponse(
                session=SessionStartedResponse.model_validate(record)
            )
        except Exception as exc:
            await self.telemetry_database.rollback()
            logger.exception("Failed to start telemetry session")
            raise InternalServerException("Failed to start telemetry session") from exc

    async def record_events(
        self,
        session_token: UUID,
        payload: RecordEventsRequest,
        raw_token: str | None = None,
    ) -> RecordEventsResponse:
        """Validate session ownership and persist one event batch atomically."""
        person = await self._get_person(raw_token) if raw_token else None
        try:
            telemetry_session = await get_session_by_token(
                self.telemetry_database, session_token
            )
            if telemetry_session is None:
                raise NotFoundException("Active telemetry session not found")
            if telemetry_session.person_id is not None and person is None:
                raise UnauthorizedException(
                    "Bearer token is required for an account-linked session"
                )
            if person is not None and telemetry_session.person_id not in (
                None,
                person.person_id,
            ):
                raise ForbiddenException("Telemetry session belongs to another account")
            person_id = person.person_id if person else None
            if person is not None and telemetry_session.person_id is None:
                linked = await link_session_person(
                    self.telemetry_database,
                    telemetry_session.session_id,
                    person.person_id,
                )
                if linked is None:
                    raise ConflictException("Telemetry session could not be associated")

            events = [
                Event(
                    session_id=telemetry_session.session_id,
                    person_id=person_id,
                    event_type=item.event_type,
                    page_url=item.page_url,
                    category_id=item.category_id,
                    product_id=item.product_id,
                    variant_id=item.variant_id,
                    order_id=item.order_id,
                    search_query=item.search_query,
                    metadata_json=(
                        json.dumps(item.metadata, ensure_ascii=False, default=str)
                        if item.metadata is not None
                        else None
                    ),
                    occurred_at=_naive_utc(item.occurred_at)
                    if item.occurred_at
                    else datetime.now(UTC).replace(tzinfo=None),
                )
                for item in payload.events
            ]
            count = await create_events(self.telemetry_database, events)
            await update_session_last_seen(
                self.telemetry_database,
                telemetry_session.session_id,
                datetime.now(UTC).replace(tzinfo=None),
            )
            await self.telemetry_database.commit()
            logger.debug(
                "Telemetry event batch recorded",
                extra={
                    "session_id": telemetry_session.session_id,
                    "event_count": count,
                },
            )
            return RecordEventsResponse(
                recorded_count=count, session_token=session_token
            )
        except (
            ConflictException,
            ForbiddenException,
            NotFoundException,
            UnauthorizedException,
        ):
            await self.telemetry_database.rollback()
            raise
        except Exception as exc:
            await self.telemetry_database.rollback()
            logger.exception("Failed to record telemetry events")
            raise InternalServerException("Failed to record telemetry events") from exc

    async def end_session(
        self, session_token: UUID, raw_token: str | None = None
    ) -> EndSessionResponse:
        """End an anonymous session or an owned authenticated session.

        The session token is a bearer capability for anonymous sessions. Linked
        sessions additionally require a matching authenticated account.
        """
        try:
            active_session = await get_session_by_token(
                self.telemetry_database, session_token
            )
            if active_session is None:
                raise NotFoundException("Active telemetry session not found")

            person = await self._get_person(raw_token) if raw_token else None
            if active_session.person_id is not None:
                if person is None:
                    raise UnauthorizedException(
                        "Bearer token is required for an account-linked session"
                    )
                if person.person_id != active_session.person_id:
                    raise ForbiddenException(
                        "Telemetry session belongs to another account"
                    )

            record = await end_session(
                self.telemetry_database,
                session_token,
                person_id=active_session.person_id,
            )
            if record is None:
                raise NotFoundException("Active telemetry session not found")
            await self.telemetry_database.commit()
            logger.info(
                "Telemetry session ended", extra={"session_id": record.session_id}
            )
            if record.ended_at is None:
                raise InternalServerException("Session end timestamp was not saved")
            return EndSessionResponse(
                session_token=session_token,
                ended_at=record.ended_at,
            )
        except NotFoundException, ForbiddenException, UnauthorizedException:
            await self.telemetry_database.rollback()
            raise
        except Exception as exc:
            await self.telemetry_database.rollback()
            logger.exception("Failed to end telemetry session")
            raise InternalServerException("Failed to end telemetry session") from exc

    async def list_sessions(
        self, raw_token: str, query: SessionListQuery
    ) -> SessionListResponse:
        """Return paginated telemetry sessions to an administrator."""
        await self._get_admin(raw_token)
        self._validate_date_range(query.date_from, query.date_to)
        try:
            rows, total = await list_sessions(
                self.telemetry_database,
                person_id=query.person_id,
                device_type=query.device_type,
                date_from=_naive_utc(query.date_from) if query.date_from else None,
                date_to=_naive_utc(query.date_to) if query.date_to else None,
                page=query.page,
                limit=query.limit,
            )
            items = [
                SessionItemResponse(
                    session_id=record.session_id,
                    session_token=record.session_token,
                    person_id=record.person_id,
                    device_type=record.device_type,  # ty: ignore
                    landing_path=record.landing_path,
                    event_count=count,
                    started_at=record.started_at,
                    last_seen_at=record.last_seen_at,
                    ended_at=record.ended_at,
                )
                for record, count in rows
            ]
            return SessionListResponse(
                items=items,
                pagination=self._pagination(query.page, query.limit, total),
            )
        except Exception as exc:
            logger.exception("Failed to list telemetry sessions")
            raise InternalServerException("Failed to list telemetry sessions") from exc

    async def list_events(
        self, raw_token: str, query: EventListQuery
    ) -> EventListResponse:
        """Return paginated telemetry events to an administrator."""
        await self._get_admin(raw_token)
        self._validate_date_range(query.date_from, query.date_to)
        try:
            events, total = await list_events(
                self.telemetry_database,
                session_token=query.session_token,
                person_id=query.person_id,
                event_type=query.event_type,
                product_id=query.product_id,
                date_from=_naive_utc(query.date_from) if query.date_from else None,
                date_to=_naive_utc(query.date_to) if query.date_to else None,
                page=query.page,
                limit=query.limit,
            )
            return EventListResponse(
                items=[EventItemResponse.model_validate(event) for event in events],
                pagination=self._pagination(query.page, query.limit, total),
            )
        except Exception as exc:
            logger.exception("Failed to list telemetry events")
            raise InternalServerException("Failed to list telemetry events") from exc

    async def _get_person(self, raw_token: str) -> Person:
        try:
            token_person = await get_valid_token_by_hash(
                self.main_database, self.jwt.hash_token(raw_token)
            )
        except Exception as exc:
            logger.exception("Failed to validate telemetry access token")
            raise InternalServerException("Failed to validate access token") from exc
        if token_person is None:
            raise UnauthorizedException("Invalid token")
        return token_person[1]

    async def _get_admin(self, raw_token: str) -> Person:
        person = await self._get_person(raw_token)
        if person.role != "Admin":
            raise ForbiddenException("Admin role required")
        return person

    @staticmethod
    def _pagination(page: int, limit: int, total: int) -> PaginationResponse:
        return PaginationResponse(
            page=page,
            limit=limit,
            total_items=total,
            total_pages=ceil(total / limit) if total else 0,
        )

    @staticmethod
    def _validate_date_range(start: datetime | None, end: datetime | None) -> None:
        if (
            start is not None
            and end is not None
            and _naive_utc(start) > _naive_utc(end)
        ):
            raise ConflictException(
                "date_from must be earlier than or equal to date_to"
            )
