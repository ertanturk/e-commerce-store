"""Shipment creation, carrier callbacks, listing, and admin overrides."""

import logging
from math import ceil

from fastapi import HTTPException, Request
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ...config.settings import get_settings
from ...database.models.main.main_model import (
    Order,
    OrderItem,
    Person,
    Shipment,
    ShipmentItem,
)
from ...database.repositories.main.person_repository import get_valid_token_by_hash
from ...database.repositories.main.shipment_repository import (
    create_shipment_with_items,
    get_shipment_by_tracking_number,
    list_shipments,
    update_shipment,
    update_shipment_from_webhook,
)
from ...providers.dependencies import get_shipping_provider
from ...providers.shipping.base import ShipmentRequest, ShippingProvider
from ...schemas.common import PaginationResponse
from ...schemas.shipment import (
    CreateShipmentRequest,
    CreateShipmentResponse,
    ShipmentItemResponse,
    ShipmentListQuery,
    ShipmentListResponse,
    ShipmentResponse,
    ShipmentUpdatedResponse,
    ShipmentWebhookRequest,
    ShipmentWebhookResponse,
    UpdateShipmentRequest,
    UpdateShipmentResponse,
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

logger = logging.getLogger(__name__)


class ShipmentsService:
    """Enforce shipment authorization and coordinate carrier integration."""

    def __init__(
        self,
        main_database: AsyncSession,
        jwt: JWTTokenProvider,
        verifier: SignatureVerifier,
        shipping_provider: ShippingProvider | None = None,
    ) -> None:
        self.main_database = main_database
        self.jwt = jwt
        self.verifier = verifier
        self.shipping_provider = shipping_provider or get_shipping_provider()
        self.settings = get_settings()

    async def create(
        self, raw_token: str, payload: CreateShipmentRequest
    ) -> CreateShipmentResponse:
        """Create an admin-managed shipment and its order-item allocations."""
        await self._get_admin(raw_token)
        try:
            order_exists = await self.main_database.scalar(
                select(Order.order_id).where(Order.order_id == payload.order_id)
            )
            if order_exists is None:
                raise NotFoundException("Order not found")
            item_ids = [item.order_item_id for item in payload.items]
            found_ids = set(
                (
                    await self.main_database.scalars(
                        select(OrderItem.order_item_id).where(
                            OrderItem.order_id == payload.order_id,
                            OrderItem.order_item_id.in_(item_ids),
                        )
                    )
                ).all()
            )
            if not found_ids:
                raise NotFoundException("Order items not found")
            if found_ids != set(item_ids):
                raise NotFoundException("Order item not found")
            result = await create_shipment_with_items(
                self.main_database,
                Shipment(
                    order_id=payload.order_id,
                    type=payload.type,
                    carrier=payload.carrier,
                    tracking_number=payload.tracking_number,
                    tracking_url=payload.tracking_url,
                    status="Preparing",
                ),
                [
                    ShipmentItem(
                        order_item_id=item.order_item_id, quantity=item.quantity
                    )
                    for item in payload.items
                ],
            )
            if result is None:
                raise ConflictException("Shipment violates order or quantity rules")
            shipment, items = result
            await self.main_database.commit()
            await self.main_database.refresh(shipment)
            if shipment.type == "Outbound" and shipment.tracking_url is None:
                await self.create_outbound_for_paid_order(shipment.order_id)
                await self.main_database.refresh(shipment)
            logger.info(
                "Shipment created",
                extra={
                    "shipment_id": shipment.shipment_id,
                    "order_id": shipment.order_id,
                },
            )
            return CreateShipmentResponse(
                shipment=ShipmentResponse.model_validate(shipment),
                items=[ShipmentItemResponse.model_validate(item) for item in items],
            )
        except ConflictException, ForbiddenException, NotFoundException:
            await self.main_database.rollback()
            raise
        except IntegrityError as exc:
            await self.main_database.rollback()
            logger.info("Shipment creation conflicted with an existing record")
            raise ConflictException("Duplicate shipment or tracking number") from exc
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to create shipment")
            raise InternalServerException("Failed to create shipment") from exc

    async def create_outbound_for_paid_order(self, order_id: int) -> Shipment | None:
        """Create and submit one outbound shipment for a successfully paid order.

        A committed shipment with no tracking URL is retained when provider
        submission fails so a retried payment webhook can submit it again.
        """
        try:
            order = await self.main_database.scalar(
                select(Order).where(Order.order_id == order_id)
            )
            if order is None:
                raise NotFoundException("Order not found")
            if order.status not in {"Paid", "Preparing"}:
                return None

            shipment = await self.main_database.scalar(
                select(Shipment).where(
                    Shipment.order_id == order_id,
                    Shipment.type == "Outbound",
                )
            )
            if shipment is None:
                items = list(
                    (
                        await self.main_database.scalars(
                            select(OrderItem).where(OrderItem.order_id == order_id)
                        )
                    ).all()
                )
                if not items:
                    raise ConflictException("Paid order has no items to ship")
                result = await create_shipment_with_items(
                    self.main_database,
                    Shipment(
                        order_id=order_id,
                        type="Outbound",
                        carrier="Mock Carrier",
                        status="Preparing",
                    ),
                    [
                        ShipmentItem(
                            order_item_id=item.order_item_id,
                            quantity=item.quantity,
                        )
                        for item in items
                    ],
                )
                if result is None:
                    raise ConflictException("Paid order cannot be shipped")
                shipment, _ = result
                shipment.tracking_number = f"MOCK-{shipment.shipment_id}"
                await self.main_database.commit()

            if shipment.status != "Preparing" or shipment.tracking_url:
                return shipment
            tracking_number = shipment.tracking_number
            if tracking_number is None:
                tracking_number = f"MOCK-{shipment.shipment_id}"
                shipment.tracking_number = tracking_number
                await self.main_database.commit()

            response = await self.shipping_provider.create_shipment(
                ShipmentRequest(
                    shipment_id=shipment.shipment_id,
                    carrier=shipment.carrier,
                    tracking_number=tracking_number,
                    callback_url=self.settings.SHIPMENT_WEBHOOK_URL,
                )
            )
            shipment.tracking_url = str(response.tracking_url)
            await self.main_database.commit()
            await self.main_database.refresh(shipment)
            logger.info(
                "Paid order shipment submitted",
                extra={"shipment_id": shipment.shipment_id, "order_id": order_id},
            )
            return shipment
        except HTTPException:
            await self.main_database.rollback()
            raise
        except ConflictException, NotFoundException:
            await self.main_database.rollback()
            raise
        except IntegrityError as exc:
            await self.main_database.rollback()
            raise ConflictException("Duplicate outbound shipment") from exc
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception(
                "Failed to submit paid order shipment", extra={"order_id": order_id}
            )
            raise InternalServerException("Failed to submit shipment") from exc

    async def handle_webhook(
        self, request: Request, signature: str | None
    ) -> ShipmentWebhookResponse:
        """Verify and apply an idempotent carrier status callback."""
        raw_payload = await request.body()
        if not signature or not self.verifier.verify(
            raw_payload, signature, "Shipment"
        ):
            logger.warning("Rejected shipment webhook with invalid signature")
            raise ForbiddenException("Invalid carrier webhook signature")
        try:
            payload = ShipmentWebhookRequest.model_validate_json(raw_payload)
        except ValidationError as exc:
            raise HTTPException(
                status_code=422, detail="Invalid shipment webhook payload"
            ) from exc

        try:
            current = await get_shipment_by_tracking_number(
                self.main_database, payload.tracking_number
            )
            if current is None:
                raise NotFoundException("Shipment not found")
            result = await update_shipment_from_webhook(
                self.main_database,
                payload.tracking_number,
                payload.status,
                payload.occurred_at,
            )
            if result is None:
                raise ConflictException("Invalid shipment status transition")
            shipment, order = result
            await self.main_database.commit()
            logger.info(
                "Shipment webhook applied",
                extra={"shipment_id": shipment.shipment_id, "status": shipment.status},
            )
            return ShipmentWebhookResponse(
                shipment_id=shipment.shipment_id,
                tracking_number=payload.tracking_number,
                status=shipment.status,  # ty: ignore
                order_status=order.status,  # ty: ignore
            )
        except ConflictException, NotFoundException:
            await self.main_database.rollback()
            raise
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to process shipment webhook")
            raise InternalServerException("Failed to process shipment webhook") from exc

    async def list(
        self, raw_token: str, query: ShipmentListQuery
    ) -> ShipmentListResponse:
        """List shipments visible to the authenticated customer or admin."""
        person = await self._get_person(raw_token)
        try:
            shipments, total = await list_shipments(
                self.main_database,
                person_id=None if person.role == "Admin" else person.person_id,
                order_id=query.order_id,
                status=query.status,
                page=query.page,
                limit=query.limit,
            )
            return ShipmentListResponse(
                items=[ShipmentResponse.model_validate(item) for item in shipments],
                pagination=PaginationResponse(
                    page=query.page,
                    limit=query.limit,
                    total_items=total,
                    total_pages=ceil(total / query.limit) if total else 0,
                ),
            )
        except Exception as exc:
            logger.exception("Failed to list shipments")
            raise InternalServerException("Failed to list shipments") from exc

    async def update(
        self, raw_token: str, shipment_id: int, payload: UpdateShipmentRequest
    ) -> UpdateShipmentResponse:
        """Update shipment metadata or apply a manual status override."""
        await self._get_admin(raw_token)
        changes = payload.model_dump(exclude_unset=True)
        if not changes:
            raise ConflictException("At least one shipment field must be provided")
        try:
            shipment = await update_shipment(self.main_database, shipment_id, changes)
            if shipment is None:
                raise NotFoundException("Shipment not found")
            await self.main_database.commit()
            await self.main_database.refresh(shipment)
            logger.info("Shipment updated", extra={"shipment_id": shipment_id})
            return UpdateShipmentResponse(
                shipment=ShipmentUpdatedResponse.model_validate(shipment)
            )
        except ConflictException, NotFoundException:
            await self.main_database.rollback()
            raise
        except IntegrityError as exc:
            await self.main_database.rollback()
            raise ConflictException("Tracking number is already in use") from exc
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception(
                "Failed to update shipment", extra={"shipment_id": shipment_id}
            )
            raise InternalServerException("Failed to update shipment") from exc

    async def _get_person(self, raw_token: str) -> Person:
        try:
            token_person = await get_valid_token_by_hash(
                self.main_database, self.jwt.hash_token(raw_token)
            )
        except Exception as exc:
            logger.exception("Failed to validate shipment access token")
            raise InternalServerException("Failed to validate access token") from exc
        if token_person is None:
            raise UnauthorizedException("Invalid token")
        return token_person[1]

    async def _get_admin(self, raw_token: str) -> Person:
        person = await self._get_person(raw_token)
        if person.role != "Admin":
            raise ForbiddenException("Admin role required")
        return person
