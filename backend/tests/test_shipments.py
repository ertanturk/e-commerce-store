from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from starlette.requests import Request

from src.api.dependencies import get_shipments_service
from src.api.services import shipments as shipments_module
from src.api.services.shipments import ShipmentsService
from src.database.models.main.main_model import Base, Order, Person, Shipment
from src.database.repositories.main.shipment_repository import (
    list_shipments as repository_list_shipments,
)
from src.database.repositories.main.shipment_repository import (
    update_shipment as repository_update_shipment,
)
from src.main import app
from src.providers.shipping.base import ShipmentResponse as ProviderShipmentResponse
from src.schemas.shipment import (
    CreateShipmentRequest,
    CreateShipmentResponse,
    ShipmentListQuery,
    ShipmentListResponse,
    ShipmentWebhookResponse,
    UpdateShipmentRequest,
    UpdateShipmentResponse,
)
from src.utils.exceptions.exceptions import (
    ConflictException,
    ForbiddenException,
    InternalServerException,
    NotFoundException,
    UnauthorizedException,
)


class FakeVerifier:
    def __init__(self, valid: bool = True) -> None:
        self.valid = valid
        self.calls: list[tuple[bytes, str, str]] = []

    def verify(self, raw_payload: bytes, signature: str, payload_type: str) -> bool:
        self.calls.append((raw_payload, signature, payload_type))
        return self.valid


def make_service(
    db: object | None = None,
    verifier: object | None = None,
    provider: object | None = None,
) -> ShipmentsService:
    jwt = SimpleNamespace(hash_token=lambda token: f"hash:{token}")
    return ShipmentsService(
        db or AsyncMock(),
        jwt,  # type: ignore[arg-type]
        verifier or FakeVerifier(),  # type: ignore[arg-type]
        provider,  # type: ignore[arg-type]
    )


def shipment_record(
    *,
    shipment_id: int = 41,
    order_id: int = 7,
    type: str = "Outbound",
    status: str = "Preparing",
    tracking_number: str | None = "TRACK-41",
) -> Shipment:
    return Shipment(
        shipment_id=shipment_id,
        order_id=order_id,
        type=type,
        carrier="Parcel Co",
        tracking_number=tracking_number,
        tracking_url="https://carrier.test/track",
        status=status,
        shipped_at=None,
        delivered_at=None,
        created_at=datetime(2025, 1, 1, tzinfo=UTC),
        updated_at=None,
    )


def create_request(**overrides: object) -> CreateShipmentRequest:
    values: dict[str, object] = {
        "order_id": 7,
        "type": "Outbound",
        "carrier": "Parcel Co",
        "tracking_number": "TRACK-41",
        "tracking_url": "https://carrier.test/track",
        "items": [{"order_item_id": 22, "quantity": 2}],
    }
    values.update(overrides)
    return CreateShipmentRequest.model_validate(values)


async def authenticate_as(
    monkeypatch: pytest.MonkeyPatch,
    role: str = "Admin",
    person_id: int = 5,
) -> None:
    async def valid_token(_db: object, token_hash: str) -> tuple[object, Person]:
        assert token_hash == "hash:valid-token"
        return object(), Person(person_id=person_id, role=role)

    monkeypatch.setattr(shipments_module, "get_valid_token_by_hash", valid_token)


def raw_request(body: bytes) -> Request:
    delivered = False

    async def receive() -> dict[str, object]:
        nonlocal delivered
        if delivered:
            return {"type": "http.disconnect"}
        delivered = True
        return {"type": "http.request", "body": body, "more_body": False}

    return Request(
        {"type": "http", "method": "POST", "path": "/shipments/webhook"}, receive
    )


def order_record(order_id: int, person_id: int, status: str = "Paid") -> Order:
    now = datetime(2025, 1, 1, tzinfo=UTC)
    return Order(
        order_id=order_id,
        person_id=person_id,
        order_number=f"ORDER-{order_id}",
        status=status,
        subtotal=Decimal("20.00"),
        total_discount=Decimal("0.00"),
        total_kdv=Decimal("0.00"),
        shipping_cost=Decimal("0.00"),
        total_price=Decimal("20.00"),
        shipping_address_snapshot="{}",
        billing_snapshot="{}",
        billing_tc_no=None,
        created_at=now,
        updated_at=None,
    )


