"""Unit and API tests for telemetry sessions, events, and admin reports.

The SQLite tables in this module intentionally model only the columns used by
telemetry persistence. They do not claim to reproduce SQL Server locking.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.api.dependencies import get_telemetry_service
from src.api.services import telemetry as telemetry_service_module
from src.api.services.telemetry import TelemetryService
from src.database.models.telemetry.telemetry_model import Event, Session
from src.main import app
from src.schemas.telemetry import (
    EventListQuery,
    RecordEventsRequest,
    SessionListQuery,
    StartSessionRequest,
)
from src.utils.exceptions.exceptions import (
    ConflictException,
    ForbiddenException,
    InternalServerException,
    NotFoundException,
    UnauthorizedException,
)

API = "/api/v1/telemetry"


@pytest.fixture
async def telemetry_tables(sqlite_engine):
    """Create the small SQLite-compatible schema required by telemetry ORM."""
    async with sqlite_engine.begin() as connection:
        await connection.execute(
            text(
                """
                CREATE TABLE "Session" (
                    session_id INTEGER PRIMARY KEY,
                    session_token CHAR(36) NOT NULL UNIQUE,
                    person_id INTEGER,
                    visitor_token CHAR(36),
                    ip_address VARCHAR(45),
                    user_agent VARCHAR(512),
                    device_type VARCHAR(20) NOT NULL,
                    landing_path VARCHAR(500) NOT NULL,
                    referrer_url VARCHAR(1000),
                    started_at DATETIME NOT NULL,
                    last_seen_at DATETIME NOT NULL,
                    ended_at DATETIME
                )
                """
            )
        )
        await connection.execute(
            text(
                """
                CREATE TABLE "Event" (
                    event_id INTEGER PRIMARY KEY,
                    session_id INTEGER NOT NULL,
                    person_id INTEGER,
                    event_type VARCHAR(50) NOT NULL,
                    page_url VARCHAR(500) NOT NULL,
                    category_id INTEGER,
                    product_id INTEGER,
                    variant_id INTEGER,
                    order_id INTEGER,
                    search_query VARCHAR(255),
                    metadata_json TEXT,
                    occurred_at DATETIME NOT NULL,
                    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
        )


@pytest.fixture
def token_people(monkeypatch):
    """Replace main-database token lookup with a deterministic token map."""
    people = {
        "customer-token": SimpleNamespace(person_id=101, role="Customer"),
        "other-customer-token": SimpleNamespace(person_id=202, role="Customer"),
        "admin-token": SimpleNamespace(person_id=303, role="Admin"),
    }

    async def lookup(_database, token_hash):
        person = people.get(token_hash)
        return (object(), person) if person is not None else None

    monkeypatch.setattr(telemetry_service_module, "get_valid_token_by_hash", lookup)
    return people


@pytest.fixture
def jwt_provider():
    return SimpleNamespace(hash_token=lambda token: token)


@pytest.fixture
async def telemetry_service(db_session, telemetry_tables, token_people, jwt_provider):
    return TelemetryService(db_session, db_session, jwt_provider)


@pytest.fixture
async def telemetry_router_override(
    client: AsyncClient,
    sqlite_session_factory: async_sessionmaker[AsyncSession],
    telemetry_tables,
    token_people,
    jwt_provider,
):
    """Override the router's TelemetryService dependency with SQLite sessions."""
    missing = object()
    previous = app.dependency_overrides.get(get_telemetry_service, missing)

    async def provide_telemetry_service():
        async with (
            sqlite_session_factory() as telemetry_database,
            sqlite_session_factory() as main_database,
        ):
            yield TelemetryService(telemetry_database, main_database, jwt_provider)

    app.dependency_overrides[get_telemetry_service] = provide_telemetry_service
    try:
        yield client
    finally:
        if previous is missing:
            app.dependency_overrides.pop(get_telemetry_service, None)
        else:
            app.dependency_overrides[get_telemetry_service] = previous


