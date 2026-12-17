from __future__ import annotations

import asyncio
import hashlib
import hmac
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.api import dependencies
from src.api.services import payments as payments_module
from src.api.services.payments import PaymentsService
from src.main import app
from src.schemas.payment import (
    CreatePaymentRequest,
    PaymentListQuery,
    RefundPaymentRequest,
)
from src.utils.exceptions.exceptions import (
    ConflictException,
    ForbiddenException,
    InternalServerException,
    NotFoundException,
)
from src.utils.security.signature import SignatureVerifier

pytestmark = pytest.mark.asyncio


def make_payment(
    *,
    payment_id: int = 41,
    order_id: int = 12,
    status: str = "Pending",
    payment_type: str = "Charge",
    provider_txn_id: str | None = None,
    amount: Decimal = Decimal("45.50"),
    parent_payment_id: int | None = None,
) -> SimpleNamespace:
    from datetime import UTC, datetime

    return SimpleNamespace(
        payment_id=payment_id,
        order_id=order_id,
        parent_payment_id=parent_payment_id,
        provider_txn_id=provider_txn_id,
        type=payment_type,
        method="Credit Card",
        status=status,
        amount=amount,
        installment_count=1,
        failure_reason=None,
        paid_at=None,
        created_at=datetime.now(UTC),
    )


def make_order(*, order_id: int = 12, person_id: int = 7, status: str = "Pending"):
    return SimpleNamespace(
        order_id=order_id,
        person_id=person_id,
        status=status,
        total_price=Decimal("45.50"),
    )


def make_person(*, person_id: int = 7, role: str = "Customer"):
    return SimpleNamespace(person_id=person_id, role=role)


def make_service() -> PaymentsService:
    return PaymentsService(
        main_database=AsyncMock(spec=AsyncSession),
        telemetry_database=AsyncMock(spec=AsyncSession),
        jwt=SimpleNamespace(hash_token=Mock(return_value="hashed-token")),
        verifier=SimpleNamespace(verify=Mock(return_value=True)),
    )


def webhook_request(raw_body: bytes):
    from starlette.requests import Request

    async def receive():
        return {"type": "http.request", "body": raw_body, "more_body": False}

    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/payments/webhook",
            "headers": [],
            "query_string": b"",
        },
        receive,
    )


async def test_create_payment_creates_owned_pending_charge_and_calls_provider(
    monkeypatch,
):
    service = make_service()
    order = make_order()
    payment = make_payment()
    provider = SimpleNamespace(
        send_payment=AsyncMock(return_value="https://pay.test/go")
    )
    monkeypatch.setattr(
        service, "_get_authenticated_person", AsyncMock(return_value=make_person())
    )
    service.main_database.scalar.return_value = order
    create_charge = AsyncMock(return_value=payment)
    monkeypatch.setattr(payments_module, "create_charge_payment", create_charge)
    monkeypatch.setattr(
        payments_module, "get_payment_provider", Mock(return_value=provider)
    )

    response = await service.create_payment(
        "customer-token",
        CreatePaymentRequest(order_id=12, method="Credit Card", installment_count=3),
        return_url="https://shop.test/account/orders/12",
    )

    assert response.payment.payment_id == payment.payment_id
    assert response.gateway_redirect_url == "https://pay.test/go"
    create_charge.assert_awaited_once_with(
        service.main_database,
        order_id=12,
        person_id=7,
        method="Credit Card",
        installment_count=3,
    )
    provider.send_payment.assert_awaited_once()
    provider_request = provider.send_payment.await_args.kwargs["request"]
    assert str(provider_request.return_url) == "https://shop.test/account/orders/12"
    service.main_database.commit.assert_awaited_once()
    service.main_database.rollback.assert_not_awaited()


@pytest.mark.parametrize(
    ("order", "person", "exception_type"),
    [
        (None, make_person(), NotFoundException),
        (make_order(person_id=99), make_person(), ForbiddenException),
        (make_order(status="Paid"), make_person(), ConflictException),
    ],
)
async def test_create_payment_rejects_missing_foreign_or_nonpending_order(
    monkeypatch, order, person, exception_type
):
    service = make_service()
    monkeypatch.setattr(
        service, "_get_authenticated_person", AsyncMock(return_value=person)
    )
    service.main_database.scalar.return_value = order
    create_charge = AsyncMock()
    monkeypatch.setattr(payments_module, "create_charge_payment", create_charge)

    with pytest.raises(exception_type):
        await service.create_payment(
            "token", CreatePaymentRequest(order_id=12, method="Debit Card")
        )

    create_charge.assert_not_awaited()
    service.main_database.rollback.assert_awaited_once()


