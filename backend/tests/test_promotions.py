from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import pytest_asyncio
from fastapi import status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from src.api.dependencies import get_promotions_service
from src.api.services import promotions as promotions_module
from src.api.services.promotions import PromotionsService
from src.database.models.main.main_model import Coupon, CouponUsage
from src.database.repositories.main import coupon_repository
from src.main import app
from src.schemas.common import PaginationResponse
from src.schemas.coupon import (
    CouponDetailResponse,
    CouponListQuery,
    CouponListResponse,
    CreateCouponRequest,
    UpdateCouponRequest,
    ValidateCouponRequest,
    ValidateCouponResponse,
)
from src.utils.exceptions.exceptions import (
    ConflictException,
    ForbiddenException,
    InternalServerException,
    NotFoundException,
    UnauthorizedException,
)

_NOW = datetime.now(UTC).replace(microsecond=0)


def coupon_record(
    coupon_id: int = 1,
    *,
    code: str = "SAVE10",
    valid_from: datetime | None = None,
    valid_until: datetime | None = None,
    **overrides: object,
) -> Coupon:
    values: dict[str, object] = {
        "coupon_id": coupon_id,
        "code": code,
        "name": "Save ten percent",
        "description": None,
        "discount_type": "Percentage",
        "discount_value": Decimal("10.00"),
        "max_discount": None,
        "min_order_amount": Decimal("0.00"),
        "usage_limit_total": None,
        "usage_limit_per_person": 1,
        "valid_from": valid_from or (_NOW - timedelta(days=1)),
        "valid_until": valid_until or (_NOW + timedelta(days=1)),
        "is_active": True,
        "created_at": _NOW.replace(tzinfo=None),
        "updated_at": None,
    }
    values.update(overrides)
    return Coupon(**values)


def create_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "code": "save10",
        "name": "Save ten percent",
        "discount_type": "Percentage",
        "discount_value": "10.00",
        "max_discount": "15.00",
        "min_order_amount": "20.00",
        "usage_limit_total": 10,
        "usage_limit_per_person": 1,
        "valid_from": "2030-01-01T00:00:00Z",
        "valid_until": "2031-01-01T00:00:00Z",
    }
    payload.update(overrides)
    return payload


def preview_response() -> ValidateCouponResponse:
    return ValidateCouponResponse(
        valid=True,
        code="SAVE10",
        discount_type="Percentage",
        discount_value=Decimal("10.00"),
        estimated_discount=Decimal("10.00"),
        final_items_total=Decimal("90.00"),
    )


@pytest_asyncio.fixture
async def promotions_service(db_session, monkeypatch):
    monkeypatch.setattr(db_session, "commit", AsyncMock())
    monkeypatch.setattr(db_session, "rollback", AsyncMock())
    monkeypatch.setattr(db_session, "refresh", AsyncMock())
    monkeypatch.setattr(db_session, "add", Mock())
    service = PromotionsService(db_session, jwt=SimpleNamespace(hash_token=AsyncMock()))
    service._get_authenticated_person = AsyncMock(
        return_value=SimpleNamespace(person_id=7, role="Customer")
    )
    service._get_admin_person = AsyncMock(
        return_value=SimpleNamespace(person_id=1, role="Admin")
    )
    return service


@pytest_asyncio.fixture
async def router_service(client):
    service = SimpleNamespace(
        coupon_validate=AsyncMock(return_value=preview_response()),
        coupons_get=AsyncMock(
            return_value=CouponListResponse(
                items=[],
                pagination=PaginationResponse(
                    page=1, limit=20, total_items=0, total_pages=0
                ),
            )
        ),
        coupons_post=AsyncMock(
            return_value=CouponDetailResponse(coupon=coupon_record())
        ),
        coupons_patch=AsyncMock(
            return_value=CouponDetailResponse(coupon=coupon_record())
        ),
    )
    previous = app.dependency_overrides.get(get_promotions_service)
    app.dependency_overrides[get_promotions_service] = lambda: service
    try:
        yield service
    finally:
        if previous is None:
            app.dependency_overrides.pop(get_promotions_service, None)
        else:
            app.dependency_overrides[get_promotions_service] = previous