@pytest_asyncio.fixture
async def sqlite_shipment_store(sqlite_engine, sqlite_session_factory):
    """Create only portable tables used in these SQLite repository tests."""
    async with sqlite_engine.begin() as connection:
        await connection.run_sync(
            lambda sync_connection: Base.metadata.create_all(
                sync_connection, tables=[Order.__table__, Shipment.__table__]
            )
        )
    async with sqlite_session_factory() as session:
        session.add_all([order_record(7, 101), order_record(8, 202)])
        session.add_all(
            [
                shipment_record(shipment_id=41, order_id=7, tracking_number="TRACK-41"),
                shipment_record(shipment_id=42, order_id=8, tracking_number="TRACK-42"),
            ]
        )
        await session.commit()
    return sqlite_session_factory


@pytest.fixture
def override_shipments_service():
    previous = app.dependency_overrides.get(get_shipments_service)

    def override(service: object) -> None:
        app.dependency_overrides[get_shipments_service] = lambda: service

    yield override
    if previous is None:
        app.dependency_overrides.pop(get_shipments_service, None)
    else:
        app.dependency_overrides[get_shipments_service] = previous


@pytest.mark.asyncio
async def test_create_shipment_validates_order_items_and_persists(monkeypatch):
    await authenticate_as(monkeypatch)
    db = AsyncMock()
    db.scalar.return_value = 7
    db.scalars.return_value = SimpleNamespace(all=lambda: [22])
    record = shipment_record()
    item = SimpleNamespace(
        shipment_item_id=9, shipment_id=41, order_item_id=22, quantity=2
    )
    create_repository = AsyncMock(return_value=(record, [item]))
    monkeypatch.setattr(
        shipments_module, "create_shipment_with_items", create_repository
    )
    service = make_service(db)

    result = await service.create("valid-token", create_request())

    assert isinstance(result, CreateShipmentResponse)
    assert result.shipment.shipment_id == 41
    assert result.shipment.status == "Preparing"
    assert result.items[0].order_item_id == 22
    shipment_arg, items_arg = create_repository.await_args.args[1:]
    assert shipment_arg.order_id == 7
    assert shipment_arg.status == "Preparing"
    assert [(item.order_item_id, item.quantity) for item in items_arg] == [(22, 2)]
    db.commit.assert_awaited_once()
    db.refresh.assert_awaited_once_with(record)


@pytest.mark.asyncio
async def test_paid_order_creates_and_submits_outbound_shipment(monkeypatch):
    db = AsyncMock()
    db.scalar.side_effect = [order_record(7, 101), None]
    db.scalars.return_value = SimpleNamespace(
        all=lambda: [SimpleNamespace(order_item_id=22, quantity=2)]
    )
    shipment = shipment_record(tracking_number=None)
    shipment.tracking_url = None
    repository = AsyncMock(return_value=(shipment, []))
    monkeypatch.setattr(shipments_module, "create_shipment_with_items", repository)
    provider = SimpleNamespace(
        create_shipment=AsyncMock(
            return_value=ProviderShipmentResponse(
                tracking_number="MOCK-41",
                tracking_url="http://localhost:8001/track?tracking_number=MOCK-41",
            )
        )
    )
    service = make_service(db, provider=provider)

    result = await service.create_outbound_for_paid_order(7)

    assert result is shipment
    assert shipment.tracking_number == "MOCK-41"
    assert str(shipment.tracking_url).startswith("http://localhost:8001/track")
    repository.assert_awaited_once()
    db.commit.assert_awaited()
    provider.create_shipment.assert_awaited_once()
    provider_request = provider.create_shipment.await_args.args[0]
    assert provider_request.shipment_id == 41
    assert provider_request.tracking_number == "MOCK-41"
    assert (
        str(provider_request.callback_url)
        == "http://localhost:8000/api/v1/shipments/webhook"
    )