async def _start(
    service: TelemetryService,
    *,
    raw_token: str | None = None,
    visitor_token: UUID | None = None,
    device_type: str = "Desktop",
    landing_path: str = "/",
):
    return await service.start_session(
        StartSessionRequest(
            visitor_token=visitor_token,
            device_type=device_type,
            landing_path=landing_path,
        ),
        raw_token=raw_token,
        ip_address="192.0.2.10",
        user_agent="pytest-agent/1.0",
    )


def _event_payload(event_type: str = "page_view", **overrides):
    event = {"event_type": event_type, "page_url": "/products/42"}
    event.update(overrides)
    return {"events": [event]}


async def _session_row(sqlite_session_factory, session_token: UUID) -> Session | None:
    async with sqlite_session_factory() as session:
        return await telemetry_service_module.get_session_by_token(
            session, session_token
        )


async def test_start_session_persists_anonymous_request_metadata(
    telemetry_service: TelemetryService,
):
    visitor_token = uuid4()
    result = await _start(telemetry_service, visitor_token=visitor_token)

    assert result.session.session_id > 0
    assert result.session.person_id is None
    assert result.session.session_token
    persisted = await telemetry_service.telemetry_database.get(
        Session, result.session.session_id
    )
    assert persisted is not None
    assert persisted.visitor_token == visitor_token
    assert persisted.ip_address == "192.0.2.10"
    assert persisted.user_agent == "pytest-agent/1.0"
    assert persisted.device_type == "Desktop"
    assert persisted.landing_path == "/"
    assert persisted.started_at == persisted.last_seen_at


async def test_start_session_resolves_authenticated_person(
    telemetry_service: TelemetryService,
):
    result = await _start(telemetry_service, raw_token="customer-token")

    assert result.session.person_id == 101


async def test_start_session_rejects_invalid_bearer_token(
    telemetry_service: TelemetryService,
):
    with pytest.raises(UnauthorizedException, match="Invalid token"):
        await _start(telemetry_service, raw_token="invalid-token")


async def test_event_batch_persists_metadata_timestamps_and_updates_last_seen(
    telemetry_service: TelemetryService,
):
    started = await _start(telemetry_service)
    occurred_at = datetime(2025, 1, 2, 3, 4, tzinfo=UTC)
    payload = RecordEventsRequest(
        events=[
            {
                "event_type": "search",
                "page_url": "/search?q=boots",
                "search_query": "boots",
                "metadata": {"campaign": "winter", "count": 2},
                "occurred_at": occurred_at,
            },
            {"event_type": "cart_add", "page_url": "/cart", "product_id": 42},
        ]
    )

    result = await telemetry_service.record_events(
        started.session.session_token, payload
    )
    persisted_session = await telemetry_service.telemetry_database.get(
        Session, started.session.session_id
    )
    rows = list(
        (
            await telemetry_service.telemetry_database.scalars(
                select(Event).order_by(Event.event_id)
            )
        ).all()
    )

    assert result.recorded_count == 2
    assert result.session_token == started.session.session_token
    assert persisted_session.last_seen_at >= persisted_session.started_at
    assert rows[0].person_id is None
    assert rows[0].search_query == "boots"
    assert rows[0].metadata_json == '{"campaign": "winter", "count": 2}'
    assert rows[0].occurred_at == datetime(2025, 1, 2, 3, 4)
    assert rows[1].product_id == 42


async def test_authenticated_event_links_anonymous_session_to_owner(
    telemetry_service: TelemetryService,
):
    started = await _start(telemetry_service)

    await telemetry_service.record_events(
        started.session.session_token,
        RecordEventsRequest(events=[{"event_type": "page_view", "page_url": "/"}]),
        raw_token="customer-token",
    )

    persisted = await telemetry_service.telemetry_database.get(
        Session, started.session.session_id
    )
    event = await telemetry_service.telemetry_database.scalar(select(Event))
    assert persisted.person_id == 101
    assert event.person_id == 101