@pytest_asyncio.fixture
async def coupon_tables(sqlite_engine: AsyncEngine):
    async with sqlite_engine.begin() as connection:
        await connection.run_sync(Coupon.__table__.create)
        await connection.run_sync(CouponUsage.__table__.create)
    return sqlite_engine


@pytest.mark.asyncio
async def test_coupon_preview_calculates_discount_without_redeeming(
    promotions_service, db_session, monkeypatch
):
    coupon = coupon_record()
    rows = [
        (
            SimpleNamespace(quantity=2),
            SimpleNamespace(base_price=Decimal("50.00"), discount_price=None),
            SimpleNamespace(product_id=3),
            None,
        )
    ]
    monkeypatch.setattr(
        promotions_module, "get_coupon_by_code", AsyncMock(return_value=coupon)
    )
    monkeypatch.setattr(
        promotions_module, "get_cart_details", AsyncMock(return_value=(None, rows))
    )
    monkeypatch.setattr(
        promotions_module,
        "validate_coupon_for_cart",
        AsyncMock(return_value=(coupon, Decimal("10.005"), Decimal("89.995"))),
    )

    response = await promotions_service.coupon_validate(
        "customer-token", ValidateCouponRequest(code="save10")
    )

    assert response.valid is True
    assert response.code == "SAVE10"
    assert response.estimated_discount == Decimal("10.01")
    assert response.final_items_total == Decimal("89.99")
    db_session.commit.assert_not_awaited()
    db_session.add.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("coupon", "cart", "validated", "exception", "detail"),
    [
        (None, None, None, NotFoundException, "Coupon code not found"),
        ("present", None, None, NotFoundException, "Cart not found"),
        (
            "present",
            (None, []),
            None,
            ConflictException,
            "Coupon cannot be applied to an empty cart",
        ),
        (
            "present",
            (
                None,
                [
                    (
                        SimpleNamespace(quantity=1),
                        SimpleNamespace(base_price=Decimal(20), discount_price=None),
                        SimpleNamespace(),
                        None,
                    )
                ],
            ),
            None,
            ConflictException,
            "Coupon is not valid for the current cart",
        ),
    ],
)
async def test_coupon_preview_rejects_invalid_cart_or_coupon(
    promotions_service,
    db_session,
    monkeypatch,
    coupon,
    cart,
    validated,
    exception,
    detail,
):
    monkeypatch.setattr(
        promotions_module,
        "get_coupon_by_code",
        AsyncMock(return_value=None if coupon is None else coupon_record()),
    )
    monkeypatch.setattr(
        promotions_module, "get_cart_details", AsyncMock(return_value=cart)
    )
    monkeypatch.setattr(
        promotions_module, "validate_coupon_for_cart", AsyncMock(return_value=validated)
    )

    with pytest.raises(exception, match=detail):
        await promotions_service.coupon_validate(
            "customer-token", ValidateCouponRequest(code="SAVE10")
        )

    db_session.rollback.assert_awaited_once()
    db_session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_coupon_preview_wraps_unexpected_repository_errors(
    promotions_service, db_session, monkeypatch
):
    monkeypatch.setattr(
        promotions_module,
        "get_coupon_by_code",
        AsyncMock(side_effect=RuntimeError("database unavailable")),
    )

    with pytest.raises(InternalServerException, match="Failed to validate coupon"):
        await promotions_service.coupon_validate(
            "customer-token", ValidateCouponRequest(code="SAVE10")
        )

    db_session.rollback.assert_awaited_once()


@pytest.mark.asyncio
async def test_admin_coupon_listing_maps_usage_and_pagination(
    promotions_service, monkeypatch
):
    coupon = coupon_record()
    monkeypatch.setattr(
        promotions_module,
        "list_coupons",
        AsyncMock(return_value=([(coupon, 3)], 21)),
    )

    response = await promotions_service.coupons_get(
        "admin-token", CouponListQuery(page=2, limit=10, is_active=True)
    )

    assert response.pagination.model_dump() == {
        "page": 2,
        "limit": 10,
        "total_items": 21,
        "total_pages": 3,
    }
    assert response.items[0].times_used == 3
    assert response.items[0].code == "SAVE10"
    promotions_module.list_coupons.assert_awaited_once()