@pytest.mark.asyncio
async def test_paid_order_retries_existing_preparing_shipment(monkeypatch):
    db = AsyncMock()
    shipment = shipment_record()
    shipment.tracking_url = None
    db.scalar.side_effect = [order_record(7, 101), shipment]
    provider = SimpleNamespace(
        create_shipment=AsyncMock(
            return_value=ProviderShipmentResponse(
                tracking_number="TRACK-41",
                tracking_url="http://localhost:8001/track?tracking_number=TRACK-41",
            )
        )
    )
    repository = AsyncMock()
    monkeypatch.setattr(shipments_module, "create_shipment_with_items", repository)
    service = make_service(db, provider=provider)

    result = await service.create_outbound_for_paid_order(7)

    assert result is shipment
    repository.assert_not_awaited()
    provider.create_shipment.assert_awaited_once()


@pytest.mark.asyncio
async def test_admin_outbound_creation_submits_to_mock_when_url_is_missing(
    monkeypatch,
):
    await authenticate_as(monkeypatch)
    db = AsyncMock()
    shipment = shipment_record()
    shipment.tracking_url = None
    db.scalar.side_effect = [7, order_record(7, 101), shipment]
    db.scalars.return_value = SimpleNamespace(all=lambda: [22])
    repository = AsyncMock(return_value=(shipment, []))
    monkeypatch.setattr(shipments_module, "create_shipment_with_items", repository)
    provider = SimpleNamespace(
        create_shipment=AsyncMock(
            return_value=ProviderShipmentResponse(
                tracking_number="TRACK-41",
                tracking_url="http://localhost:8001/track?tracking_number=TRACK-41",
            )
        )
    )

    result = await make_service(db, provider=provider).create(
        "valid-token", create_request(tracking_url=None)
    )

    assert str(result.shipment.tracking_url).startswith("http://localhost:8001/track")
    provider.create_shipment.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("order_exists", "found_ids", "expected_detail"),
    [
        (None, [22], "Order not found"),
        (7, [], "Order items not found"),
        (7, [23], "Order item not found"),
    ],
)
async def test_create_shipment_rejects_missing_order_or_items(
    monkeypatch, order_exists, found_ids, expected_detail
):
    await authenticate_as(monkeypatch)
    db = AsyncMock()
    db.scalar.return_value = order_exists
    db.scalars.return_value = SimpleNamespace(all=lambda: found_ids)
    service = make_service(db)

    with pytest.raises(NotFoundException, match=expected_detail):
        await service.create("valid-token", create_request())

    db.rollback.assert_awaited_once()
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_create_shipment_conflict_and_integrity_error_roll_back(monkeypatch):
    await authenticate_as(monkeypatch)
    db = AsyncMock()
    db.scalar.return_value = 7
    db.scalars.return_value = SimpleNamespace(all=lambda: [22])
    service = make_service(db)

    monkeypatch.setattr(
        shipments_module, "create_shipment_with_items", AsyncMock(return_value=None)
    )
    with pytest.raises(ConflictException, match="order or quantity"):
        await service.create("valid-token", create_request())
    db.rollback.assert_awaited_once()

    db.reset_mock()
    duplicate = IntegrityError("insert shipment", {}, RuntimeError("unique index"))
    monkeypatch.setattr(
        shipments_module,
        "create_shipment_with_items",
        AsyncMock(side_effect=duplicate),
    )
    with pytest.raises(ConflictException, match="Duplicate shipment"):
        await service.create("valid-token", create_request())
    db.rollback.assert_awaited_once()
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_create_shipment_rolls_back_unexpected_repository_failure(monkeypatch):
    await authenticate_as(monkeypatch)
    db = AsyncMock()
    db.scalar.return_value = 7
    db.scalars.return_value = SimpleNamespace(all=lambda: [22])
    monkeypatch.setattr(
        shipments_module,
        "create_shipment_with_items",
        AsyncMock(side_effect=RuntimeError("storage unavailable")),
    )

    with pytest.raises(InternalServerException, match="Failed to create shipment"):
        await make_service(db).create("valid-token", create_request())
    db.rollback.assert_awaited_once()