async def test_create_payment_rejects_invalid_request_installments():
    with pytest.raises(ValueError, match="installment_count must be 1"):
        CreatePaymentRequest(order_id=12, method="Debit Card", installment_count=2)


@pytest.mark.parametrize("existing_status", ["Pending", "Succeeded"])
async def test_create_payment_rejects_duplicate_active_charge(
    monkeypatch, existing_status
):
    service = make_service()
    monkeypatch.setattr(
        service, "_get_authenticated_person", AsyncMock(return_value=make_person())
    )
    service.main_database.scalar.return_value = make_order()

    async def repository_rejects_active_charge(*_args, **_kwargs):
        assert existing_status in {"Pending", "Succeeded"}

    create_charge = AsyncMock(side_effect=repository_rejects_active_charge)
    monkeypatch.setattr(payments_module, "create_charge_payment", create_charge)

    with pytest.raises(ConflictException, match="cannot accept another charge"):
        await service.create_payment(
            "token", CreatePaymentRequest(order_id=12, method="Credit Card")
        )

    create_charge.assert_awaited_once()
    service.main_database.rollback.assert_awaited_once()


async def test_create_payment_keeps_pending_row_when_provider_returns_http_error(
    monkeypatch,
):
    service = make_service()
    payment = make_payment()
    provider = SimpleNamespace(
        send_payment=AsyncMock(
            side_effect=HTTPException(status_code=502, detail="gateway down")
        )
    )
    monkeypatch.setattr(
        service, "_get_authenticated_person", AsyncMock(return_value=make_person())
    )
    service.main_database.scalar.return_value = make_order()
    monkeypatch.setattr(
        payments_module, "create_charge_payment", AsyncMock(return_value=payment)
    )
    monkeypatch.setattr(
        payments_module, "get_payment_provider", Mock(return_value=provider)
    )

    with pytest.raises(HTTPException, match="gateway down"):
        await service.create_payment(
            "token", CreatePaymentRequest(order_id=12, method="Credit Card")
        )

    service.main_database.commit.assert_awaited_once()
    service.main_database.rollback.assert_not_awaited()


async def test_create_payment_wraps_unexpected_provider_failure(monkeypatch):
    service = make_service()
    provider = SimpleNamespace(
        send_payment=AsyncMock(side_effect=RuntimeError("offline"))
    )
    monkeypatch.setattr(
        service, "_get_authenticated_person", AsyncMock(return_value=make_person())
    )
    service.main_database.scalar.return_value = make_order()
    monkeypatch.setattr(
        payments_module, "create_charge_payment", AsyncMock(return_value=make_payment())
    )
    monkeypatch.setattr(
        payments_module, "get_payment_provider", Mock(return_value=provider)
    )

    with pytest.raises(InternalServerException, match="Failed to initialize payment"):
        await service.create_payment(
            "token", CreatePaymentRequest(order_id=12, method="Credit Card")
        )


async def test_webhook_verifies_exact_raw_json_and_records_success_telemetry(
    monkeypatch,
):
    service = make_service()
    service.verifier = SignatureVerifier()
    raw = b'{ "payment_id": 41, "provider_txn_id": "txn-41", "status": "Succeeded" }'
    secret = service.settings.PAYMENT_WEBHOOK_SECRET.get_secret_value()
    signature = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    pending = make_payment()
    order = SimpleNamespace(status="Paid", person_id=7)
    monkeypatch.setattr(
        payments_module, "get_payment_by_id", AsyncMock(return_value=pending)
    )

    async def apply(_session, _payment_id, _txn_id, status, _reason):
        assert status == "Succeeded"
        pending.status = status
        pending.provider_txn_id = "txn-41"
        return pending, order

    apply_mock = AsyncMock(side_effect=apply)
    monkeypatch.setattr(payments_module, "apply_payment_webhook", apply_mock)
    telemetry = AsyncMock()
    monkeypatch.setattr(service, "_record_payment_result", telemetry)

    async def create_shipment(order_id: int) -> None:
        assert order_id == 12
        order.status = "Preparing"

    shipment_service = SimpleNamespace(
        create_outbound_for_paid_order=AsyncMock(side_effect=create_shipment)
    )
    service.shipments = shipment_service

    result = await service.handle_webhook(webhook_request(raw), signature)

    assert result.payment_id == 41
    assert result.status == "Succeeded"
    assert result.order_status == "Preparing"
    assert service.verifier.verify(raw, signature, "Payment")
    with pytest.raises(ForbiddenException):
        await service.handle_webhook(webhook_request(raw + b" "), signature)
    apply_mock.assert_awaited_once_with(
        service.main_database, 41, "txn-41", "Succeeded", None
    )
    telemetry.assert_awaited_once_with(12, 41, 7, "Succeeded")
    shipment_service.create_outbound_for_paid_order.assert_awaited_once_with(12)
    service.main_database.commit.assert_awaited_once()