@pytest.mark.parametrize(
    "event",
    [
        {"event_type": event_type, "page_url": "/"}
        for event_type in (
            "coupon_apply",
            "checkout_start",
            "order_placed",
            "payment_succeeded",
            "payment_failed",
            "login",
            "register",
            "logout",
        )
    ]
    + [
        {"event_type": "search", "page_url": "/search"},
        {"event_type": "page_view", "page_url": ""},
    ],
)
def test_event_request_rejects_server_only_or_invalid_client_events(event):
    with pytest.raises(ValueError):
        RecordEventsRequest(events=[event])


@pytest.mark.parametrize(
    "events", [[], [{"event_type": "page_view", "page_url": "/"}] * 51]
)
def test_event_batch_limits_are_enforced(events):
    with pytest.raises(ValueError):
        RecordEventsRequest(events=events)


async def test_record_events_rejects_missing_session(
    telemetry_service: TelemetryService,
):
    with pytest.raises(NotFoundException):
        await telemetry_service.record_events(
            uuid4(),
            RecordEventsRequest(events=[{"event_type": "page_view", "page_url": "/"}]),
        )


async def test_record_events_requires_owner_bearer_and_rejects_other_owner(
    telemetry_service: TelemetryService,
):
    started = await _start(telemetry_service, raw_token="customer-token")
    payload = RecordEventsRequest(
        events=[{"event_type": "page_view", "page_url": "/account"}]
    )

    with pytest.raises(UnauthorizedException):
        await telemetry_service.record_events(started.session.session_token, payload)
    with pytest.raises(ForbiddenException):
        await telemetry_service.record_events(
            started.session.session_token,
            payload,
            raw_token="other-customer-token",
        )

    persisted_events = await telemetry_service.telemetry_database.scalar(
        select(func.count(Event.event_id))
    )
    assert persisted_events == 0


async def test_end_anonymous_session_is_idempotently_not_found_on_repeat(
    telemetry_service: TelemetryService,
):
    started = await _start(telemetry_service)

    ended = await telemetry_service.end_session(started.session.session_token)

    assert ended.session_token == started.session.session_token
    assert ended.ended_at is not None
    with pytest.raises(NotFoundException):
        await telemetry_service.end_session(started.session.session_token)


async def test_end_linked_session_enforces_owner_and_allows_owner(
    telemetry_service: TelemetryService,
):
    started = await _start(telemetry_service, raw_token="customer-token")
    session_token = started.session.session_token

    with pytest.raises(UnauthorizedException):
        await telemetry_service.end_session(session_token)
    with pytest.raises(ForbiddenException):
        await telemetry_service.end_session(session_token, "other-customer-token")

    ended = await telemetry_service.end_session(session_token, "customer-token")
    assert ended.session_token == session_token
    assert ended.ended_at is not None
    with pytest.raises(NotFoundException):
        await telemetry_service.end_session(session_token, "customer-token")


async def test_end_database_failure_is_wrapped_and_keeps_session_active(
    telemetry_service: TelemetryService, monkeypatch
):
    started = await _start(telemetry_service)

    async def fail_end(*_args, **_kwargs):
        raise RuntimeError("end update failed")

    monkeypatch.setattr(telemetry_service_module, "end_session", fail_end)
    with pytest.raises(
        InternalServerException, match="Failed to end telemetry session"
    ):
        await telemetry_service.end_session(started.session.session_token)

    active = await telemetry_service_module.get_session_by_token(
        telemetry_service.telemetry_database, started.session.session_token
    )
    assert active is not None
    assert active.ended_at is None