@pytest.mark.asyncio
async def test_create_and_update_require_valid_admin_token(monkeypatch):
    async def no_token(_db: object, _token_hash: str) -> None:
        return None

    monkeypatch.setattr(shipments_module, "get_valid_token_by_hash", no_token)
    service = make_service()
    with pytest.raises(UnauthorizedException):
        await service.create("valid-token", create_request())
    with pytest.raises(UnauthorizedException):
        await service.update("valid-token", 41, UpdateShipmentRequest(carrier="New"))

    await authenticate_as(monkeypatch, role="Customer")
    with pytest.raises(ForbiddenException, match="Admin role"):
        await service.create("valid-token", create_request())
    with pytest.raises(ForbiddenException, match="Admin role"):
        await service.update("valid-token", 41, UpdateShipmentRequest(carrier="New"))


@pytest.mark.asyncio
async def test_webhook_verifies_exact_raw_bytes_before_parsing(monkeypatch):
    raw = b'{ "tracking_number" : "TRACK-41", "status":"Shipped" }'
    verifier = FakeVerifier()
    db = AsyncMock()
    current = shipment_record()
    updated = shipment_record(status="Shipped")
    updated_order = SimpleNamespace(status="Shipped")
    lookup = AsyncMock(return_value=current)
    update = AsyncMock(return_value=(updated, updated_order))
    monkeypatch.setattr(shipments_module, "get_shipment_by_tracking_number", lookup)
    monkeypatch.setattr(shipments_module, "update_shipment_from_webhook", update)

    result = await make_service(db, verifier).handle_webhook(raw_request(raw), "sig-1")

    assert verifier.calls == [(raw, "sig-1", "Shipment")]
    lookup.assert_awaited_once_with(db, "TRACK-41")
    update.assert_awaited_once()
    assert update.await_args.args[1:3] == ("TRACK-41", "Shipped")
    assert result.status == "Shipped"
    assert result.order_status == "Shipped"
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_webhook_rejects_missing_or_invalid_signature_before_repository(
    monkeypatch,
):
    lookup = AsyncMock()
    monkeypatch.setattr(shipments_module, "get_shipment_by_tracking_number", lookup)
    service = make_service(verifier=FakeVerifier(valid=False))

    with pytest.raises(ForbiddenException, match="signature"):
        await service.handle_webhook(raw_request(b"{}"), "bad-signature")
    with pytest.raises(ForbiddenException, match="signature"):
        await service.handle_webhook(raw_request(b"{}"), None)

    lookup.assert_not_awaited()


@pytest.mark.asyncio
async def test_signed_webhook_invalid_schema_returns_422(monkeypatch):
    verifier = FakeVerifier()
    lookup = AsyncMock()
    monkeypatch.setattr(shipments_module, "get_shipment_by_tracking_number", lookup)

    with pytest.raises(HTTPException) as exc_info:
        await make_service(verifier=verifier).handle_webhook(
            raw_request(b'{"tracking_number":"TRACK-41","status":"Flying"}'), "sig"
        )

    assert exc_info.value.status_code == 422
    assert exc_info.value.detail == "Invalid shipment webhook payload"
    assert verifier.calls[0][2] == "Shipment"
    lookup.assert_not_awaited()


@pytest.mark.asyncio
async def test_signed_webhook_missing_shipment_and_invalid_transition_roll_back(
    monkeypatch,
):
    db = AsyncMock()
    missing = AsyncMock(return_value=None)
    monkeypatch.setattr(shipments_module, "get_shipment_by_tracking_number", missing)
    service = make_service(db)
    with pytest.raises(NotFoundException, match="Shipment not found"):
        await service.handle_webhook(
            raw_request(b'{"tracking_number":"missing","status":"Shipped"}'), "sig"
        )
    db.rollback.assert_awaited_once()

    db.reset_mock()
    monkeypatch.setattr(
        shipments_module,
        "get_shipment_by_tracking_number",
        AsyncMock(return_value=shipment_record()),
    )
    monkeypatch.setattr(
        shipments_module, "update_shipment_from_webhook", AsyncMock(return_value=None)
    )
    with pytest.raises(ConflictException, match="status transition"):
        await service.handle_webhook(
            raw_request(b'{"tracking_number":"TRACK-41","status":"Delivered"}'), "sig"
        )
    db.rollback.assert_awaited_once()
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_webhook_unexpected_failure_rolls_back(monkeypatch):
    db = AsyncMock()
    monkeypatch.setattr(
        shipments_module,
        "get_shipment_by_tracking_number",
        AsyncMock(side_effect=RuntimeError("database unavailable")),
    )

    with pytest.raises(
        InternalServerException, match="Failed to process shipment webhook"
    ):
        await make_service(db).handle_webhook(
            raw_request(b'{"tracking_number":"TRACK-41","status":"Shipped"}'), "sig"
        )
    db.rollback.assert_awaited_once()