async def test_webhook_is_idempotent_and_does_not_repeat_telemetry(monkeypatch):
    service = make_service()
    payment = make_payment(status="Succeeded", provider_txn_id="txn-41")
    order = SimpleNamespace(status="Paid", person_id=7)
    monkeypatch.setattr(
        payments_module, "get_payment_by_id", AsyncMock(return_value=payment)
    )
    monkeypatch.setattr(
        payments_module,
        "apply_payment_webhook",
        AsyncMock(return_value=(payment, order)),
    )
    telemetry = AsyncMock()
    monkeypatch.setattr(service, "_record_payment_result", telemetry)
    shipment_service = SimpleNamespace(create_outbound_for_paid_order=AsyncMock())
    service.shipments = shipment_service

    result = await service.handle_webhook(
        webhook_request(
            b'{"payment_id":41,"provider_txn_id":"txn-41","status":"Succeeded"}'
        ),
        "valid",
    )

    assert result.status == "Succeeded"
    telemetry.assert_not_awaited()
    shipment_service.create_outbound_for_paid_order.assert_awaited_once_with(12)
    service.main_database.commit.assert_awaited_once()


@pytest.mark.parametrize(
    ("signature", "verified"),
    [(None, True), ("bad", False)],
)
async def test_webhook_rejects_missing_or_invalid_signature(
    monkeypatch, signature, verified
):
    service = make_service()
    service.verifier.verify.return_value = verified

    with pytest.raises(ForbiddenException, match="Invalid gateway signature"):
        await service.handle_webhook(webhook_request(b"{}"), signature)

    service.main_database.commit.assert_not_awaited()


async def test_webhook_rejects_invalid_raw_json_and_noncharge_payment(monkeypatch):
    service = make_service()
    with pytest.raises(ConflictException, match="Invalid payment webhook payload"):
        await service.handle_webhook(webhook_request(b"not-json"), "valid")

    refund = make_payment(payment_type="Refund")
    monkeypatch.setattr(
        payments_module, "get_payment_by_id", AsyncMock(return_value=refund)
    )
    with pytest.raises(ConflictException, match="does not target a charge"):
        await service.handle_webhook(
            webhook_request(
                b'{"payment_id":41,"provider_txn_id":"t","status":"Failed"}'
            ),
            "valid",
        )
    service.main_database.rollback.assert_awaited_once()


async def test_webhook_returns_not_found_and_rejects_invalid_transition(monkeypatch):
    service = make_service()
    monkeypatch.setattr(
        payments_module, "get_payment_by_id", AsyncMock(return_value=None)
    )
    with pytest.raises(NotFoundException):
        await service.handle_webhook(
            webhook_request(
                b'{"payment_id":41,"provider_txn_id":"t","status":"Failed"}'
            ),
            "valid",
        )

    monkeypatch.setattr(
        payments_module, "get_payment_by_id", AsyncMock(return_value=make_payment())
    )
    monkeypatch.setattr(
        payments_module, "apply_payment_webhook", AsyncMock(return_value=None)
    )
    with pytest.raises(ConflictException, match="state transition"):
        await service.handle_webhook(
            webhook_request(
                b'{"payment_id":41,"provider_txn_id":"t","status":"Failed"}'
            ),
            "valid",
        )


async def test_webhook_failure_records_failure_reason_and_telemetry(monkeypatch):
    service = make_service()
    payment = make_payment()
    order = SimpleNamespace(status="Pending", person_id=7)
    monkeypatch.setattr(
        payments_module, "get_payment_by_id", AsyncMock(return_value=payment)
    )
    apply = AsyncMock(return_value=(payment, order))
    monkeypatch.setattr(payments_module, "apply_payment_webhook", apply)
    telemetry = AsyncMock()
    monkeypatch.setattr(service, "_record_payment_result", telemetry)
    raw = b'{"payment_id":41,"provider_txn_id":"txn-fail","status":"Failed","failure_reason":"declined"}'

    result = await service.handle_webhook(webhook_request(raw), "valid")

    apply.assert_awaited_once_with(
        service.main_database, 41, "txn-fail", "Failed", "declined"
    )
    telemetry.assert_awaited_once_with(12, 41, 7, "Failed")
    assert result.status == "Failed"
    assert result.order_status == "Pending"