async def test_admin_reports_filter_date_ranges_and_paginate(
    telemetry_service: TelemetryService,
):
    first = await _start(telemetry_service, device_type="Desktop", landing_path="/one")
    second = await _start(telemetry_service, device_type="Mobile", landing_path="/two")
    await telemetry_service.record_events(
        first.session.session_token,
        RecordEventsRequest(
            events=[
                {
                    "event_type": "product_view",
                    "page_url": "/products/1",
                    "product_id": 1,
                    "occurred_at": datetime(2025, 2, 1, tzinfo=UTC),
                },
                {
                    "event_type": "cart_add",
                    "page_url": "/cart",
                    "product_id": 1,
                    "occurred_at": datetime(2025, 2, 2, tzinfo=UTC),
                },
            ]
        ),
    )
    await telemetry_service.record_events(
        second.session.session_token,
        RecordEventsRequest(
            events=[
                {
                    "event_type": "page_view",
                    "page_url": "/two",
                    "occurred_at": datetime(2025, 2, 3, tzinfo=UTC),
                }
            ]
        ),
    )

    session_report = await telemetry_service.list_sessions(
        "admin-token",
        SessionListQuery(
            device_type="Desktop",
            date_from=datetime.now(UTC) - timedelta(days=1),
            date_to=datetime.now(UTC) + timedelta(days=1),
            page=1,
            limit=1,
        ),
    )
    event_report = await telemetry_service.list_events(
        "admin-token",
        EventListQuery(
            session_token=first.session.session_token,
            event_type="product_view",
            product_id=1,
            date_from=datetime(2025, 2, 1, tzinfo=UTC),
            date_to=datetime(2025, 2, 1, tzinfo=UTC),
        ),
    )

    assert [item.session_id for item in session_report.items] == [
        first.session.session_id
    ]
    assert session_report.items[0].event_count == 2
    assert session_report.pagination.total_items == 1
    assert session_report.pagination.total_pages == 1
    assert len(event_report.items) == 1
    assert event_report.items[0].event_type == "product_view"
    assert event_report.pagination.total_items == 1


async def test_admin_reports_reject_non_admin_and_invalid_token(
    telemetry_service: TelemetryService,
):
    with pytest.raises(ForbiddenException):
        await telemetry_service.list_sessions("customer-token", SessionListQuery())
    with pytest.raises(UnauthorizedException):
        await telemetry_service.list_events("bad-token", EventListQuery())


async def test_admin_report_date_range_conflict(
    telemetry_service: TelemetryService,
):
    with pytest.raises(ConflictException, match="date_from"):
        await telemetry_service.list_events(
            "admin-token",
            EventListQuery(
                date_from=datetime(2025, 3, 2, tzinfo=UTC),
                date_to=datetime(2025, 3, 1, tzinfo=UTC),
            ),
        )


async def test_router_starts_anonymous_and_authenticated_sessions_with_headers(
    telemetry_router_override: AsyncClient,
    sqlite_session_factory: async_sessionmaker[AsyncSession],
):
    visitor_token = uuid4()
    anonymous = await telemetry_router_override.post(
        f"{API}/sessions",
        json={
            "visitor_token": str(visitor_token),
            "device_type": "Mobile",
            "landing_path": "/sale",
            "referrer_url": "https://example.test/ad",
        },
        headers={"user-agent": "router-test/2.0"},
    )
    authenticated = await telemetry_router_override.post(
        f"{API}/sessions",
        json={"device_type": "Desktop", "landing_path": "/account"},
        headers={"Authorization": "Bearer customer-token"},
    )

    assert anonymous.status_code == 201
    assert authenticated.status_code == 201
    assert anonymous.json()["session"]["person_id"] is None
    assert authenticated.json()["session"]["person_id"] == 101
    anonymous_token = UUID(anonymous.json()["session"]["session_token"])
    persisted = await _session_row(sqlite_session_factory, anonymous_token)
    assert persisted.visitor_token == visitor_token
    assert persisted.ip_address == "127.0.0.1"
    assert persisted.user_agent == "router-test/2.0"
    assert persisted.referrer_url == "https://example.test/ad"