@pytest.mark.asyncio
async def test_update_rejects_empty_missing_and_duplicate_tracking(monkeypatch):
    await authenticate_as(monkeypatch)
    db = AsyncMock()
    service = make_service(db)

    with pytest.raises(ConflictException, match="At least one"):
        await service.update("valid-token", 41, UpdateShipmentRequest())
    db.commit.assert_not_awaited()

    monkeypatch.setattr(
        shipments_module, "update_shipment", AsyncMock(return_value=None)
    )
    with pytest.raises(NotFoundException, match="Shipment not found"):
        await service.update(
            "valid-token", 41, UpdateShipmentRequest(carrier="Parcel Co")
        )
    db.rollback.assert_awaited_once()

    db.reset_mock()
    monkeypatch.setattr(
        shipments_module,
        "update_shipment",
        AsyncMock(side_effect=IntegrityError("update", {}, RuntimeError("duplicate"))),
    )
    with pytest.raises(ConflictException, match="already in use"):
        await service.update(
            "valid-token", 41, UpdateShipmentRequest(tracking_number="USED")
        )
    db.rollback.assert_awaited_once()
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_update_applies_only_supplied_changes_and_commits(monkeypatch):
    await authenticate_as(monkeypatch)
    db = AsyncMock()
    record = shipment_record()
    update = AsyncMock(return_value=record)
    monkeypatch.setattr(shipments_module, "update_shipment", update)

    result = await make_service(db).update(
        "valid-token", 41, UpdateShipmentRequest(carrier="New Carrier")
    )

    assert isinstance(result, UpdateShipmentResponse)
    assert update.await_args.args[1:] == (41, {"carrier": "New Carrier"})
    db.commit.assert_awaited_once()
    db.refresh.assert_awaited_once_with(record)


@pytest.mark.asyncio
async def test_update_unexpected_failure_rolls_back(monkeypatch):
    await authenticate_as(monkeypatch)
    db = AsyncMock()
    monkeypatch.setattr(
        shipments_module,
        "update_shipment",
        AsyncMock(side_effect=RuntimeError("write failed")),
    )

    with pytest.raises(InternalServerException, match="Failed to update shipment"):
        await make_service(db).update(
            "valid-token", 41, UpdateShipmentRequest(carrier="New")
        )
    db.rollback.assert_awaited_once()


@pytest.mark.asyncio
async def test_customer_and_admin_visibility_persisted_in_sqlite(
    sqlite_shipment_store, monkeypatch
):
    customer_service = make_service()
    monkeypatch.setattr(
        customer_service,
        "_get_person",
        AsyncMock(return_value=Person(person_id=101, role="Customer")),
    )
    async with sqlite_shipment_store() as session:
        customer_service.main_database = session
        customer_result = await customer_service.list(
            "customer-token", ShipmentListQuery()
        )
        assert [item.shipment_id for item in customer_result.items] == [41]
        assert customer_result.pagination.total_items == 1

    admin_service = make_service()
    monkeypatch.setattr(
        admin_service,
        "_get_person",
        AsyncMock(return_value=Person(person_id=999, role="Admin")),
    )
    async with sqlite_shipment_store() as session:
        admin_service.main_database = session
        admin_result = await admin_service.list("admin-token", ShipmentListQuery())
        assert {item.shipment_id for item in admin_result.items} == {41, 42}
        assert admin_result.pagination.total_items == 2


