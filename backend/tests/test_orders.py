from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from src.api import dependencies
from src.api.services import orders as orders_service
from src.database.models.main.main_model import (
    CartItem,
    CouponUsage,
    Order,
    OrderItem,
    ProductVariant,
)
from src.database.repositories.main import order_repository
from src.main import app
from src.schemas.order import (
    CheckoutRequest,
    OrderCreatedResponse,
    OrderListQuery,
    UpdateOrderStatusRequest,
)
from src.utils.exceptions.exceptions import (
    ConflictException,
    ForbiddenException,
    InternalServerException,
    NotFoundException,
    UnauthorizedException,
)

NOW = datetime(2025, 1, 2, 3, 4, 5, tzinfo=UTC)


def _person(person_id: int = 7, role: str = "Customer") -> SimpleNamespace:
    return SimpleNamespace(person_id=person_id, role=role)


def _order(
    *, order_id: int = 11, person_id: int = 7, status: str = "Pending"
) -> SimpleNamespace:
    return SimpleNamespace(
        order_id=order_id,
        person_id=person_id,
        order_number="ORD-20250102-ABCDEF123456",
        status=status,
        subtotal=Decimal("30.00"),
        total_discount=Decimal("0.00"),
        total_kdv=Decimal("5.00"),
        shipping_cost=Decimal("0.00"),
        total_price=Decimal("30.00"),
        created_at=NOW,
        updated_at=NOW,
        shipping_address_snapshot="{}",
        billing_snapshot="{}",
    )


def _order_item() -> SimpleNamespace:
    return SimpleNamespace(
        order_item_id=23,
        variant_id=4,
        product_name_snapshot="Shirt",
        sku_snapshot="SKU-4",
        color_snapshot="Blue",
        size_snapshot="M",
        quantity=2,
        base_unit_price=Decimal("15.00"),
        unit_price=Decimal("15.00"),
        coupon_discount=Decimal("0.00"),
        kdv_rate=Decimal("20.00"),
        total_kdv=Decimal("5.00"),
        total_price=Decimal("30.00"),
    )


def _patch_person_lookup(
    monkeypatch: pytest.MonkeyPatch, person: SimpleNamespace
) -> None:
    async def lookup(*_: object) -> tuple[None, SimpleNamespace]:
        return None, person

    monkeypatch.setattr(orders_service, "get_valid_token_by_hash", lookup)