@pytest.mark.parametrize(
    ("status", "event_type"),
    [("Succeeded", "payment_succeeded"), ("Failed", "payment_failed")],
)
async def test_payment_result_telemetry_uses_checkout_session(
    monkeypatch, status, event_type
):
    service = make_service()
    service.telemetry_database.scalar.return_value = SimpleNamespace(session_id=81)
    create_events = AsyncMock()
    update_last_seen = AsyncMock()
    monkeypatch.setattr(payments_module, "create_events", create_events)
    monkeypatch.setattr(payments_module, "update_session_last_seen", update_last_seen)

    await service._record_payment_result(12, 41, 7, status)

    events = create_events.await_args.args[1]
    assert len(events) == 1
    assert events[0].session_id == 81
    assert events[0].person_id == 7
    assert events[0].event_type == event_type
    assert events[0].order_id == 12
    assert events[0].metadata_json == '{"payment_id": 41}'
    update_last_seen.assert_awaited_once()
    service.telemetry_database.commit.assert_awaited_once()


async def test_payment_result_telemetry_is_best_effort(monkeypatch):
    service = make_service()
    service.telemetry_database.scalar.return_value = SimpleNamespace(session_id=81)
    monkeypatch.setattr(
        payments_module,
        "create_events",
        AsyncMock(side_effect=RuntimeError("telemetry unavailable")),
    )

    await service._record_payment_result(12, 41, 7, "Failed")

    service.telemetry_database.rollback.assert_awaited_once()
    service.telemetry_database.commit.assert_not_awaited()


async def test_customer_and_admin_payment_listing_apply_correct_owner_scope(
    monkeypatch,
):
    service = make_service()
    records = [make_payment()]
    list_repo = AsyncMock(return_value=(records, 1))
    monkeypatch.setattr(payments_module, "list_payments", list_repo)
    monkeypatch.setattr(
        service, "_get_authenticated_person", AsyncMock(return_value=make_person())
    )

    customer_response = await service.list_payments(
        "customer", PaymentListQuery(page=2, limit=5)
    )
    list_repo.assert_awaited_once_with(
        service.main_database,
        person_id=7,
        order_id=None,
        status=None,
        page=2,
        limit=5,
    )
    assert customer_response.pagination.total_pages == 1

    list_repo.reset_mock()
    monkeypatch.setattr(
        service,
        "_get_authenticated_person",
        AsyncMock(return_value=make_person(role="Admin")),
    )
    await service.list_payments(
        "admin", PaymentListQuery(order_id=12, status="Succeeded")
    )
    list_repo.assert_awaited_once_with(
        service.main_database,
        person_id=None,
        order_id=12,
        status="Succeeded",
        page=1,
        limit=20,
    )


async def test_payment_listing_wraps_repository_errors(monkeypatch):
    service = make_service()
    monkeypatch.setattr(
        service, "_get_authenticated_person", AsyncMock(return_value=make_person())
    )
    monkeypatch.setattr(
        payments_module, "list_payments", AsyncMock(side_effect=RuntimeError("db"))
    )

    with pytest.raises(InternalServerException, match="Failed to list payments"):
        await service.list_payments("token", PaymentListQuery())


async def test_refund_uses_exact_full_amount_and_persists_refund(monkeypatch):
    service = make_service()
    parent = make_payment(status="Succeeded", provider_txn_id="charge-txn")
    refund = make_payment(
        payment_id=42,
        status="Succeeded",
        payment_type="Refund",
        parent_payment_id=41,
    )
    provider = SimpleNamespace(refund_payment=AsyncMock(return_value="refund-txn"))
    monkeypatch.setattr(
        service,
        "_get_authenticated_person",
        AsyncMock(return_value=make_person(role="Admin")),
    )
    monkeypatch.setattr(
        payments_module, "get_payment_by_id", AsyncMock(return_value=parent)
    )
    refundable = AsyncMock(return_value=parent)
    create_refund = AsyncMock(return_value=refund)
    monkeypatch.setattr(payments_module, "get_refundable_charge", refundable)
    monkeypatch.setattr(payments_module, "create_refund_payment", create_refund)
    monkeypatch.setattr(
        payments_module, "get_payment_provider", Mock(return_value=provider)
    )

    response = await service.refund_payment(
        "admin", 41, RefundPaymentRequest(amount=Decimal("45.50"))
    )

    assert response.refund_payment.payment_id == 42
    refundable.assert_awaited_once_with(service.main_database, 41, Decimal("45.50"))
    provider.refund_payment.assert_awaited_once()
    create_refund.assert_awaited_once_with(
        service.main_database,
        payment_id=41,
        amount=Decimal("45.50"),
        provider_txn_id="refund-txn",
    )
    service.main_database.commit.assert_awaited_once()