@pytest.mark.asyncio
async def test_sqlite_webhook_status_transition_idempotency_and_order_sync(
    sqlite_shipment_store,
):
    verifier = FakeVerifier()
    async with sqlite_shipment_store() as session:
        service = make_service(session, verifier)
        shipped = await service.handle_webhook(
            raw_request(b'{"tracking_number":"TRACK-41","status":"Shipped"}'), "sig"
        )
        assert (shipped.status, shipped.order_status) == ("Shipped", "Shipped")

        repeated = await service.handle_webhook(
            raw_request(b'{"tracking_number":"TRACK-41","status":"Shipped"}'), "sig"
        )
        assert (repeated.status, repeated.order_status) == ("Shipped", "Shipped")

        delivered = await service.handle_webhook(
            raw_request(b'{"tracking_number":"TRACK-41","status":"Delivered"}'), "sig"
        )
        assert (delivered.status, delivered.order_status) == ("Delivered", "Delivered")
        stored = await session.get(Shipment, 41)
        order = await session.get(Order, 7)
        assert stored is not None and stored.delivered_at is not None
        assert order is not None and order.status == "Delivered"


@pytest.mark.asyncio
async def test_sqlite_admin_status_override_updates_shipment_and_order(
    sqlite_shipment_store, monkeypatch
):
    async with sqlite_shipment_store() as session:
        service = make_service(session)
        monkeypatch.setattr(
            service,
            "_get_admin",
            AsyncMock(return_value=Person(person_id=999, role="Admin")),
        )

        result = await service.update(
            "admin-token", 41, UpdateShipmentRequest(status="Shipped")
        )

        assert result.shipment.status == "Shipped"
        stored = await session.get(Shipment, 41)
        order = await session.get(Order, 7)
        assert stored is not None and stored.shipped_at is not None
        assert order is not None and order.status == "Shipped"


@pytest.mark.asyncio
async def test_sqlite_rejects_invalid_webhook_transition_without_persisting(
    sqlite_shipment_store,
):
    async with sqlite_shipment_store() as session:
        service = make_service(session, FakeVerifier())
        with pytest.raises(ConflictException, match="status transition"):
            await service.handle_webhook(
                raw_request(b'{"tracking_number":"TRACK-41","status":"Delivered"}'),
                "sig",
            )
        stored = await session.get(Shipment, 41)
        order = await session.get(Order, 7)
        assert stored is not None and stored.status == "Preparing"
        assert order is not None and order.status == "Paid"


@pytest.mark.asyncio
async def test_sqlite_concurrent_shipment_read_and_write_smoke(
    sqlite_shipment_store,
):
    factory = sqlite_shipment_store
    async with factory() as reader, factory() as writer:
        read_task = repository_list_shipments(reader, person_id=101)
        write_task = repository_update_shipment(
            writer, 41, {"tracking_url": "https://carrier.test/updated"}
        )
        results = await asyncio.gather(read_task, write_task)
        read_rows, read_total = results[0]
        updated = results[1]
        assert read_total == 1
        assert [row.shipment_id for row in read_rows] == [41]
        assert updated is not None
        await writer.commit()
    async with factory() as verify:
        stored = await verify.get(Shipment, 41)
        assert stored is not None
        assert stored.tracking_url == "https://carrier.test/updated"


@pytest.mark.asyncio
async def test_router_requires_bearer_for_admin_and_customer_routes(
    client, override_shipments_service
):
    service = SimpleNamespace(
        create=AsyncMock(),
        list=AsyncMock(),
        update=AsyncMock(),
        handle_webhook=AsyncMock(),
    )
    override_shipments_service(service)

    create_response = await client.post(
        "/api/v1/shipments",
        json={
            "order_id": 7,
            "type": "Outbound",
            "carrier": "Parcel Co",
            "items": [{"order_item_id": 22, "quantity": 1}],
        },
    )
    list_response = await client.get("/api/v1/shipments")
    update_response = await client.patch(
        "/api/v1/shipments/41", json={"carrier": "New"}
    )

    assert (
        create_response.status_code
        == list_response.status_code
        == update_response.status_code
        == 401
    )
    service.create.assert_not_awaited()
    service.list.assert_not_awaited()
    service.update.assert_not_awaited()


