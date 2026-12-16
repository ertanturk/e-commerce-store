"""Async persistence interfaces for telemetry sessions and events."""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.database.models.telemetry.telemetry_model import Event, Session


async def create_session(session: AsyncSession, record: Session) -> Session:
    """Create a telemetry session for an anonymous or authenticated visitor.

    Args:
        session: Database session for the insert.
        record: Session values including visitor and request metadata.

    Returns:
        The persisted telemetry session.
    """
    session.add(record)
    await session.flush()
    return record


async def get_session_by_token(
    session: AsyncSession, session_token: UUID, *, active_only: bool = True
) -> Session | None:
    """Find a telemetry session by its public session token.

    Args:
        session: Database session to query.
        session_token: Token provided by the ``X-Session-Token`` header.
        active_only: Whether ended sessions should be excluded.

    Returns:
        The matching session, or ``None`` when it is unavailable.
    """
    stmt = select(Session).where(Session.session_token == session_token)
    if active_only:
        stmt = stmt.where(Session.ended_at.is_(None))
    return await session.scalar(stmt)


async def link_session_person(
    session: AsyncSession, session_id: int, person_id: int
) -> Session | None:
    """Associate an anonymous session with a newly authenticated person.

    Args:
        session: Database session for the update.
        session_id: Session to associate.
        person_id: Authenticated person identifier.

    Returns:
        The updated session, or ``None`` when it cannot be linked.
    """
    stmt = (
        update(Session)
        .where(
            Session.session_id == session_id,
            Session.person_id.is_(None),
            Session.ended_at.is_(None),
        )
        .values(person_id=person_id)
        .returning(Session)
    )
    result = await session.execute(stmt)
    await session.flush()
    return result.scalar_one_or_none()


async def create_events(session: AsyncSession, events: list[Event]) -> int:
    """Persist a batch of telemetry events.

    Args:
        session: Database session for the event batch transaction.
        events: Event records to insert for one active session.

    Returns:
        The number of event records inserted.
    """
    if not events:
        return 0
    session.add_all(events)
    await session.flush()
    return len(events)


async def update_session_last_seen(
    session: AsyncSession, session_id: int, last_seen_at: datetime
) -> Session | None:
    """Advance a session's last-seen timestamp.

    Args:
        session: Database session for the update.
        session_id: Session to update.
        last_seen_at: UTC timestamp to record.

    Returns:
        The updated session, or ``None`` when it does not exist.
    """
    stmt = (
        update(Session)
        .where(
            Session.session_id == session_id,
            Session.ended_at.is_(None),
            Session.last_seen_at < last_seen_at,
        )
        .values(last_seen_at=last_seen_at)
        .returning(Session)
    )
    result = await session.execute(stmt)
    await session.flush()
    return result.scalar_one_or_none()


async def end_session(
    session: AsyncSession,
    session_token: UUID,
    *,
    person_id: int | None = None,
) -> Session | None:
    """Mark an active session ended and update its last-seen timestamp.

    Args:
        session: Database session for the update.
        session_token: Token identifying the session to end.
        person_id: Optional owner constraint for authenticated logout.

    Returns:
        The updated session, or ``None`` when it does not exist or is not owned
        by the requested person.
    """
    now = datetime.now(UTC)
    filters = [Session.session_token == session_token, Session.ended_at.is_(None)]
    if person_id is not None:
        filters.append(Session.person_id == person_id)
    stmt = (
        update(Session)
        .where(*filters)
        .values(ended_at=now, last_seen_at=now)
        .returning(Session)
    )
    result = await session.execute(stmt)
    await session.flush()
    return result.scalar_one_or_none()


async def list_sessions(
    session: AsyncSession,
    *,
    person_id: int | None = None,
    device_type: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    page: int = 1,
    limit: int = 20,
) -> tuple[list[tuple[Session, int]], int]:
    """List sessions with event counts and optional administrative filters.

    Args:
        session: Database session to query.
        person_id: Optional person filter.
        device_type: Optional device category filter.
        date_from: Optional inclusive lower bound for session start time.
        date_to: Optional inclusive upper bound for session start time.
        page: One-based result page.
        limit: Maximum results per page.

    Returns:
        Session and event-count rows with the total number of matches.
    """
    filters = []
    if person_id is not None:
        filters.append(Session.person_id == person_id)
    if device_type is not None:
        filters.append(Session.device_type == device_type)
    if date_from is not None:
        filters.append(Session.started_at >= date_from)
    if date_to is not None:
        filters.append(Session.started_at <= date_to)

    count_stmt = select(func.count(Session.session_id)).where(*filters)
    total = await session.scalar(count_stmt) or 0
    if total == 0:
        return [], 0

    event_counts_sq = (
        select(
            Event.session_id.label("session_id"),
            func.count(Event.event_id).label("event_count"),
        )
        .group_by(Event.session_id)
        .subquery()
    )

    offset = (page - 1) * limit
    stmt = (
        select(
            Session,
            func.coalesce(event_counts_sq.c.event_count, 0).label("event_count"),
        )
        .outerjoin(
            event_counts_sq,
            Session.session_id == event_counts_sq.c.session_id,
        )
        .where(*filters)
        .order_by(Session.started_at.desc(), Session.session_id.desc())
        .offset(offset)
        .limit(limit)
    )

    result = await session.execute(stmt)
    rows = [(row[0], row[1]) for row in result.all()]
    return rows, total


async def list_events(
    session: AsyncSession,
    *,
    session_token: UUID | None = None,
    person_id: int | None = None,
    event_type: str | None = None,
    product_id: int | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    page: int = 1,
    limit: int = 20,
) -> tuple[list[Event], int]:
    """List telemetry events with optional filters and pagination.

    Args:
        session: Database session to query.
        session_token: Optional public token for the telemetry session.
        person_id: Optional person filter.
        event_type: Optional event category filter.
        product_id: Optional product filter.
        date_from: Optional inclusive lower bound for occurrence time.
        date_to: Optional inclusive upper bound for occurrence time.
        page: One-based result page.
        limit: Maximum results per page.

    Returns:
        Matching event records and the total number of matches.
    """
    filters = []
    if session_token is not None:
        session_id = await session.scalar(
            select(Session.session_id).where(Session.session_token == session_token)
        )
        if session_id is None:
            return [], 0
        filters.append(Event.session_id == session_id)
    if person_id is not None:
        filters.append(Event.person_id == person_id)
    if event_type is not None:
        filters.append(Event.event_type == event_type)
    if product_id is not None:
        filters.append(Event.product_id == product_id)
    if date_from is not None:
        filters.append(Event.occurred_at >= date_from)
    if date_to is not None:
        filters.append(Event.occurred_at <= date_to)

    count_stmt = select(func.count(Event.event_id)).where(*filters)
    total = await session.scalar(count_stmt) or 0
    if total == 0:
        return [], 0

    offset = (page - 1) * limit
    stmt = (
        select(Event)
        .where(*filters)
        .order_by(Event.occurred_at.desc(), Event.event_id.desc())
        .offset(offset)
        .limit(limit)
    )

    result = await session.scalars(stmt)
    events = list(result.all())
    return events, total