@pytest.mark.asyncio
async def test_coupon_admin_operations_require_admin_role(
    promotions_service, monkeypatch
):
    monkeypatch.setattr(
        promotions_service,
        "_get_admin_person",
        PromotionsService._get_admin_person.__get__(
            promotions_service, PromotionsService
        ),
    )

    with pytest.raises(ForbiddenException, match="Admin role required"):
        await promotions_service.coupons_get("customer-token", CouponListQuery())

    promotions_service._get_authenticated_person.assert_awaited_once_with(
        "customer-token"
    )


@pytest.mark.asyncio
async def test_create_coupon_normalizes_code_and_commits(
    promotions_service, db_session, monkeypatch
):
    async def add_coupon(_session, coupon):
        coupon.coupon_id = 12
        coupon.is_active = True
        coupon.created_at = _NOW.replace(tzinfo=None)
        return coupon

    monkeypatch.setattr(
        promotions_module, "get_coupon_by_code", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(
        promotions_module, "create_coupon", AsyncMock(side_effect=add_coupon)
    )
    monkeypatch.setattr(db_session, "refresh", AsyncMock())
    monkeypatch.setattr(db_session, "commit", AsyncMock())

    response = await promotions_service.coupons_post(
        "admin-token", CreateCouponRequest(**create_payload())
    )

    assert response.coupon.coupon_id == 12
    assert response.coupon.code == "SAVE10"
    promotions_module.create_coupon.assert_awaited_once()
    db_session.refresh.assert_awaited_once()
    db_session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_create_coupon_rejects_duplicate_code(promotions_service, monkeypatch):
    monkeypatch.setattr(
        promotions_module,
        "get_coupon_by_code",
        AsyncMock(return_value=coupon_record()),
    )
    create = AsyncMock()
    monkeypatch.setattr(promotions_module, "create_coupon", create)

    with pytest.raises(ConflictException, match="already in use"):
        await promotions_service.coupons_post(
            "admin-token", CreateCouponRequest(**create_payload())
        )

    create.assert_not_awaited()


@pytest.mark.asyncio
async def test_create_coupon_translates_database_unique_conflict(
    promotions_service, db_session, monkeypatch
):
    monkeypatch.setattr(
        promotions_module, "get_coupon_by_code", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(
        promotions_module,
        "create_coupon",
        AsyncMock(side_effect=IntegrityError("insert", {}, RuntimeError("unique"))),
    )

    with pytest.raises(ConflictException, match="code or constraints are invalid"):
        await promotions_service.coupons_post(
            "admin-token", CreateCouponRequest(**create_payload())
        )

    db_session.rollback.assert_awaited_once()


@pytest.mark.asyncio
async def test_update_coupon_checks_merged_date_bounds(promotions_service, monkeypatch):
    existing = coupon_record(
        valid_from=datetime(2030, 1, 1), valid_until=datetime(2030, 2, 1)
    )
    monkeypatch.setattr(
        promotions_module, "get_coupon_by_id", AsyncMock(return_value=existing)
    )
    update = AsyncMock()
    monkeypatch.setattr(promotions_module, "update_coupon", update)

    with pytest.raises(ConflictException, match="valid_until must be later"):
        await promotions_service.coupons_patch(
            "admin-token",
            1,
            UpdateCouponRequest(valid_until=datetime(2029, 12, 31, tzinfo=UTC)),
        )

    update.assert_not_awaited()


@pytest.mark.asyncio
async def test_update_coupon_prevents_code_change_after_redemption(
    promotions_service, monkeypatch
):
    monkeypatch.setattr(
        promotions_module,
        "get_coupon_by_id",
        AsyncMock(return_value=coupon_record()),
    )
    monkeypatch.setattr(
        promotions_module, "get_coupon_usage_counts", AsyncMock(return_value=(1, 1))
    )
    update = AsyncMock()
    monkeypatch.setattr(promotions_module, "update_coupon", update)

    with pytest.raises(ConflictException, match="cannot change after redemption"):
        await promotions_service.coupons_patch(
            "admin-token", 1, UpdateCouponRequest(code="new-code")
        )

    update.assert_not_awaited()


@pytest.mark.asyncio
async def test_update_coupon_merges_bounds_and_persists_changes(
    promotions_service, db_session, monkeypatch
):
    existing = coupon_record()
    updated = coupon_record(name="Updated name")
    monkeypatch.setattr(
        promotions_module, "get_coupon_by_id", AsyncMock(return_value=existing)
    )
    update = AsyncMock(return_value=updated)
    monkeypatch.setattr(promotions_module, "update_coupon", update)
    monkeypatch.setattr(db_session, "refresh", AsyncMock())
    monkeypatch.setattr(db_session, "commit", AsyncMock())

    response = await promotions_service.coupons_patch(
        "admin-token", 1, UpdateCouponRequest(name="Updated name")
    )

    assert response.coupon.name == "Updated name"
    assert update.await_args.args[2] == {"name": "Updated name"}
    db_session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_update_coupon_rejects_explicit_null_required_values(
    promotions_service, monkeypatch
):
    monkeypatch.setattr(
        promotions_module,
        "get_coupon_by_id",
        AsyncMock(return_value=coupon_record()),
    )
    update = AsyncMock()
    monkeypatch.setattr(promotions_module, "update_coupon", update)

    with pytest.raises(ConflictException, match="name cannot be null"):
        await promotions_service.coupons_patch(
            "admin-token", 1, UpdateCouponRequest(name=None)
        )

    update.assert_not_awaited()


@pytest.mark.asyncio
async def test_sqlite_coupon_repository_persists_create_list_update_and_unique_code(
    coupon_tables, sqlite_session_factory
):
    async with sqlite_session_factory() as session:
        await coupon_repository.create_coupon(session, coupon_record(1, code="FIRST"))
        await session.commit()

        rows, total = await coupon_repository.list_coupons(session, page=1, limit=10)
        assert total == 1
        assert [(row.code, usage) for row, usage in rows] == [("FIRST", 0)]

        updated = await coupon_repository.update_coupon(session, 1, {"name": "Changed"})
        assert updated is not None
        await session.commit()
        assert (
            await coupon_repository.update_coupon(session, 999, {"name": "Missing"})
            is None
        )

        duplicate = coupon_record(2, code="FIRST")
        with pytest.raises(IntegrityError):
            await coupon_repository.create_coupon(session, duplicate)
        await session.rollback()

    async with sqlite_session_factory() as session:
        persisted = await coupon_repository.get_coupon_by_code(session, "FIRST")
        assert persisted is not None
        assert persisted.name == "Changed"


@pytest.mark.asyncio
async def test_coupon_preview_does_not_record_redemption_or_coupon_apply_telemetry(
    coupon_tables, db_session, monkeypatch
):
    coupon = coupon_record(6, code="PREVIEW")
    await coupon_repository.create_coupon(db_session, coupon)
    await db_session.commit()
    rows = [
        (
            SimpleNamespace(quantity=1),
            SimpleNamespace(base_price=Decimal("50.00"), discount_price=None),
            SimpleNamespace(product_id=1),
            None,
        )
    ]
    monkeypatch.setattr(
        promotions_module,
        "get_cart_details",
        AsyncMock(return_value=(None, rows)),
    )
    service = PromotionsService(db_session, jwt=SimpleNamespace(hash_token=AsyncMock()))
    service._get_authenticated_person = AsyncMock(
        return_value=SimpleNamespace(person_id=7, role="Customer")
    )

    response = await service.coupon_validate(
        "customer-token", ValidateCouponRequest(code="PREVIEW")
    )

    usage_total, _ = await coupon_repository.get_coupon_usage_counts(db_session, 6, 7)
    assert response.valid is True
    assert response.estimated_discount == Decimal("5.00")
    assert usage_total == 0


@pytest.mark.asyncio
async def test_sqlite_coupon_repository_preview_bounds_and_usage_limits(
    coupon_tables, sqlite_session_factory
):
    async with sqlite_session_factory() as session:
        coupon = coupon_record(
            5,
            code="BOUNDS",
            discount_value=Decimal("20.00"),
            max_discount=Decimal("10.00"),
            min_order_amount=Decimal("100.00"),
            usage_limit_per_person=1,
        )
        await coupon_repository.create_coupon(session, coupon)
        await session.commit()

        below_minimum = await coupon_repository.validate_coupon_for_cart(
            session, 7, "BOUNDS", Decimal("99.99")
        )
        assert below_minimum is None

        valid = await coupon_repository.validate_coupon_for_cart(
            session, 7, "BOUNDS", Decimal("100.00")
        )
        assert valid is not None
        assert valid[1] == Decimal("10.0000")
        assert valid[2] == Decimal("90.0000")

        future_start = datetime.now(UTC).replace(tzinfo=None) + timedelta(days=1)
        coupon.valid_from = future_start
        coupon.valid_until = future_start + timedelta(days=1)
        await session.commit()
        assert (
            await coupon_repository.validate_coupon_for_cart(
                session, 7, "BOUNDS", Decimal("100.00")
            )
            is None
        )

        coupon.valid_from = future_start - timedelta(days=2)
        coupon.valid_until = future_start - timedelta(days=1)
        await session.commit()
        assert (
            await coupon_repository.validate_coupon_for_cart(
                session, 7, "BOUNDS", Decimal("100.00")
            )
            is None
        )

        coupon.valid_until = _NOW + timedelta(days=1)
        coupon.is_active = False
        await session.commit()
        assert (
            await coupon_repository.validate_coupon_for_cart(
                session, 7, "BOUNDS", Decimal("100.00")
            )
            is None
        )


@pytest.mark.asyncio
async def test_sqlite_coupon_usage_limit_is_applied_to_preview(
    coupon_tables, sqlite_session_factory
):
    async with sqlite_session_factory() as session:
        coupon = coupon_record(
            8,
            code="ONCE",
            usage_limit_total=1,
            usage_limit_per_person=1,
        )
        await coupon_repository.create_coupon(session, coupon)
        session.add(
            CouponUsage(
                coupon_usage_id=1,
                coupon_id=8,
                person_id=7,
                order_id=70,
                discount_applied=Decimal("5.00"),
                used_at=_NOW.replace(tzinfo=None),
            )
        )
        await session.commit()

        same_person = await coupon_repository.validate_coupon_for_cart(
            session, 7, "ONCE", Decimal("50.00")
        )
        another_person = await coupon_repository.validate_coupon_for_cart(
            session, 9, "ONCE", Decimal("50.00")
        )

        assert same_person is None
        assert another_person is None


@pytest.mark.asyncio
async def test_sqlite_independent_coupon_updates_can_be_read_back_concurrently(
    coupon_tables, sqlite_session_factory
):
    async with sqlite_session_factory() as setup_session:
        await coupon_repository.create_coupon(
            setup_session, coupon_record(21, code="RACE")
        )
        await setup_session.commit()

    async def update_field(field: str, value: str) -> None:
        async with sqlite_session_factory() as session:
            await coupon_repository.update_coupon(session, 21, {field: value})
            await session.commit()

    await asyncio.gather(
        update_field("name", "Concurrent name"),
        update_field("description", "Concurrent description"),
    )

    async with sqlite_session_factory() as read_session:
        persisted = await coupon_repository.get_coupon_by_id(read_session, 21)
        assert persisted is not None
        assert persisted.name == "Concurrent name"
        assert persisted.description == "Concurrent description"


@pytest.mark.asyncio
async def test_coupon_preview_route_contract_and_normalized_input(
    client, router_service
):
    response = await client.post(
        "/api/v1/coupons/validate",
        headers={"Authorization": "Bearer sample-token"},
        json={"code": "save10"},
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.json() == {
        "valid": True,
        "code": "SAVE10",
        "discount_type": "Percentage",
        "discount_value": 10.0,
        "estimated_discount": 10.0,
        "final_items_total": 90.0,
    }
    router_service.coupon_validate.assert_awaited_once()
    assert router_service.coupon_validate.await_args.args[0] == "sample-token"
    assert router_service.coupon_validate.await_args.args[1].code == "SAVE10"


@pytest.mark.asyncio
async def test_coupon_router_create_list_update_status_and_response_contracts(
    client, router_service
):
    created = await client.post(
        "/api/v1/coupons",
        headers={"Authorization": "Bearer admin-token"},
        json=create_payload(),
    )
    listed = await client.get(
        "/api/v1/coupons?page=2&limit=5&is_active=true",
        headers={"Authorization": "Bearer admin-token"},
    )
    updated = await client.patch(
        "/api/v1/coupons/1",
        headers={"Authorization": "Bearer admin-token"},
        json={"name": "New name"},
    )

    assert created.status_code == status.HTTP_201_CREATED
    assert created.json()["coupon"]["code"] == "SAVE10"
    assert listed.status_code == status.HTTP_200_OK
    assert listed.json()["pagination"]["total_items"] == 0
    assert updated.status_code == status.HTTP_200_OK
    assert updated.json()["coupon"]["coupon_id"] == 1
    router_service.coupons_get.assert_awaited_once()
    query = router_service.coupons_get.await_args.args[1]
    assert (query.page, query.limit, query.is_active) == (2, 5, True)


@pytest.mark.asyncio
async def test_coupon_router_requires_bearer_token(client, router_service):
    response = await client.get("/api/v1/coupons")

    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    assert response.json() == {"detail": "Bearer token is required"}
    router_service.coupons_get.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "path", "payload", "status_code"),
    [
        ("post", "/api/v1/coupons/validate", {"code": ""}, 422),
        ("get", "/api/v1/coupons?page=0", None, 422),
        ("get", "/api/v1/coupons?limit=101", None, 422),
        (
            "post",
            "/api/v1/coupons",
            create_payload(discount_value="100.01"),
            422,
        ),
        (
            "post",
            "/api/v1/coupons",
            create_payload(discount_value="0"),
            422,
        ),
        (
            "post",
            "/api/v1/coupons",
            create_payload(max_discount="0"),
            422,
        ),
        (
            "post",
            "/api/v1/coupons",
            create_payload(min_order_amount="-0.01"),
            422,
        ),
        (
            "post",
            "/api/v1/coupons",
            create_payload(usage_limit_total=0),
            422,
        ),
        (
            "post",
            "/api/v1/coupons",
            create_payload(usage_limit_per_person=0),
            422,
        ),
        (
            "post",
            "/api/v1/coupons",
            create_payload(valid_until="2029-01-01T00:00:00Z"),
            422,
        ),
        ("patch", "/api/v1/coupons/not-an-id", {"name": "X"}, 422),
    ],
)
async def test_coupon_router_rejects_invalid_requests(
    client, router_service, method, path, payload, status_code
):
    response = await client.request(
        method,
        path,
        headers={"Authorization": "Bearer token"},
        json=payload,
    )

    assert response.status_code == status_code


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method_name", "exception", "expected_status"),
    [
        ("coupon_validate", UnauthorizedException("Invalid token"), 401),
        ("coupon_validate", NotFoundException("Coupon not found"), 404),
        ("coupon_validate", ConflictException("Coupon is not valid"), 409),
        ("coupons_get", ForbiddenException("Admin role required"), 403),
        ("coupons_post", ConflictException("Duplicate code"), 409),
        ("coupons_patch", NotFoundException("Coupon not found"), 404),
    ],
)
async def test_coupon_router_maps_domain_error_status_contracts(
    client, router_service, method_name, exception, expected_status
):
    getattr(router_service, method_name).side_effect = exception
    headers = {"Authorization": "Bearer token"}
    if method_name == "coupon_validate":
        response = await client.post(
            "/api/v1/coupons/validate", headers=headers, json={"code": "SAVE10"}
        )
    elif method_name == "coupons_get":
        response = await client.get("/api/v1/coupons", headers=headers)
    elif method_name == "coupons_post":
        response = await client.post(
            "/api/v1/coupons", headers=headers, json=create_payload()
        )
    else:
        response = await client.patch(
            "/api/v1/coupons/1", headers=headers, json={"name": "New name"}
        )

    assert response.status_code == expected_status
    assert "detail" in response.json()