async def test_order_owner_can_refund_own_successful_charge(monkeypatch):
    service = make_service()
    parent = make_payment(status="Succeeded", provider_txn_id="charge-txn")
    refund = make_payment(
        payment_id=42,
        status="Succeeded",
        payment_type="Refund",
        parent_payment_id=41,
    )
    provider = SimpleNamespace(refund_payment=AsyncMock(return_value="refund-txn"))
    monkeypatch.setattr(
        service,
        "_get_authenticated_person",
        AsyncMock(return_value=make_person(person_id=7)),
    )
    monkeypatch.setattr(
        service.main_database, "get", AsyncMock(return_value=make_order(person_id=7))
    )
    monkeypatch.setattr(
        payments_module, "get_payment_by_id", AsyncMock(return_value=parent)
    )
    monkeypatch.setattr(
        payments_module, "get_refundable_charge", AsyncMock(return_value=parent)
    )
    monkeypatch.setattr(
        payments_module, "create_refund_payment", AsyncMock(return_value=refund)
    )
    monkeypatch.setattr(
        payments_module, "get_payment_provider", Mock(return_value=provider)
    )

    response = await service.refund_payment(
        "customer", 41, RefundPaymentRequest(amount=Decimal("45.50"))
    )

    assert response.refund_payment.payment_id == 42
    service.main_database.get.assert_awaited_once()
    provider.refund_payment.assert_awaited_once()