async def test_router_event_validation_and_required_session_header(
    telemetry_router_override: AsyncClient,
):
    no_header = await telemetry_router_override.post(
        f"{API}/events", json=_event_payload()
    )
    server_event = await telemetry_router_override.post(
        f"{API}/events",
        json=_event_payload("logout"),
        headers={"X-Session-Token": str(uuid4())},
    )
    missing_search_query = await telemetry_router_override.post(
        f"{API}/events",
        json=_event_payload("search"),
        headers={"X-Session-Token": str(uuid4())},
    )

    assert no_header.status_code == 422
    assert server_event.status_code == 422
    assert missing_search_query.status_code == 422


async def test_router_records_events_and_requires_bearer_for_linked_session(
    telemetry_router_override: AsyncClient,
    sqlite_session_factory: async_sessionmaker[AsyncSession],
):
    started = await telemetry_router_override.post(
        f"{API}/sessions",
        json={"device_type": "Desktop", "landing_path": "/account"},
        headers={"Authorization": "Bearer customer-token"},
    )
    session_token = started.json()["session"]["session_token"]
    event_headers = {"X-Session-Token": session_token}
    payload = _event_payload("page_view")

    missing_bearer = await telemetry_router_override.post(
        f"{API}/events", json=payload, headers=event_headers
    )
    wrong_owner = await telemetry_router_override.post(
        f"{API}/events",
        json=payload,
        headers={**event_headers, "Authorization": "Bearer other-customer-token"},
    )
    recorded = await telemetry_router_override.post(
        f"{API}/events",
        json=payload,
        headers={**event_headers, "Authorization": "Bearer customer-token"},
    )
    missing_session = await telemetry_router_override.post(
        f"{API}/events",
        json=payload,
        headers={"X-Session-Token": str(uuid4())},
    )

    assert missing_bearer.status_code == 401
    assert wrong_owner.status_code == 403
    assert recorded.status_code == 201
    assert recorded.json()["recorded_count"] == 1
    assert missing_session.status_code == 404
    persisted = await _session_row(sqlite_session_factory, UUID(session_token))
    assert persisted.person_id == 101


async def test_router_end_session_auth_ownership_repeat_and_statuses(
    telemetry_router_override: AsyncClient,
):
    anonymous = await telemetry_router_override.post(
        f"{API}/sessions", json={"device_type": "Bot", "landing_path": "/"}
    )
    anonymous_token = anonymous.json()["session"]["session_token"]
    ended = await telemetry_router_override.post(
        f"{API}/sessions/{anonymous_token}/end"
    )
    repeated = await telemetry_router_override.post(
        f"{API}/sessions/{anonymous_token}/end"
    )

    linked = await telemetry_router_override.post(
        f"{API}/sessions",
        json={"device_type": "Desktop", "landing_path": "/account"},
        headers={"Authorization": "Bearer customer-token"},
    )
    linked_token = linked.json()["session"]["session_token"]
    no_bearer = await telemetry_router_override.post(
        f"{API}/sessions/{linked_token}/end"
    )
    wrong_owner = await telemetry_router_override.post(
        f"{API}/sessions/{linked_token}/end",
        headers={"Authorization": "Bearer other-customer-token"},
    )
    owner_end = await telemetry_router_override.post(
        f"{API}/sessions/{linked_token}/end",
        headers={"Authorization": "Bearer customer-token"},
    )
    unknown = await telemetry_router_override.post(f"{API}/sessions/{uuid4()}/end")

    assert ended.status_code == 200
    assert ended.json()["session_token"] == anonymous_token
    assert ended.json()["ended_at"]
    assert repeated.status_code == 404
    assert no_bearer.status_code == 401
    assert wrong_owner.status_code == 403
    assert owner_end.status_code == 200
    assert unknown.status_code == 404


