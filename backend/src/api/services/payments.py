"""Payment initialization, callbacks, listing, and refund workflows."""

import json
import logging
from datetime import UTC, datetime
from math import ceil
from typing import Literal, cast
from uuid import UUID

from fastapi import HTTPException, Request
from pydantic import AnyHttpUrl, ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ...config.settings import get_settings
from ...database.models.main.main_model import Order, Payment, Person
from ...database.models.telemetry.telemetry_model import Event
from ...database.repositories.main.payment_repository import (
    apply_payment_webhook,
    create_charge_payment,
    create_refund_payment,
    get_payment_by_id,
    get_refundable_charge,
    list_payments,
)
from ...database.repositories.main.person_repository import get_valid_token_by_hash
from ...database.repositories.telemetry.session_repository import (
    create_events,
    get_session_by_token,
    link_session_person,
    update_session_last_seen,
)
from ...providers.dependencies import get_payment_provider
from ...providers.payment.base import PaymentRequest, RefundRequest
from ...schemas.common import OrderStatus, PaginationResponse, PaymentStatus
from ...schemas.payment import (
    CreatePaymentRequest,
    CreatePaymentResponse,
    PaymentCreatedResponse,
    PaymentListQuery,
    PaymentListResponse,
    PaymentResponse,
    PaymentWebhookRequest,
    PaymentWebhookResponse,
    RefundPaymentRequest,
    RefundPaymentResponse,
    RefundPaymentSummaryResponse,
)
from ...utils.exceptions.exceptions import (
    ConflictException,
    ForbiddenException,
    InternalServerException,
    NotFoundException,
    UnauthorizedException,
)
from ...utils.security.jwt import JWTTokenProvider
from ...utils.security.signature import SignatureVerifier
from .shipments import ShipmentsService

logger = logging.getLogger(__name__)