@pytest_asyncio.fixture
async def service(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> orders_service.OrdersService:
    _patch_person_lookup(monkeypatch, _person())
    return orders_service.OrdersService(
        db_session, SimpleNamespace(), SimpleNamespace(hash_token=lambda token: token)
    )


@pytest.mark.asyncio
async def test_admin_sales_summary_aggregates_paid_sales_and_seven_day_trend(
    service, monkeypatch
):
    _patch_person_lookup(monkeypatch, _person(role="Admin"))
    current = datetime.now(UTC).replace(tzinfo=None)
    product_result = SimpleNamespace(all=lambda: [("Studio lamp", 4)])
    trend_result = SimpleNamespace(all=lambda: [(current, Decimal("125.50"))])
    service.main_database = SimpleNamespace(
        scalar=AsyncMock(side_effect=[Decimal("125.50"), 1, 4]),
        execute=AsyncMock(side_effect=[product_result, trend_result]),
    )

    summary = await service.admin_sales_summary("admin-token")

    assert summary.paid_orders == 1
    assert summary.units_sold == 4
    assert summary.net_sales == Decimal("125.50")
    assert len(summary.daily_sales) == 7
    assert summary.daily_sales[-1].revenue == Decimal("125.50")
    assert summary.top_products[0].name == "Studio lamp"
    assert summary.top_products[0].units_sold == 4


@pytest.mark.parametrize(
    ("payload", "field"),
    [
        ({"shipping_address_id": "not-an-id"}, "shipping_address_id"),
        ({"shipping_address_id": 1, "coupon_code": "x" * 51}, "coupon_code"),
    ],
)
async def test_checkout_request_validation(
    payload: dict[str, object], field: str
) -> None:
    with pytest.raises(ValueError) as exc_info:
        CheckoutRequest.model_validate(payload)
    assert field in str(exc_info.value)


def test_order_list_query_validation() -> None:
    with pytest.raises(ValueError):
        OrderListQuery(page=0)
    with pytest.raises(ValueError):
        OrderListQuery(limit=101)
    with pytest.raises(ValueError):
        OrderListQuery(status="Unknown")


async def test_checkout_service_returns_persisted_contract_and_records_coupon_telemetry(
    service: orders_service.OrdersService,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(db_session, "scalar", AsyncMock(return_value=1))
    monkeypatch.setattr(db_session, "commit", AsyncMock())
    monkeypatch.setattr(db_session, "rollback", AsyncMock())
    created_order, created_item = _order(), _order_item()
    monkeypatch.setattr(
        orders_service,
        "checkout_order",
        AsyncMock(return_value=(created_order, [created_item], object())),
    )
    session = SimpleNamespace(session_id=51, person_id=None)
    events: list[list[object]] = []
    monkeypatch.setattr(
        orders_service, "get_session_by_token", AsyncMock(return_value=session)
    )
    monkeypatch.setattr(
        orders_service, "link_session_person", AsyncMock(return_value=session)
    )
    monkeypatch.setattr(
        orders_service,
        "create_events",
        AsyncMock(side_effect=lambda _db, batch: events.append(batch)),
    )
    monkeypatch.setattr(orders_service, "update_session_last_seen", AsyncMock())
    service.telemetry_database = SimpleNamespace(
        commit=AsyncMock(), rollback=AsyncMock()
    )

    response = await service.checkout(
        "valid-token",
        CheckoutRequest(shipping_address_id=3, coupon_code="SAVE"),
        UUID("00000000-0000-0000-0000-000000000051"),
    )

    assert response.order.order_id == 11
    assert response.order.status == "Pending"
    assert response.items[0].sku_snapshot == "SKU-4"
    assert [event.event_type for event in events[0]] == ["order_placed", "coupon_apply"]
    assert json.loads(events[0][1].metadata_json) == {"coupon_code": "SAVE"}
    orders_service.checkout_order.assert_awaited_once_with(
        db_session, 7, 3, "SAVE", use_billing_profile=False
    )
    service.telemetry_database.commit.assert_awaited_once()
    db_session.commit.assert_awaited_once()


async def test_checkout_rejects_unowned_address_before_repository_call(
    service: orders_service.OrdersService,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(db_session, "scalar", AsyncMock(return_value=None))
    monkeypatch.setattr(db_session, "rollback", AsyncMock())
    checkout = AsyncMock()
    monkeypatch.setattr(orders_service, "checkout_order", checkout)

    with pytest.raises(NotFoundException, match="Shipping address"):
        await service.checkout("token", CheckoutRequest(shipping_address_id=99))

    checkout.assert_not_awaited()
    db_session.rollback.assert_awaited_once()


async def test_checkout_empty_cart_or_unavailable_coupon_rolls_back(
    service: orders_service.OrdersService,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(db_session, "scalar", AsyncMock(return_value=1))
    monkeypatch.setattr(db_session, "rollback", AsyncMock())
    monkeypatch.setattr(orders_service, "checkout_order", AsyncMock(return_value=None))

    with pytest.raises(ConflictException, match="Cart is empty"):
        await service.checkout("token", CheckoutRequest(shipping_address_id=1))

    db_session.rollback.assert_awaited_once()


@pytest.mark.parametrize(
    ("failure", "expected", "message"),
    [
        (
            IntegrityError("insert", {}, RuntimeError("duplicate")),
            ConflictException,
            "Order could not be placed",
        ),
        (
            RuntimeError("database failure"),
            InternalServerException,
            "Failed to place order",
        ),
    ],
)
async def test_checkout_repository_errors_are_wrapped_and_rolled_back(
    service: orders_service.OrdersService,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    failure: Exception,
    expected: type[Exception],
    message: str,
) -> None:
    monkeypatch.setattr(db_session, "scalar", AsyncMock(return_value=1))
    monkeypatch.setattr(db_session, "rollback", AsyncMock())
    monkeypatch.setattr(
        orders_service, "checkout_order", AsyncMock(side_effect=failure)
    )

    with pytest.raises(expected, match=message):
        await service.checkout("token", CheckoutRequest(shipping_address_id=1))

    db_session.rollback.assert_awaited_once()


async def test_checkout_invalid_token_is_unauthorized(
    service: orders_service.OrdersService, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def no_person(*_: object) -> None:
        return None

    monkeypatch.setattr(orders_service, "get_valid_token_by_hash", no_person)
    with pytest.raises(UnauthorizedException, match="Invalid token"):
        await service.checkout("expired", CheckoutRequest(shipping_address_id=1))


async def test_list_orders_scopes_customer_and_calculates_pagination(
    service: orders_service.OrdersService, monkeypatch: pytest.MonkeyPatch
) -> None:
    listed = AsyncMock(return_value=([_order()], 21))
    monkeypatch.setattr(orders_service, "list_orders", listed)

    response = await service.list("token", OrderListQuery(page=2, limit=10))

    assert len(response.items) == 1
    assert response.pagination.model_dump() == {
        "page": 2,
        "limit": 10,
        "total_items": 21,
        "total_pages": 3,
    }
    listed.assert_awaited_once_with(
        service.main_database, person_id=7, status=None, page=2, limit=10
    )


async def test_customer_cannot_list_another_persons_orders(
    service: orders_service.OrdersService, monkeypatch: pytest.MonkeyPatch
) -> None:
    listed = AsyncMock()
    monkeypatch.setattr(orders_service, "list_orders", listed)

    with pytest.raises(ForbiddenException, match="another person's"):
        await service.list("token", OrderListQuery(person_id=8))

    listed.assert_not_awaited()


async def test_admin_can_filter_orders_for_any_person(
    service: orders_service.OrdersService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_person_lookup(monkeypatch, _person(role="Admin"))
    listed = AsyncMock(return_value=([], 0))
    monkeypatch.setattr(orders_service, "list_orders", listed)

    response = await service.list("token", OrderListQuery(person_id=8, status="Paid"))

    assert response.items == []
    assert response.pagination.total_pages == 0
    listed.assert_awaited_once_with(
        service.main_database, person_id=8, status="Paid", page=1, limit=20
    )


async def test_list_repository_failure_becomes_internal_error(
    service: orders_service.OrdersService, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        orders_service, "list_orders", AsyncMock(side_effect=RuntimeError("oops"))
    )
    with pytest.raises(InternalServerException, match="Failed to list orders"):
        await service.list("token", OrderListQuery())


async def test_get_order_allows_owner_and_maps_related_records(
    service: orders_service.OrdersService, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        orders_service,
        "get_order_details",
        AsyncMock(return_value=(_order(), [_order_item()], None, [], [])),
    )

    response = await service.get("token", 11)

    assert response.order.order_id == 11
    assert response.items[0].quantity == 2
    assert response.coupon_usage is None
    assert response.payments == []
    assert response.shipments == []


@pytest.mark.parametrize(
    ("details", "expected", "message"),
    [
        (None, NotFoundException, "Order not found"),
        (
            (_order(person_id=8), [], None, [], []),
            ForbiddenException,
            "does not belong",
        ),
    ],
)
async def test_get_order_not_found_and_ownership_errors(
    service: orders_service.OrdersService,
    monkeypatch: pytest.MonkeyPatch,
    details: object,
    expected: type[Exception],
    message: str,
) -> None:
    monkeypatch.setattr(
        orders_service, "get_order_details", AsyncMock(return_value=details)
    )
    with pytest.raises(expected, match=message):
        await service.get("token", 11)


async def test_admin_can_get_another_persons_order(
    service: orders_service.OrdersService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_person_lookup(monkeypatch, _person(role="Admin"))
    monkeypatch.setattr(
        orders_service,
        "get_order_details",
        AsyncMock(return_value=(_order(person_id=8), [], None, [], [])),
    )
    assert (await service.get("token", 11)).order.person_id == 8


async def test_cancel_only_accepts_pending_orders_and_rolls_back_conflict(
    service: orders_service.OrdersService,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(db_session, "scalar", AsyncMock(return_value=_order()))
    monkeypatch.setattr(db_session, "rollback", AsyncMock())
    cancel = AsyncMock(return_value=None)
    monkeypatch.setattr(orders_service, "cancel_order", cancel)

    with pytest.raises(ConflictException, match="current status"):
        await service.cancel("token", 11)

    cancel.assert_awaited_once_with(db_session, 11, 7)
    db_session.rollback.assert_awaited_once()


async def test_cancel_missing_and_foreign_orders_are_rejected(
    service: orders_service.OrdersService,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(db_session, "scalar", AsyncMock(return_value=None))
    monkeypatch.setattr(db_session, "rollback", AsyncMock())
    with pytest.raises(NotFoundException, match="Order not found"):
        await service.cancel("token", 11)

    monkeypatch.setattr(
        db_session, "scalar", AsyncMock(return_value=_order(person_id=8))
    )
    with pytest.raises(ForbiddenException, match="does not belong"):
        await service.cancel("token", 11)
    assert db_session.rollback.await_count == 2


async def test_admin_cancellation_does_not_apply_owner_filter(
    service: orders_service.OrdersService,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_person_lookup(monkeypatch, _person(role="Admin"))
    pending = _order(person_id=8)
    monkeypatch.setattr(db_session, "scalar", AsyncMock(return_value=pending))
    monkeypatch.setattr(db_session, "commit", AsyncMock())
    monkeypatch.setattr(db_session, "refresh", AsyncMock())
    updated = _order(person_id=8, status="Cancelled")
    cancel = AsyncMock(return_value=updated)
    monkeypatch.setattr(orders_service, "cancel_order", cancel)

    response = await service.cancel("token", 11)

    assert response.status == "Cancelled"
    cancel.assert_awaited_once_with(db_session, 11, None)
    db_session.commit.assert_awaited_once()
    db_session.refresh.assert_awaited_once_with(updated)


async def test_status_change_requires_admin(
    service: orders_service.OrdersService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    update = AsyncMock()
    monkeypatch.setattr(orders_service, "update_order_status", update)
    with pytest.raises(ForbiddenException, match="Admin role required"):
        await service.update_status(
            "token", 11, UpdateOrderStatusRequest(status="Paid")
        )
    update.assert_not_awaited()


async def test_admin_status_transition_commits_and_refreshes(
    service: orders_service.OrdersService,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_person_lookup(monkeypatch, _person(role="Admin"))
    updated = _order(status="Paid")
    monkeypatch.setattr(
        orders_service, "update_order_status", AsyncMock(return_value=updated)
    )
    monkeypatch.setattr(db_session, "commit", AsyncMock())
    monkeypatch.setattr(db_session, "refresh", AsyncMock())

    response = await service.update_status(
        "admin", 11, UpdateOrderStatusRequest(status="Paid")
    )

    assert response.model_dump() == {
        "order_id": 11,
        "status": "Paid",
        "updated_at": NOW,
    }
    db_session.commit.assert_awaited_once()
    db_session.refresh.assert_awaited_once_with(updated)


@pytest.mark.parametrize(
    ("exists", "expected", "message"),
    [
        (None, NotFoundException, "Order not found"),
        (11, ConflictException, "Invalid order status transition"),
    ],
)
async def test_admin_invalid_status_distinguishes_missing_from_transition(
    service: orders_service.OrdersService,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    exists: int | None,
    expected: type[Exception],
    message: str,
) -> None:
    _patch_person_lookup(monkeypatch, _person(role="Admin"))
    monkeypatch.setattr(
        orders_service, "update_order_status", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(db_session, "scalar", AsyncMock(return_value=exists))
    monkeypatch.setattr(db_session, "rollback", AsyncMock())

    with pytest.raises(expected, match=message):
        await service.update_status(
            "admin", 11, UpdateOrderStatusRequest(status="Shipped")
        )
    db_session.rollback.assert_awaited_once()


async def test_update_status_repository_failure_rolls_back(
    service: orders_service.OrdersService,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_person_lookup(monkeypatch, _person(role="Admin"))
    monkeypatch.setattr(
        orders_service,
        "update_order_status",
        AsyncMock(side_effect=RuntimeError("write failed")),
    )
    monkeypatch.setattr(db_session, "rollback", AsyncMock())

    with pytest.raises(InternalServerException, match="Failed to update order status"):
        await service.update_status(
            "admin", 11, UpdateOrderStatusRequest(status="Paid")
        )
    db_session.rollback.assert_awaited_once()


def _checkout_response() -> dict[str, object]:
    return {
        "order": {
            "order_id": 11,
            "person_id": 7,
            "order_number": "ORD-20250102-ABCDEF123456",
            "status": "Pending",
            "subtotal": 30.0,
            "total_discount": 0.0,
            "total_kdv": 5.0,
            "shipping_cost": 0.0,
            "total_price": 30.0,
            "created_at": "2025-01-02T03:04:05Z",
        },
        "items": [
            {
                "order_item_id": 23,
                "variant_id": 4,
                "product_name_snapshot": "Shirt",
                "sku_snapshot": "SKU-4",
                "color_snapshot": "Blue",
                "size_snapshot": "M",
                "quantity": 2,
                "base_unit_price": 15.0,
                "unit_price": 15.0,
                "coupon_discount": 0.0,
                "kdv_rate": 20.0,
                "total_kdv": 5.0,
                "total_price": 30.0,
            }
        ],
    }


@pytest_asyncio.fixture
async def http_orders_service(client: AsyncClient):
    class StubOrdersService:
        def __init__(self) -> None:
            self.checkout = AsyncMock(return_value=_checkout_response())
            self.list = AsyncMock(
                return_value={
                    "items": [],
                    "pagination": {
                        "page": 1,
                        "limit": 20,
                        "total_items": 0,
                        "total_pages": 0,
                    },
                }
            )
            self.get = AsyncMock(
                return_value={
                    "order": {
                        **_checkout_response()["order"],
                        "shipping_address_snapshot": "{}",
                        "billing_snapshot": "{}",
                        "updated_at": None,
                    },
                    "items": [],
                    "coupon_usage": None,
                    "payments": [],
                    "shipments": [],
                }
            )
            self.cancel = AsyncMock(
                return_value={
                    "order_id": 11,
                    "status": "Cancelled",
                    "updated_at": "2025-01-02T03:04:05Z",
                }
            )
            self.update_status = AsyncMock(
                return_value={
                    "order_id": 11,
                    "status": "Paid",
                    "updated_at": "2025-01-02T03:04:05Z",
                }
            )

    stub = StubOrdersService()
    previous = app.dependency_overrides.get(dependencies.get_orders_service)
    app.dependency_overrides[dependencies.get_orders_service] = lambda: stub
    try:
        yield stub
    finally:
        if previous is None:
            app.dependency_overrides.pop(dependencies.get_orders_service, None)
        else:
            app.dependency_overrides[dependencies.get_orders_service] = previous


async def test_orders_http_checkout_contract_and_session_header(
    client: AsyncClient, http_orders_service: object
) -> None:
    response = await client.post(
        "/api/v1/orders/checkout",
        headers={
            "Authorization": "Bearer raw-token",
            "X-Session-Token": "00000000-0000-0000-0000-000000000051",
        },
        json={"shipping_address_id": 3, "coupon_code": "SAVE"},
    )

    assert response.status_code == 201
    assert response.json() == _checkout_response()
    http_orders_service.checkout.assert_awaited_once()
    args = http_orders_service.checkout.await_args.args
    assert args[0] == "raw-token"
    assert args[1].shipping_address_id == 3
    assert args[2] == UUID("00000000-0000-0000-0000-000000000051")


async def test_orders_http_lists_gets_cancels_and_updates_contract(
    client: AsyncClient, http_orders_service: object
) -> None:
    headers = {"Authorization": "Bearer token"}
    listing = await client.get("/api/v1/orders?page=1&limit=20", headers=headers)
    detail = await client.get("/api/v1/orders/11", headers=headers)
    cancelled = await client.post("/api/v1/orders/11/cancel", headers=headers)
    updated = await client.patch(
        "/api/v1/orders/11/status", headers=headers, json={"status": "Paid"}
    )

    assert listing.status_code == 200
    assert listing.json() == {
        "items": [],
        "pagination": {"page": 1, "limit": 20, "total_items": 0, "total_pages": 0},
    }
    assert detail.status_code == 200
    assert detail.json()["order"]["order_id"] == 11
    assert detail.json()["coupon_usage"] is None
    assert cancelled.json() == {
        "order_id": 11,
        "status": "Cancelled",
        "updated_at": "2025-01-02T03:04:05Z",
    }
    assert updated.json()["status"] == "Paid"
    http_orders_service.list.assert_awaited_once()
    http_orders_service.get.assert_awaited_once_with("token", 11)
    http_orders_service.cancel.assert_awaited_once_with("token", 11)
    http_orders_service.update_status.assert_awaited_once()


async def test_orders_http_requires_bearer_and_valid_payload(
    client: AsyncClient, http_orders_service: object
) -> None:
    unauthorized = await client.post(
        "/api/v1/orders/checkout", json={"shipping_address_id": 1}
    )
    invalid = await client.post(
        "/api/v1/orders/checkout",
        headers={"Authorization": "Bearer token"},
        json={"shipping_address_id": 1, "coupon_code": "x" * 51},
    )

    assert unauthorized.status_code == 401
    assert unauthorized.json() == {"detail": "Bearer token is required"}
    assert invalid.status_code == 422
    http_orders_service.checkout.assert_not_awaited()


async def test_orders_http_propagates_domain_error_shape(
    client: AsyncClient, http_orders_service: object
) -> None:
    http_orders_service.cancel.side_effect = ConflictException("Pending only")
    response = await client.post(
        "/api/v1/orders/11/cancel", headers={"Authorization": "Bearer token"}
    )
    assert response.status_code == 409
    assert response.json() == {"detail": "Pending only"}


SQLITE_ORDERS_SCHEMA = (
    """CREATE TABLE "Person" (
            person_id INTEGER PRIMARY KEY, role TEXT NOT NULL, username TEXT NOT NULL,
            password_hash TEXT NOT NULL, first_name TEXT NOT NULL, middle_name TEXT,
            last_name TEXT NOT NULL, email TEXT NOT NULL, status TEXT NOT NULL,
            created_at TEXT DEFAULT (SYSUTCDATETIME()), updated_at TEXT
        )""",
    """CREATE TABLE "Address" (
        address_id INTEGER PRIMARY KEY, person_id INTEGER NOT NULL, title TEXT NOT NULL,
        recipient_name TEXT NOT NULL, recipient_phone TEXT NOT NULL,
        country TEXT NOT NULL, province TEXT NOT NULL, district TEXT NOT NULL,
        neighborhood TEXT NOT NULL, street TEXT NOT NULL, building_no TEXT NOT NULL,
        apartment_no TEXT, zip_code TEXT NOT NULL, is_default INTEGER NOT NULL
    )""",
    """CREATE TABLE "eArchive" (
        earchive_id INTEGER PRIMARY KEY, person_id INTEGER NOT NULL,
        customer_type TEXT NOT NULL, company_title TEXT, tc_no TEXT,
        tax_office TEXT, tax_number TEXT
    )""",
    """CREATE TABLE "Product" (
        product_id INTEGER PRIMARY KEY, category_id INTEGER NOT NULL, name TEXT NOT NULL,
        slug TEXT NOT NULL, description TEXT, is_active INTEGER NOT NULL,
        created_at TEXT DEFAULT (SYSUTCDATETIME()), updated_at TEXT
    )""",
    """CREATE TABLE "ProductVariant" (
        variant_id INTEGER PRIMARY KEY, product_id INTEGER NOT NULL, color TEXT,
        size TEXT, base_price NUMERIC NOT NULL, discount_price NUMERIC,
        kdv_rate NUMERIC NOT NULL, sku TEXT NOT NULL, stock INTEGER NOT NULL,
        is_active INTEGER NOT NULL, created_at TEXT DEFAULT (SYSUTCDATETIME()),
        updated_at TEXT
    )""",
    """CREATE TABLE "Cart" (
        cart_id INTEGER PRIMARY KEY, person_id INTEGER NOT NULL,
        created_at TEXT DEFAULT (SYSUTCDATETIME()), updated_at TEXT
    )""",
    """CREATE TABLE "CartItem" (
        cart_item_id INTEGER PRIMARY KEY, cart_id INTEGER NOT NULL,
        variant_id INTEGER NOT NULL, quantity INTEGER NOT NULL,
        added_at TEXT DEFAULT (SYSUTCDATETIME()), updated_at TEXT
    )""",
    """CREATE TABLE "Coupon" (
        coupon_id INTEGER PRIMARY KEY, code TEXT NOT NULL, name TEXT NOT NULL,
        description TEXT, discount_type TEXT NOT NULL, discount_value NUMERIC NOT NULL,
        max_discount NUMERIC, min_order_amount NUMERIC NOT NULL,
        usage_limit_total INTEGER, usage_limit_per_person INTEGER NOT NULL,
        valid_from TEXT NOT NULL, valid_until TEXT NOT NULL, is_active INTEGER NOT NULL,
        created_at TEXT DEFAULT (SYSUTCDATETIME()), updated_at TEXT
    )""",
    """CREATE TABLE "CouponUsage" (
        coupon_usage_id INTEGER PRIMARY KEY, coupon_id INTEGER NOT NULL,
        person_id INTEGER NOT NULL, order_id INTEGER NOT NULL,
        discount_applied NUMERIC NOT NULL, used_at TEXT DEFAULT (SYSUTCDATETIME())
    )""",
    """CREATE TABLE "Order" (
        order_id INTEGER PRIMARY KEY, person_id INTEGER NOT NULL, order_number TEXT NOT NULL,
        status TEXT NOT NULL, subtotal NUMERIC NOT NULL, total_discount NUMERIC NOT NULL,
        total_kdv NUMERIC NOT NULL, shipping_cost NUMERIC NOT NULL,
        total_price NUMERIC NOT NULL, shipping_address_snapshot TEXT NOT NULL,
        billing_snapshot TEXT NOT NULL, billing_tc_no TEXT, created_at TEXT DEFAULT (SYSUTCDATETIME()),
        updated_at TEXT
    )""",
    """CREATE TABLE "OrderItem" (
        order_item_id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL,
        variant_id INTEGER NOT NULL, product_name_snapshot TEXT NOT NULL,
        sku_snapshot TEXT NOT NULL, color_snapshot TEXT, size_snapshot TEXT,
        quantity INTEGER NOT NULL, base_unit_price NUMERIC NOT NULL,
        unit_price NUMERIC NOT NULL, coupon_discount NUMERIC NOT NULL DEFAULT 0,
        kdv_rate NUMERIC NOT NULL, total_kdv NUMERIC NOT NULL,
        total_price NUMERIC NOT NULL, created_at TEXT DEFAULT (SYSUTCDATETIME()),
        updated_at TEXT
    )""",
)


async def _create_sqlite_orders_schema(sqlite_engine: AsyncEngine) -> None:
    async with sqlite_engine.begin() as connection:
        for statement in SQLITE_ORDERS_SCHEMA:
            await connection.exec_driver_sql(statement)


async def _seed_sqlite_cart(
    db_session: AsyncSession,
    *,
    stock: int = 8,
    quantity: int = 2,
    with_coupon: bool = False,
    with_billing_profile: bool = True,
) -> None:
    await db_session.execute(
        text("""INSERT INTO Person
        (person_id, role, username, password_hash, first_name, middle_name,
         last_name, email, status)
        VALUES (7, 'Customer', 'buyer', 'hash', 'Test', NULL, 'Person',
                'buyer@example.test', 'Active')""")
    )
    await db_session.execute(
        text("""INSERT INTO Address VALUES
        (3, 7, 'Home', 'Test Person', '555', 'Türkiye', 'Istanbul', 'Kadikoy',
        'Moda', 'Main St', '1', NULL, '34700', 1)""")
    )
    if with_billing_profile:
        await db_session.execute(
            text("""INSERT INTO eArchive
            (earchive_id, person_id, customer_type, company_title, tc_no, tax_office, tax_number)
            VALUES (1, 7, 'Individual', NULL, '12345678901', NULL, NULL)""")
        )
    await db_session.execute(
        text("""INSERT INTO Product
        (product_id, category_id, name, slug, description, is_active)
        VALUES (1, 1, 'Shirt', 'shirt', NULL, 1)""")
    )
    await db_session.execute(
        text("""INSERT INTO ProductVariant
        (variant_id, product_id, color, size, base_price, discount_price,
         kdv_rate, sku, stock, is_active)
        VALUES (4, 1, 'Blue', 'M', 15.00, 12.00, 20.00, 'SKU-4', :stock, 1)"""),
        {"stock": stock},
    )
    await db_session.execute(
        text("INSERT INTO Cart (cart_id, person_id) VALUES (9, 7)")
    )
    await db_session.execute(
        text("""INSERT INTO CartItem (cart_item_id, cart_id, variant_id, quantity)
        VALUES (13, 9, 4, :quantity)"""),
        {"quantity": quantity},
    )
    if with_coupon:
        await db_session.execute(
            text("""INSERT INTO Coupon
            (coupon_id, code, name, discount_type, discount_value, max_discount,
             min_order_amount, usage_limit_total, usage_limit_per_person,
             valid_from, valid_until, is_active)
            VALUES (1, 'SAVE', 'Save ten percent', 'Percentage', 10, 5,
                    0, 10, 2, '2020-01-01 00:00:00', '2030-01-01 00:00:00', 1)""")
        )
    await db_session.commit()


async def test_sqlite_checkout_persists_snapshots_discount_and_stock(
    sqlite_engine: AsyncEngine,
    sqlite_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _create_sqlite_orders_schema(sqlite_engine)
    async with sqlite_session_factory() as session:
        await _seed_sqlite_cart(session, with_coupon=True)
        result = await order_repository.checkout_order(session, 7, 3, " save ")
        assert result is not None
        order, items, usage = result
        assert order.created_at is not None
        assert OrderCreatedResponse.model_validate(order).created_at == order.created_at
        assert order.status == "Pending"
        assert order.subtotal == Decimal("30.00")
        assert order.total_discount == Decimal("8.40")
        assert order.total_price == Decimal("21.60")
        assert (
            json.loads(order.shipping_address_snapshot)["recipient_name"]
            == "Test Person"
        )
        assert items[0].quantity == 2
        assert items[0].coupon_discount == Decimal("2.40")
        assert usage is not None
        await session.commit()

        assert await session.scalar(select(ProductVariant.stock)) == 6
        assert await session.scalar(select(func.count()).select_from(CartItem)) == 0
        assert await session.scalar(select(func.count()).select_from(Order)) == 1
        assert await session.scalar(select(func.count()).select_from(OrderItem)) == 1
        assert await session.scalar(select(func.count()).select_from(CouponUsage)) == 1


async def test_sqlite_checkout_without_billing_profile_uses_shipping_address_snapshot(
    sqlite_engine: AsyncEngine,
    sqlite_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _create_sqlite_orders_schema(sqlite_engine)
    async with sqlite_session_factory() as session:
        await _seed_sqlite_cart(session, with_billing_profile=False)

        result = await order_repository.checkout_order(session, 7, 3)

        assert result is not None
        order, _, _ = result
        assert json.loads(order.billing_snapshot) == {
            "customer_type": "Individual",
            "recipient_name": "Test Person",
            "recipient_phone": "555",
            "billing_address": {
                "country": "Türkiye",
                "province": "Istanbul",
                "district": "Kadikoy",
                "neighborhood": "Moda",
                "street": "Main St",
                "building_no": "1",
                "apartment_no": None,
                "zip_code": "34700",
            },
        }
        assert order.billing_tc_no is None
        await session.commit()


async def test_sqlite_checkout_with_selected_billing_profile_snapshots_profile(
    sqlite_engine: AsyncEngine,
    sqlite_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _create_sqlite_orders_schema(sqlite_engine)
    async with sqlite_session_factory() as session:
        await _seed_sqlite_cart(session)

        result = await order_repository.checkout_order(
            session, 7, 3, use_billing_profile=True
        )

        assert result is not None
        order, _, _ = result
        assert json.loads(order.billing_snapshot) == {
            "customer_type": "Individual",
            "company_title": None,
            "tax_office": None,
            "tax_number": None,
        }
        assert order.billing_tc_no == "12345678901"
        await session.commit()


@pytest.mark.parametrize(
    ("stock", "coupon"),
    [(1, None), (8, "MISSING")],
    ids=["insufficient-stock", "unknown-coupon"],
)
async def test_sqlite_checkout_prerequisite_failure_leaves_cart_and_stock_unchanged(
    sqlite_engine: AsyncEngine,
    sqlite_session_factory: async_sessionmaker[AsyncSession],
    stock: int,
    coupon: str | None,
) -> None:
    await _create_sqlite_orders_schema(sqlite_engine)
    async with sqlite_session_factory() as session:
        await _seed_sqlite_cart(session, stock=stock)
        result = await order_repository.checkout_order(session, 7, 3, coupon)
        assert result is None
        await session.rollback()
        assert await session.scalar(select(ProductVariant.stock)) == stock
        assert await session.scalar(select(func.count()).select_from(CartItem)) == 1
        assert await session.scalar(select(func.count()).select_from(Order)) == 0


async def test_sqlite_cancel_restores_stock_only_for_pending_orders(
    sqlite_engine: AsyncEngine,
    sqlite_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _create_sqlite_orders_schema(sqlite_engine)
    async with sqlite_session_factory() as session:
        await _seed_sqlite_cart(session)
        result = await order_repository.checkout_order(session, 7, 3)
        assert result is not None
        order, _, _ = result
        await session.commit()

        cancelled = await order_repository.cancel_order(session, order.order_id, 7)
        assert cancelled is not None
        assert cancelled.status == "Cancelled"
        await session.commit()
        assert await session.scalar(select(ProductVariant.stock)) == 8
        assert await order_repository.cancel_order(session, order.order_id, 7) is None
        await session.execute(
            text(
                "INSERT INTO CartItem (cart_item_id, cart_id, variant_id, quantity) VALUES (14, 9, 4, 2)"
            )
        )
        await session.commit()

        second = await order_repository.checkout_order(session, 7, 3)
        assert second is not None
        second_order, _, _ = second
        await session.commit()
        await session.execute(
            text("UPDATE \"Order\" SET status = 'Paid' WHERE order_id = :id"),
            {"id": second_order.order_id},
        )
        await session.commit()
        await session.refresh(second_order)
        assert (
            await order_repository.cancel_order(session, second_order.order_id, 7)
            is None
        )
        await session.rollback()
        assert await session.scalar(select(ProductVariant.stock)) == 6


async def test_sqlite_invalid_order_transition_does_not_change_status(
    sqlite_engine: AsyncEngine,
    sqlite_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _create_sqlite_orders_schema(sqlite_engine)
    async with sqlite_session_factory() as session:
        await _seed_sqlite_cart(session)
        result = await order_repository.checkout_order(session, 7, 3)
        assert result is not None
        order, _, _ = result
        await session.commit()

        assert (
            await order_repository.update_order_status(
                session, order.order_id, "Shipped"
            )
            is None
        )
        await session.rollback()
        assert await session.scalar(select(Order.status)) == "Pending"


async def test_sqlite_concurrent_checkout_and_order_read_are_consistent(
    sqlite_engine: AsyncEngine,
    sqlite_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Exercise SQLite's transaction/read behavior, not SQL Server row locks."""
    await _create_sqlite_orders_schema(sqlite_engine)
    async with sqlite_session_factory() as seed_session:
        await _seed_sqlite_cart(seed_session)

    async def checkout() -> int | None:
        async with sqlite_session_factory() as session:
            result = await order_repository.checkout_order(session, 7, 3)
            if result is None:
                await session.rollback()
                return None
            order, _, _ = result
            await session.commit()
            return order.order_id

    async def read_orders() -> list[Order]:
        async with sqlite_session_factory() as session:
            orders, _ = await order_repository.list_orders(session, person_id=7)
            return orders

    written_id, concurrent_read = await asyncio.gather(checkout(), read_orders())
    assert written_id is not None
    assert all(order.person_id == 7 for order in concurrent_read)
    async with sqlite_session_factory() as verify_session:
        persisted, total = await order_repository.list_orders(
            verify_session, person_id=7
        )
        assert total == 1
        assert persisted[0].order_id == written_id
        assert await verify_session.scalar(select(ProductVariant.stock)) == 6