async def test_router_admin_auth_date_range_and_report_statuses(
    telemetry_router_override: AsyncClient,
):
    no_bearer = await telemetry_router_override.get(f"{API}/sessions")
    non_admin = await telemetry_router_override.get(
        f"{API}/events", headers={"Authorization": "Bearer customer-token"}
    )
    invalid_range = await telemetry_router_override.get(
        f"{API}/sessions",
        params={"date_from": "2025-03-02T00:00:00Z", "date_to": "2025-03-01T00:00:00Z"},
        headers={"Authorization": "Bearer admin-token"},
    )
    sessions = await telemetry_router_override.get(
        f"{API}/sessions", headers={"Authorization": "Bearer admin-token"}
    )
    events = await telemetry_router_override.get(
        f"{API}/events", headers={"Authorization": "Bearer admin-token"}
    )

    assert no_bearer.status_code == 401
    assert non_admin.status_code == 403
    assert invalid_range.status_code == 409
    assert sessions.status_code == 200
    assert sessions.json()["pagination"]["total_items"] == 0
    assert events.status_code == 200
    assert events.json()["pagination"]["total_items"] == 0


async def test_start_database_failure_rolls_back_and_is_wrapped(
    telemetry_service: TelemetryService, monkeypatch
):
    async def fail_create(_database, _record):
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(telemetry_service_module, "create_session", fail_create)

    with pytest.raises(InternalServerException, match="Failed to start"):
        await _start(telemetry_service)

    count = await telemetry_service.telemetry_database.scalar(
        select(func.count(Session.session_id))
    )
    assert count == 0


async def test_event_database_failure_rolls_back_entire_batch(
    telemetry_service: TelemetryService, monkeypatch
):
    started = await _start(telemetry_service)

    async def fail_create(_database, _events):
        raise RuntimeError("write failed")

    monkeypatch.setattr(telemetry_service_module, "create_events", fail_create)
    with pytest.raises(InternalServerException, match="Failed to record"):
        await telemetry_service.record_events(
            started.session.session_token,
            RecordEventsRequest(events=[{"event_type": "page_view", "page_url": "/"}]),
        )

    count = await telemetry_service.telemetry_database.scalar(
        select(func.count(Event.event_id))
    )
    assert count == 0


async def test_admin_database_failure_is_reported_as_internal_error(
    telemetry_service: TelemetryService, monkeypatch
):
    async def fail_list(*_args, **_kwargs):
        raise RuntimeError("report query failed")

    monkeypatch.setattr(telemetry_service_module, "list_sessions", fail_list)

    with pytest.raises(
        InternalServerException, match="Failed to list telemetry sessions"
    ):
        await telemetry_service.list_sessions("admin-token", SessionListQuery())


async def test_router_database_failure_returns_internal_server_status(
    telemetry_router_override: AsyncClient, monkeypatch
):
    async def fail_create(_database, _record):
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(telemetry_service_module, "create_session", fail_create)
    response = await telemetry_router_override.post(
        f"{API}/sessions", json={"device_type": "Desktop", "landing_path": "/"}
    )

    assert response.status_code == 500
    assert response.json()["detail"] == "Failed to start telemetry session"


async def test_concurrent_event_write_and_admin_read_are_consistent(
    sqlite_session_factory: async_sessionmaker[AsyncSession],
    telemetry_tables,
    token_people,
    jwt_provider,
):
    async with sqlite_session_factory() as database:
        started = await _start(TelemetryService(database, database, jwt_provider))
    session_token = started.session.session_token

    async def write_event():
        async with sqlite_session_factory() as database:
            service = TelemetryService(database, database, jwt_provider)
            return await service.record_events(
                session_token,
                RecordEventsRequest(
                    events=[{"event_type": "page_view", "page_url": "/concurrent"}]
                ),
            )

    async def read_events():
        async with sqlite_session_factory() as database:
            service = TelemetryService(database, database, jwt_provider)
            return await service.list_events("admin-token", EventListQuery())

    write_result, concurrent_read = await asyncio.gather(write_event(), read_events())

    async with sqlite_session_factory() as database:
        service = TelemetryService(database, database, jwt_provider)
        final_read = await service.list_events("admin-token", EventListQuery())

    assert write_result.recorded_count == 1
    assert concurrent_read.pagination.total_items in (0, 1)
    assert final_read.pagination.total_items == 1
    assert final_read.items[0].page_url == "/concurrent"