class PaymentsService:
    """Coordinate payment provider requests and database payment state.

    Args:
        main_database: Request-scoped session for order and payment data.
        telemetry_database: Request-scoped session for shopping telemetry.
        jwt: Provider used to authenticate customer and admin requests.
        verifier: HMAC verifier used to authenticate provider callbacks.
    """

    def __init__(
        self,
        main_database: AsyncSession,
        telemetry_database: AsyncSession,
        jwt: JWTTokenProvider,
        verifier: SignatureVerifier,
        shipments: ShipmentsService | None = None,
    ) -> None:
        self.main_database = main_database
        self.telemetry_database = telemetry_database
        self.jwt = jwt
        self.verifier = verifier
        self.shipments = shipments
        self.settings = get_settings()

    async def create_payment(
        self,
        raw_token: str,
        payload: CreatePaymentRequest,
        session_token: UUID | None = None,
        *,
        return_url: str | None = None,
    ) -> CreatePaymentResponse:
        """Create a pending payment, initialize checkout, and return its URL.

        The pending payment is committed before the provider call so an immediate
        callback can find it. If the provider request fails ambiguously, the row
        remains pending until a callback or reconciliation resolves it.
        """
        person = await self._get_authenticated_person(raw_token)
        try:
            order = await self.main_database.scalar(
                select(Order).where(Order.order_id == payload.order_id)
            )
            if order is None:
                raise NotFoundException("Order not found")
            if order.person_id != person.person_id:
                raise ForbiddenException("Order does not belong to this account")
            if order.status != "Pending":
                raise ConflictException("Order is not pending")

            payment = await create_charge_payment(
                self.main_database,
                order_id=payload.order_id,
                person_id=person.person_id,
                method=payload.method,
                installment_count=payload.installment_count,
            )
            if payment is None:
                raise ConflictException(
                    "Order cannot accept another charge or payment details are invalid"
                )
            await self.main_database.refresh(payment)
            await self.main_database.commit()
        except ConflictException, ForbiddenException, NotFoundException:
            await self.main_database.rollback()
            raise
        except IntegrityError as exc:
            await self.main_database.rollback()
            logger.warning("Payment creation violated a database constraint")
            raise ConflictException("Payment could not be created") from exc
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to create pending payment")
            raise InternalServerException("Failed to create payment") from exc

        try:
            gateway_redirect_url = await self._send_payment_request(payment, return_url)
        except HTTPException:
            logger.exception("Payment provider request failed")
            raise
        except Exception as exc:
            logger.exception("Unexpected error while initializing payment provider")
            raise InternalServerException("Failed to initialize payment") from exc

        await self._record_checkout_start(
            session_token, person.person_id, order.order_id, payment.payment_id
        )
        logger.info("Payment checkout initialized")
        return CreatePaymentResponse(
            payment=PaymentCreatedResponse.model_validate(payment),
            gateway_redirect_url=str(gateway_redirect_url),
        )

    async def handle_webhook(
        self, request: Request, signature: str | None
    ) -> PaymentWebhookResponse:
        """Verify the signed raw callback and atomically update payment/order state."""
        raw_payload = await request.body()
        if not signature or not self.verifier.verify(raw_payload, signature, "Payment"):
            logger.warning("Rejected payment webhook with an invalid signature")
            raise ForbiddenException("Invalid gateway signature")

        try:
            payload = PaymentWebhookRequest.model_validate_json(raw_payload)
        except ValidationError as exc:
            raise ConflictException("Invalid payment webhook payload") from exc

        try:
            payment = await get_payment_by_id(self.main_database, payload.payment_id)
            if payment is None:
                raise NotFoundException("Payment not found")
            if payment.type != "Charge":
                raise ConflictException("Webhook does not target a charge payment")
            previous_status = payment.status

            result = await apply_payment_webhook(
                self.main_database,
                payload.payment_id,
                payload.provider_txn_id,
                payload.status,
                payload.failure_reason,
            )
            if result is None:
                raise ConflictException("Payment state transition is not valid")
            updated_payment, order = result
            await self.main_database.commit()
        except ConflictException, NotFoundException:
            await self.main_database.rollback()
            raise
        except IntegrityError as exc:
            await self.main_database.rollback()
            logger.warning("Payment webhook violated a uniqueness constraint")
            raise ConflictException(
                "Provider transaction is already associated"
            ) from exc
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to apply payment webhook")
            raise InternalServerException("Failed to apply payment webhook") from exc

        if previous_status == "Pending":
            await self._record_payment_result(
                updated_payment.order_id,
                updated_payment.payment_id,
                order.person_id,
                payload.status,
            )
        if payload.status == "Succeeded" and self.shipments is not None:
            await self.shipments.create_outbound_for_paid_order(
                updated_payment.order_id
            )
        logger.info("Payment webhook processed")
        return PaymentWebhookResponse(
            payment_id=updated_payment.payment_id,
            status=cast(PaymentStatus, payload.status),
            order_status=cast(OrderStatus, order.status),
        )

    async def list_payments(
        self, raw_token: str, query: PaymentListQuery
    ) -> PaymentListResponse:
        """List payments visible to the current account with pagination."""
        person = await self._get_authenticated_person(raw_token)
        try:
            people_filter = None if person.role == "Admin" else person.person_id
            payments, total = await list_payments(
                self.main_database,
                person_id=people_filter,
                order_id=query.order_id,
                status=query.status,
                page=query.page,
                limit=query.limit,
            )
            return PaymentListResponse(
                items=[PaymentResponse.model_validate(payment) for payment in payments],
                pagination=PaginationResponse(
                    page=query.page,
                    limit=query.limit,
                    total_items=total,
                    total_pages=ceil(total / query.limit) if total else 0,
                ),
            )
        except Exception as exc:
            logger.exception("Failed to list payments")
            raise InternalServerException("Failed to list payments") from exc

    async def refund_payment(
        self,
        raw_token: str,
        payment_id: int,
        payload: RefundPaymentRequest,
    ) -> RefundPaymentResponse:
        """Refund an owned successful charge once, updating payment and order records."""
        person = await self._get_authenticated_person(raw_token)
        try:
            parent = await get_payment_by_id(self.main_database, payment_id)
            if parent is None:
                raise NotFoundException("Parent charge payment not found")
            if person.role != "Admin":
                order = await self.main_database.get(Order, parent.order_id)
                if order is None:
                    raise NotFoundException("Parent charge order not found")
                if order.person_id != person.person_id:
                    raise ForbiddenException("Payment does not belong to this account")
            if parent.type != "Charge" or parent.status != "Succeeded":
                raise ConflictException(
                    "Only successful charge payments can be refunded"
                )
            if parent.provider_txn_id is None:
                raise ConflictException("Charge has no provider transaction identifier")

            locked_parent = await get_refundable_charge(
                self.main_database, payment_id, payload.amount
            )
            if locked_parent is None:
                raise ConflictException(
                    "Charge is already refunded or refund amount must equal charge amount"
                )
            if locked_parent.provider_txn_id is None:
                raise ConflictException("Charge has no provider transaction identifier")

            provider_txn_id = await get_payment_provider().refund_payment(
                RefundRequest(
                    parent_provider_txn_id=locked_parent.provider_txn_id,
                    amount=payload.amount,
                )
            )
            refund = await create_refund_payment(
                self.main_database,
                payment_id=payment_id,
                amount=payload.amount,
                provider_txn_id=provider_txn_id,
            )
            if refund is None:
                raise ConflictException("Charge is no longer refundable")
            await self.main_database.refresh(refund)
            await self.main_database.commit()
        except ConflictException, ForbiddenException, NotFoundException:
            await self.main_database.rollback()
            raise
        except HTTPException:
            await self.main_database.rollback()
            raise
        except IntegrityError as exc:
            await self.main_database.rollback()
            logger.warning("Refund operation violated a database constraint")
            raise ConflictException(
                "Refund conflicts with existing payment state"
            ) from exc
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to refund payment")
            raise InternalServerException("Failed to refund payment") from exc

        logger.info("Payment refunded")
        return RefundPaymentResponse(
            refund_payment=RefundPaymentSummaryResponse.model_validate(refund)
        )

    async def _send_payment_request(
        self, payment: Payment, return_url: str | None = None
    ) -> AnyHttpUrl:
        """Initialize provider checkout and return its gateway redirect URL."""
        return await get_payment_provider().send_payment(
            request=PaymentRequest(
                payment_id=payment.payment_id,
                amount=payment.amount,
                method=payment.method,  # ty: ignore
                installment_count=payment.installment_count,
                callback_url=self.settings.PAYMENT_WEBHOOK_URL,
                return_url=return_url,
            )
        )

    async def _get_authenticated_person(self, raw_token: str) -> Person:
        """Resolve a valid bearer token to its active person."""
        try:
            token_person = await get_valid_token_by_hash(
                self.main_database, self.jwt.hash_token(raw_token)
            )
        except Exception as exc:
            logger.exception("Failed to validate payment access token")
            raise InternalServerException("Failed to validate access token") from exc
        if token_person is None:
            raise UnauthorizedException("Invalid token")
        return token_person[1]

    async def _record_payment_result(
        self,
        order_id: int,
        payment_id: int,
        person_id: int,
        status: Literal["Succeeded", "Failed"],
    ) -> None:
        """Record a terminal payment event against its checkout session.

        The webhook has no browser session token, so it finds the session from
        the server-recorded checkout event. Telemetry remains best-effort.
        """
        try:
            checkout_event = await self.telemetry_database.scalar(
                select(Event)
                .where(
                    Event.order_id == order_id,
                    Event.event_type == "checkout_start",
                )
                .order_by(Event.occurred_at.desc(), Event.event_id.desc())
                .limit(1)
            )
            if checkout_event is None:
                await self.telemetry_database.rollback()
                return
            event_time = datetime.now(UTC).replace(tzinfo=None)
            await create_events(
                self.telemetry_database,
                [
                    Event(
                        session_id=checkout_event.session_id,
                        person_id=person_id,
                        event_type=(
                            "payment_succeeded"
                            if status == "Succeeded"
                            else "payment_failed"
                        ),
                        page_url="/payments/webhook",
                        order_id=order_id,
                        metadata_json=json.dumps({"payment_id": payment_id}),
                        occurred_at=event_time,
                    )
                ],
            )
            await update_session_last_seen(
                self.telemetry_database, checkout_event.session_id, event_time
            )
            await self.telemetry_database.commit()
        except Exception:
            await self.telemetry_database.rollback()
            logger.exception(
                "Failed to record payment outcome telemetry",
                extra={"order_id": order_id, "payment_id": payment_id},
            )

    async def _record_checkout_start(
        self,
        session_token: UUID | None,
        person_id: int,
        order_id: int,
        payment_id: int,
    ) -> None:
        """Best-effort telemetry for a successfully initialized checkout."""
        if session_token is None:
            return
        try:
            telemetry_session = await get_session_by_token(
                self.telemetry_database, session_token
            )
            if telemetry_session is None:
                await self.telemetry_database.rollback()
                return
            if telemetry_session.person_id not in (None, person_id):
                await self.telemetry_database.rollback()
                logger.warning(
                    "Skipped payment telemetry for a session owned by another person"
                )
                return
            if telemetry_session.person_id is None:
                linked = await link_session_person(
                    self.telemetry_database,
                    telemetry_session.session_id,
                    person_id,
                )
                if linked is None:
                    await self.telemetry_database.rollback()
                    return
            event_time = datetime.now(UTC).replace(tzinfo=None)
            event = Event(
                session_id=telemetry_session.session_id,
                person_id=person_id,
                event_type="checkout_start",
                page_url="/payments",
                order_id=order_id,
                metadata_json=json.dumps({"payment_id": payment_id}),
                occurred_at=event_time,
            )
            await create_events(self.telemetry_database, [event])
            await update_session_last_seen(
                self.telemetry_database, telemetry_session.session_id, event_time
            )
            await self.telemetry_database.commit()
        except Exception:
            await self.telemetry_database.rollback()
            logger.exception("Failed to record payment checkout telemetry")