async def test_refund_rejects_partial_amount_before_provider_call(monkeypatch):
    service = make_service()
    parent = make_payment(status="Succeeded", provider_txn_id="charge-txn")
    provider = SimpleNamespace(refund_payment=AsyncMock())
    monkeypatch.setattr(
        service,
        "_get_authenticated_person",
        AsyncMock(return_value=make_person(role="Admin")),
    )
    monkeypatch.setattr(
        payments_module, "get_payment_by_id", AsyncMock(return_value=parent)
    )
    monkeypatch.setattr(
        payments_module, "get_refundable_charge", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(
        payments_module, "get_payment_provider", Mock(return_value=provider)
    )

    with pytest.raises(ConflictException, match="already refunded or refund amount"):
        await service.refund_payment(
            "admin", 41, RefundPaymentRequest(amount=Decimal("20.00"))
        )

    provider.refund_payment.assert_not_awaited()
    service.main_database.rollback.assert_awaited_once()


async def test_refund_rejects_foreign_order_and_already_refunded_parent(monkeypatch):
    service = make_service()
    parent = make_payment(status="Succeeded", provider_txn_id="charge-txn")
    monkeypatch.setattr(
        service,
        "_get_authenticated_person",
        AsyncMock(return_value=make_person(person_id=9)),
    )
    monkeypatch.setattr(
        payments_module, "get_payment_by_id", AsyncMock(return_value=parent)
    )
    monkeypatch.setattr(
        service.main_database,
        "get",
        AsyncMock(return_value=make_order(person_id=7)),
    )
    with pytest.raises(ForbiddenException, match="does not belong"):
        await service.refund_payment(
            "customer", 41, RefundPaymentRequest(amount=Decimal("45.50"))
        )

    monkeypatch.setattr(
        service,
        "_get_authenticated_person",
        AsyncMock(return_value=make_person(role="Admin")),
    )
    monkeypatch.setattr(
        payments_module,
        "get_payment_by_id",
        AsyncMock(return_value=make_payment(status="Refunded")),
    )
    with pytest.raises(ConflictException, match="Only successful charge"):
        await service.refund_payment(
            "admin", 41, RefundPaymentRequest(amount=Decimal("45.50"))
        )


async def test_refund_provider_failure_rolls_back_database_work(monkeypatch):
    service = make_service()
    parent = make_payment(status="Succeeded", provider_txn_id="charge-txn")
    provider = SimpleNamespace(
        refund_payment=AsyncMock(side_effect=HTTPException(status_code=502))
    )
    monkeypatch.setattr(
        service,
        "_get_authenticated_person",
        AsyncMock(return_value=make_person(role="Admin")),
    )
    monkeypatch.setattr(
        payments_module, "get_payment_by_id", AsyncMock(return_value=parent)
    )
    monkeypatch.setattr(
        payments_module, "get_refundable_charge", AsyncMock(return_value=parent)
    )
    monkeypatch.setattr(
        payments_module, "get_payment_provider", Mock(return_value=provider)
    )

    with pytest.raises(HTTPException):
        await service.refund_payment(
            "admin", 41, RefundPaymentRequest(amount=Decimal("45.50"))
        )

    service.main_database.rollback.assert_awaited_once()
    service.main_database.commit.assert_not_awaited()


async def test_refund_rolls_back_when_refund_row_cannot_be_created(monkeypatch):
    service = make_service()
    parent = make_payment(status="Succeeded", provider_txn_id="charge-txn")
    provider = SimpleNamespace(refund_payment=AsyncMock(return_value="refund-txn"))
    monkeypatch.setattr(
        service,
        "_get_authenticated_person",
        AsyncMock(return_value=make_person(role="Admin")),
    )
    monkeypatch.setattr(
        payments_module, "get_payment_by_id", AsyncMock(return_value=parent)
    )
    monkeypatch.setattr(
        payments_module, "get_refundable_charge", AsyncMock(return_value=parent)
    )
    monkeypatch.setattr(
        payments_module, "create_refund_payment", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(
        payments_module, "get_payment_provider", Mock(return_value=provider)
    )

    with pytest.raises(ConflictException, match="no longer refundable"):
        await service.refund_payment(
            "admin", 41, RefundPaymentRequest(amount=Decimal("45.50"))
        )

    service.main_database.rollback.assert_awaited_once()
    service.main_database.commit.assert_not_awaited()


async def test_service_create_checkout_conflict_prevents_second_provider_call(
    monkeypatch,
):
    """Verify service behavior when a mocked repository detects a duplicate."""
    service = make_service()
    payment = make_payment()
    lock = asyncio.Lock()
    created = False

    async def create_once(*_args, **_kwargs):
        nonlocal created
        async with lock:
            if created:
                return None
            created = True
            return payment

    provider = SimpleNamespace(
        send_payment=AsyncMock(return_value="https://pay.test/go")
    )
    service.main_database.scalar.return_value = make_order()
    monkeypatch.setattr(
        service, "_get_authenticated_person", AsyncMock(return_value=make_person())
    )
    monkeypatch.setattr(
        payments_module, "create_charge_payment", AsyncMock(side_effect=create_once)
    )
    monkeypatch.setattr(
        payments_module, "get_payment_provider", Mock(return_value=provider)
    )

    outcomes = await asyncio.gather(
        *[
            service.create_payment(
                "customer", CreatePaymentRequest(order_id=12, method="Credit Card")
            ),
            service.create_payment(
                "customer", CreatePaymentRequest(order_id=12, method="Credit Card")
            ),
        ],
        return_exceptions=True,
    )

    assert sum(not isinstance(result, Exception) for result in outcomes) == 1
    assert sum(isinstance(result, ConflictException) for result in outcomes) == 1
    provider.send_payment.assert_awaited_once()


async def test_service_refund_conflict_prevents_second_provider_call(monkeypatch):
    """Verify service behavior when a mocked repository rejects a second refund."""
    service = make_service()
    parent = make_payment(status="Succeeded", provider_txn_id="charge-txn")
    refund = make_payment(
        payment_id=42, payment_type="Refund", status="Succeeded", parent_payment_id=41
    )
    lock = asyncio.Lock()
    refunded = False

    async def claim_refund(*_args):
        nonlocal refunded
        async with lock:
            if refunded:
                return None
            refunded = True
            return parent

    provider = SimpleNamespace(refund_payment=AsyncMock(return_value="refund-txn"))
    monkeypatch.setattr(
        service,
        "_get_authenticated_person",
        AsyncMock(return_value=make_person(role="Admin")),
    )
    monkeypatch.setattr(
        payments_module, "get_payment_by_id", AsyncMock(return_value=parent)
    )
    monkeypatch.setattr(
        payments_module, "get_refundable_charge", AsyncMock(side_effect=claim_refund)
    )
    monkeypatch.setattr(
        payments_module, "create_refund_payment", AsyncMock(return_value=refund)
    )
    monkeypatch.setattr(
        payments_module, "get_payment_provider", Mock(return_value=provider)
    )

    outcomes = await asyncio.gather(
        *[
            service.refund_payment(
                "admin", 41, RefundPaymentRequest(amount=Decimal("45.50"))
            ),
            service.refund_payment(
                "admin", 41, RefundPaymentRequest(amount=Decimal("45.50"))
            ),
        ],
        return_exceptions=True,
    )

    assert sum(not isinstance(result, Exception) for result in outcomes) == 1
    assert sum(isinstance(result, ConflictException) for result in outcomes) == 1
    provider.refund_payment.assert_awaited_once()


async def test_sqlite_payment_listing_includes_later_insert(sqlite_engine):
    """A later SQLite query sees an insert; this does not model production row locks."""
    async with sqlite_engine.begin() as connection:
        await connection.exec_driver_sql(
            'CREATE TABLE "Order" (order_id INTEGER PRIMARY KEY, person_id INTEGER, '
            "order_number TEXT, status TEXT, subtotal NUMERIC, total_discount NUMERIC, "
            "total_kdv NUMERIC, shipping_cost NUMERIC, total_price NUMERIC, "
            "shipping_address_snapshot TEXT, billing_snapshot TEXT, billing_tc_no TEXT, "
            "created_at DATETIME, updated_at DATETIME)"
        )
        await connection.exec_driver_sql(
            'CREATE TABLE "Payment" (payment_id INTEGER PRIMARY KEY, order_id INTEGER, '
            "parent_payment_id INTEGER, provider_txn_id TEXT, type TEXT, method TEXT, "
            "status TEXT, amount NUMERIC, installment_count INTEGER, failure_reason TEXT, "
            "paid_at DATETIME, created_at DATETIME, updated_at DATETIME)"
        )
        await connection.exec_driver_sql(
            "INSERT INTO \"Order\" VALUES (12, 7, 'ord-12', 'Pending', 45.5, 0, 0, 0, "
            "45.5, '{}', '{}', NULL, CURRENT_TIMESTAMP, NULL)"
        )
        await connection.exec_driver_sql(
            "INSERT INTO \"Payment\" VALUES (41, 12, NULL, NULL, 'Charge', 'Credit Card', "
            "'Pending', 45.5, 1, NULL, NULL, CURRENT_TIMESTAMP, NULL)"
        )

    service = PaymentsService(
        main_database=AsyncSession(sqlite_engine),
        telemetry_database=AsyncMock(spec=AsyncSession),
        jwt=SimpleNamespace(hash_token=Mock()),
        verifier=SimpleNamespace(verify=Mock()),
    )
    service._get_authenticated_person = AsyncMock(return_value=make_person())

    async def insert_payment():
        async with AsyncSession(sqlite_engine) as session:
            await session.execute(
                text(
                    'INSERT INTO "Payment" '
                    "(payment_id, order_id, type, method, status, amount, installment_count, created_at) "
                    "VALUES (42, 12, 'Charge', 'Credit Card', 'Failed', 45.5, 1, CURRENT_TIMESTAMP)"
                )
            )
            await session.commit()

    try:
        before, _ = await asyncio.gather(
            service.list_payments("customer", PaymentListQuery()), insert_payment()
        )
        after = await service.list_payments("customer", PaymentListQuery())
        assert before.pagination.total_items in {1, 2}
        assert after.pagination.total_items == 2
        assert {item.payment_id for item in after.items} == {41, 42}
    finally:
        await service.main_database.close()


class PaymentsHTTPStub:
    def __init__(self):
        self.calls = []

    async def create_payment(self, token, payload, session_token=None):
        self.calls.append(("create", token, payload, session_token))
        return {
            "payment": {
                "payment_id": 41,
                "order_id": payload.order_id,
                "parent_payment_id": None,
                "provider_txn_id": None,
                "type": "Charge",
                "method": payload.method,
                "status": "Pending",
                "amount": "45.50",
                "installment_count": payload.installment_count,
                "created_at": "2026-01-01T00:00:00Z",
            },
            "gateway_redirect_url": "https://pay.test/go",
        }

    async def handle_webhook(self, request, signature):
        self.calls.append(("webhook", await request.body(), signature))
        return {"payment_id": 41, "status": "Succeeded", "order_status": "Paid"}

    async def list_payments(self, token, query):
        self.calls.append(("list", token, query))
        return {
            "items": [],
            "pagination": {
                "page": query.page,
                "limit": query.limit,
                "total_items": 0,
                "total_pages": 0,
            },
        }

    async def refund_payment(self, token, payment_id, payload):
        self.calls.append(("refund", token, payment_id, payload))
        return {
            "refund_payment": {
                "payment_id": 42,
                "order_id": 12,
                "parent_payment_id": payment_id,
                "provider_txn_id": "refund-txn",
                "type": "Refund",
                "method": "Credit Card",
                "status": "Succeeded",
                "amount": str(payload.amount),
                "installment_count": 1,
                "paid_at": "2026-01-01T00:00:00Z",
                "created_at": "2026-01-01T00:00:00Z",
            }
        }


@pytest_asyncio.fixture
async def payments_http_stub():
    stub = PaymentsHTTPStub()
    previous = app.dependency_overrides.get(dependencies.get_payments_service)
    app.dependency_overrides[dependencies.get_payments_service] = lambda: stub
    try:
        yield stub
    finally:
        if previous is None:
            app.dependency_overrides.pop(dependencies.get_payments_service, None)
        else:
            app.dependency_overrides[dependencies.get_payments_service] = previous


async def test_router_http_requests_forward_auth_header_and_request_shape(
    client, payments_http_stub
):
    create = await client.post(
        "/api/v1/payments",
        headers={
            "Authorization": "Bearer customer-token",
            "X-Session-Token": "12345678-1234-5678-1234-567812345678",
        },
        json={"order_id": 12, "method": "Credit Card", "installment_count": 2},
    )
    assert create.status_code == 201
    assert create.json()["payment"]["order_id"] == 12
    assert payments_http_stub.calls[0][1:3] == (
        "customer-token",
        CreatePaymentRequest(order_id=12, method="Credit Card", installment_count=2),
    )
    assert payments_http_stub.calls[0][3] == UUID(
        "12345678-1234-5678-1234-567812345678"
    )

    listing = await client.get(
        "/api/v1/payments?order_id=12&page=2&limit=5",
        headers={"Authorization": "Bearer customer-token"},
    )
    assert listing.status_code == 200
    assert payments_http_stub.calls[-1][2].order_id == 12

    refund = await client.post(
        "/api/v1/payments/41/refund",
        headers={"Authorization": "Bearer admin-token"},
        json={"amount": "45.50"},
    )
    assert refund.status_code == 201
    assert payments_http_stub.calls[-1][1:3] == ("admin-token", 41)

    raw = b'{"payment_id":41,"provider_txn_id":"txn","status":"Succeeded"}'
    webhook = await client.post(
        "/api/v1/payments/webhook",
        content=raw,
        headers={"Content-Type": "application/json", "X-Webhook-Signature": "sig"},
    )
    assert webhook.status_code == 200
    assert payments_http_stub.calls[-1] == ("webhook", raw, "sig")


async def test_router_requires_bearer_token_and_validates_payment_body(
    client, payments_http_stub
):
    missing_auth = await client.post(
        "/api/v1/payments", json={"order_id": 12, "method": "Debit Card"}
    )
    assert missing_auth.status_code == 401

    invalid_body = await client.post(
        "/api/v1/payments",
        headers={"Authorization": "Bearer token"},
        json={"order_id": 12, "method": "Debit Card", "installment_count": 2},
    )
    assert invalid_body.status_code == 422
    assert not payments_http_stub.calls


@pytest.mark.parametrize(
    ("method", "path", "json_body"),
    [
        ("GET", "/api/v1/payments", None),
        ("POST", "/api/v1/payments/41/refund", {"amount": "45.50"}),
    ],
)
async def test_router_requires_bearer_for_all_protected_payment_routes(
    client, payments_http_stub, method, path, json_body
):
    response = await client.request(method, path, json=json_body)

    assert response.status_code == 401
    assert not payments_http_stub.calls


async def test_payments_openapi_documents_signature_header_and_webhook_body(client):
    response = await client.get("/openapi.json")
    assert response.status_code == 200
    paths = response.json()["paths"]
    webhook = paths["/api/v1/payments/webhook"]["post"]
    parameters = webhook["parameters"]
    assert any(
        parameter["name"] == "X-Webhook-Signature" and parameter["in"] == "header"
        for parameter in parameters
    )
    body_schema = webhook["requestBody"]["content"]["application/json"]["schema"]
    assert body_schema["required"] == ["payment_id", "provider_txn_id", "status"]
    assert body_schema["properties"]["status"]["enum"] == ["Succeeded", "Failed"]
    assert body_schema["properties"]["payment_id"]["type"] == "integer"