@pytest.mark.asyncio
async def test_router_validates_create_update_and_list_contracts(
    client, override_shipments_service
):
    service = SimpleNamespace(
        create=AsyncMock(),
        list=AsyncMock(),
        update=AsyncMock(),
        handle_webhook=AsyncMock(),
    )
    override_shipments_service(service)
    headers = {"Authorization": "Bearer valid-token"}

    invalid_create = await client.post(
        "/api/v1/shipments",
        headers=headers,
        json={"order_id": 7, "type": "Unknown", "carrier": "", "items": []},
    )
    invalid_update = await client.patch(
        "/api/v1/shipments/41", headers=headers, json={"carrier": ""}
    )
    invalid_query = await client.get("/api/v1/shipments?page=0", headers=headers)

    assert invalid_create.status_code == 422
    assert invalid_update.status_code == 422
    assert invalid_query.status_code == 422
    service.create.assert_not_awaited()
    service.update.assert_not_awaited()
    service.list.assert_not_awaited()


@pytest.mark.asyncio
async def test_router_passes_bearer_and_webhook_body_and_signature_header(
    client, override_shipments_service
):
    list_result = ShipmentListResponse(
        items=[],
        pagination={"page": 1, "limit": 20, "total_items": 0, "total_pages": 0},
    )
    webhook_result = ShipmentWebhookResponse(
        shipment_id=41,
        tracking_number="TRACK-41",
        status="Shipped",
        order_status="Shipped",
    )
    service = SimpleNamespace(
        create=AsyncMock(),
        list=AsyncMock(return_value=list_result),
        update=AsyncMock(),
        handle_webhook=AsyncMock(return_value=webhook_result),
    )
    override_shipments_service(service)
    headers = {"Authorization": "Bearer valid-token"}

    listed = await client.get("/api/v1/shipments?page=2&limit=5", headers=headers)
    raw_body = b'{ "tracking_number":"TRACK-41", "status":"Shipped" }'
    webhook = await client.post(
        "/api/v1/shipments/webhook",
        content=raw_body,
        headers={
            "Content-Type": "application/json",
            "X-Webhook-Signature": "signed-value",
        },
    )

    assert listed.status_code == 200
    service.list.assert_awaited_once()
    assert service.list.await_args.args[0] == "valid-token"
    assert service.list.await_args.args[1].page == 2
    assert service.list.await_args.args[1].limit == 5
    assert webhook.status_code == 200
    request, signature = service.handle_webhook.await_args.args
    assert await request.body() == raw_body
    assert signature == "signed-value"


@pytest.mark.asyncio
async def test_router_webhook_invalid_json_and_schema_are_422(
    client, override_shipments_service
):
    service = make_service(verifier=FakeVerifier())
    override_shipments_service(service)
    signature_header = {"X-Webhook-Signature": "signed-value"}

    invalid_json = await client.post(
        "/api/v1/shipments/webhook",
        content=b"not-json",
        headers={"Content-Type": "application/json", **signature_header},
    )
    invalid_schema = await client.post(
        "/api/v1/shipments/webhook",
        json={"tracking_number": "TRACK-41", "status": "Flying"},
        headers=signature_header,
    )

    assert invalid_json.status_code == 422
    assert invalid_schema.status_code == 422


def test_shipment_openapi_body_header_and_status_contracts():
    openapi = app.openapi()
    paths = openapi["paths"]
    webhook = paths["/api/v1/shipments/webhook"]["post"]
    assert webhook["requestBody"]["required"] is True
    assert "application/json" in webhook["requestBody"]["content"]
    assert webhook["requestBody"]["content"]["application/json"]["schema"][
        "required"
    ] == [
        "tracking_number",
        "status",
    ]
    signature_header = next(
        parameter
        for parameter in webhook["parameters"]
        if parameter["in"] == "header" and parameter["name"] == "X-Webhook-Signature"
    )
    assert signature_header["required"] is False
    assert "201" in paths["/api/v1/shipments"]["post"]["responses"]
    assert "422" in webhook["responses"]
    assert "200" in paths["/api/v1/shipments/{shipment_id}"]["patch"]["responses"]
