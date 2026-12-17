"""Order checkout, history, and state-transition workflows."""

import json
import logging
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from math import ceil
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ...database.models.main.main_model import Address, Order, OrderItem, Person
from ...database.models.telemetry.telemetry_model import Event
from ...database.repositories.main.order_repository import (
    cancel_order,
    checkout_order,
    get_order_details,
    list_orders,
    update_order_status,
)
from ...database.repositories.main.person_repository import get_valid_token_by_hash
from ...database.repositories.telemetry.session_repository import (
    create_events,
    get_session_by_token,
    link_session_person,
    update_session_last_seen,
)
from ...schemas.common import PaginationResponse
from ...schemas.order import (
    AdminSalesDay,
    AdminSalesSummary,
    AdminTopProduct,
    CheckoutRequest,
    CheckoutResponse,
    CouponUsageResponse,
    OrderCreatedResponse,
    OrderDetailOrderResponse,
    OrderDetailResponse,
    OrderItemResponse,
    OrderListQuery,
    OrderListResponse,
    OrderResponse,
    OrderStatusResponse,
    UpdateOrderStatusRequest,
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


class OrdersService:
    """Coordinate order persistence, authorization, and order telemetry."""

    def __init__(
        self,
        main_database: AsyncSession,
        telemetry_database: AsyncSession,
        jwt: JWTTokenProvider,
    ) -> None:
        self.main_database = main_database
        self.telemetry_database = telemetry_database
        self.jwt = jwt

    async def checkout(
        self,
        raw_token: str,
        payload: CheckoutRequest,
        session_token: UUID | None = None,
    ) -> CheckoutResponse:
        """Convert the current user's cart into an order atomically."""
        person = await self._get_person(raw_token)
        try:
            address = await self.main_database.scalar(
                select(Address.address_id).where(
                    Address.address_id == payload.shipping_address_id,
                    Address.person_id == person.person_id,
                )
            )
            if address is None:
                raise NotFoundException("Shipping address not found")
            created = await checkout_order(
                self.main_database,
                person.person_id,
                payload.shipping_address_id,
                payload.coupon_code,
                use_billing_profile=payload.use_billing_profile,
            )
            if created is None:
                raise ConflictException(
                    "Cart is empty or checkout requirements are not satisfied"
                )
            order, items, coupon_usage = created
            await self.main_database.commit()
            await self._record_order_placed(
                session_token,
                person.person_id,
                order.order_id,
                payload.coupon_code if coupon_usage is not None else None,
            )
            logger.info(
                "Order placed",
                extra={"person_id": person.person_id, "order_id": order.order_id},
            )
            return CheckoutResponse(
                order=OrderCreatedResponse.model_validate(order),
                items=[OrderItemResponse.model_validate(item) for item in items],
            )
        except ConflictException, NotFoundException:
            await self.main_database.rollback()
            raise
        except IntegrityError as exc:
            await self.main_database.rollback()
            logger.warning("Order checkout violated a database constraint")
            raise ConflictException("Order could not be placed") from exc
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to place order")
            raise InternalServerException("Failed to place order") from exc

    async def list(self, raw_token: str, query: OrderListQuery) -> OrderListResponse:
        """List orders, restricting customer results to their own account."""
        person = await self._get_person(raw_token)
        if person.role != "Admin" and query.person_id not in (None, person.person_id):
            raise ForbiddenException("Cannot list another person's orders")
        person_id = query.person_id if person.role == "Admin" else person.person_id
        try:
            orders, total = await list_orders(
                self.main_database,
                person_id=person_id,
                status=query.status,
                page=query.page,
                limit=query.limit,
            )
            return OrderListResponse(
                items=[OrderResponse.model_validate(order) for order in orders],
                pagination=PaginationResponse(
                    page=query.page,
                    limit=query.limit,
                    total_items=total,
                    total_pages=ceil(total / query.limit) if total else 0,
                ),
            )
        except Exception as exc:
            logger.exception("Failed to list orders")
            raise InternalServerException("Failed to list orders") from exc

    async def admin_sales_summary(self, raw_token: str) -> AdminSalesSummary:
        """Return all-time sales totals and a seven-day revenue trend for admins."""
        person = await self._get_person(raw_token)
        if person.role != "Admin":
            raise ForbiddenException("Admin role required")

        paid_statuses = ("Paid", "Preparing", "Shipped", "Delivered")
        try:
            paid_filter = Order.status.in_(paid_statuses)
            net_sales = await self.main_database.scalar(
                select(func.coalesce(func.sum(Order.total_price), 0)).where(paid_filter)
            )
            paid_orders = await self.main_database.scalar(
                select(func.count()).select_from(Order).where(paid_filter)
            )
            units_sold = await self.main_database.scalar(
                select(func.coalesce(func.sum(OrderItem.quantity), 0))
                .join(Order, Order.order_id == OrderItem.order_id)
                .where(paid_filter)
            )
            product_rows = await self.main_database.execute(
                select(
                    OrderItem.product_name_snapshot,
                    func.sum(OrderItem.quantity).label("units_sold"),
                )
                .join(Order, Order.order_id == OrderItem.order_id)
                .where(paid_filter)
                .group_by(OrderItem.product_name_snapshot)
                .order_by(func.sum(OrderItem.quantity).desc())
                .limit(5)
            )

            today = datetime.now(UTC).date()
            first_day = today - timedelta(days=6)
            trend_rows = await self.main_database.execute(
                select(Order.created_at, Order.total_price).where(
                    paid_filter,
                    Order.created_at
                    >= datetime.combine(first_day, datetime.min.time()),
                )
            )
            trend: dict[date, list[Decimal]] = {}
            for order_date, amount in trend_rows.all():
                day = order_date.date() if isinstance(order_date, datetime) else today
                totals = trend.setdefault(day, [Decimal("0.00"), Decimal(0)])
                totals[0] += Decimal(str(amount))
                totals[1] += Decimal(1)

            daily_sales = [
                AdminSalesDay(
                    day=(first_day + timedelta(days=offset)).strftime("%a"),
                    revenue=trend.get(
                        first_day + timedelta(days=offset),
                        [Decimal("0.00"), Decimal(0)],
                    )[0],
                    order_count=int(
                        trend.get(
                            first_day + timedelta(days=offset),
                            [Decimal("0.00"), Decimal(0)],
                        )[1]
                    ),
                )
                for offset in range(7)
            ]
            return AdminSalesSummary(
                paid_orders=int(paid_orders or 0),
                units_sold=int(units_sold or 0),
                net_sales=Decimal(str(net_sales or 0)),
                daily_sales=daily_sales,
                top_products=[
                    AdminTopProduct(name=row[0], units_sold=int(row[1]))
                    for row in product_rows.all()
                ],
            )
        except Exception as exc:
            logger.exception("Failed to calculate admin sales summary")
            raise InternalServerException("Failed to calculate sales summary") from exc

    async def get(self, raw_token: str, order_id: int) -> OrderDetailResponse:
        """Return an order and its related records to its owner or an admin."""
        person = await self._get_person(raw_token)
        try:
            details = await get_order_details(self.main_database, order_id)
            if details is None:
                raise NotFoundException("Order not found")
            order, items, usage, payments, shipment_groups = details
            if person.role != "Admin" and order.person_id != person.person_id:
                raise ForbiddenException("Order does not belong to this account")
            return OrderDetailResponse(
                order=OrderDetailOrderResponse.model_validate(order),
                items=[OrderItemResponse.model_validate(item) for item in items],
                coupon_usage=(
                    CouponUsageResponse.model_validate(usage) if usage else None
                ),
                payments=payments,
                shipments=[shipment for shipment, _ in shipment_groups],
            )
        except NotFoundException, ForbiddenException:
            raise
        except Exception as exc:
            logger.exception(
                "Failed to load order details", extra={"order_id": order_id}
            )
            raise InternalServerException("Failed to load order") from exc

    async def cancel(self, raw_token: str, order_id: int) -> OrderStatusResponse:
        """Cancel an eligible order and restore its stock."""
        person = await self._get_person(raw_token)
        try:
            order = await self.main_database.scalar(
                select(Order).where(Order.order_id == order_id)
            )
            if order is None:
                raise NotFoundException("Order not found")
            if person.role != "Admin" and order.person_id != person.person_id:
                raise ForbiddenException("Order does not belong to this account")
            updated = await cancel_order(
                self.main_database,
                order_id,
                None if person.role == "Admin" else person.person_id,
            )
            if updated is None:
                raise ConflictException(
                    "Order cannot be cancelled in its current status"
                )
            await self.main_database.commit()
            await self.main_database.refresh(updated)
            logger.info(
                "Order cancelled",
                extra={"order_id": order_id, "person_id": person.person_id},
            )
            return OrderStatusResponse.model_validate(updated)
        except ConflictException, ForbiddenException, NotFoundException:
            await self.main_database.rollback()
            raise
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to cancel order", extra={"order_id": order_id})
            raise InternalServerException("Failed to cancel order") from exc

    async def update_status(
        self, raw_token: str, order_id: int, payload: UpdateOrderStatusRequest
    ) -> OrderStatusResponse:
        """Apply an administrator order-status transition."""
        person = await self._get_person(raw_token)
        if person.role != "Admin":
            raise ForbiddenException("Admin role required")
        try:
            updated = await update_order_status(
                self.main_database, order_id, payload.status
            )
            if updated is None:
                exists = await self.main_database.scalar(
                    select(Order.order_id).where(Order.order_id == order_id)
                )
                if exists is None:
                    raise NotFoundException("Order not found")
                raise ConflictException("Invalid order status transition")
            await self.main_database.commit()
            await self.main_database.refresh(updated)
            logger.info(
                "Order status updated",
                extra={"order_id": order_id, "status": payload.status},
            )
            return OrderStatusResponse.model_validate(updated)
        except ConflictException, ForbiddenException, NotFoundException:
            await self.main_database.rollback()
            raise
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception(
                "Failed to update order status", extra={"order_id": order_id}
            )
            raise InternalServerException("Failed to update order status") from exc

    async def _get_person(self, raw_token: str) -> Person:
        try:
            token_person = await get_valid_token_by_hash(
                self.main_database, self.jwt.hash_token(raw_token)
            )
        except Exception as exc:
            logger.exception("Failed to validate order access token")
            raise InternalServerException("Failed to validate access token") from exc
        if token_person is None:
            raise UnauthorizedException("Invalid token")
        return token_person[1]

    async def _record_order_placed(
        self,
        session_token: UUID | None,
        person_id: int,
        order_id: int,
        coupon_code: str | None = None,
    ) -> None:
        """Persist an order event to an active session without affecting checkout."""
        if session_token is None:
            return
        try:
            session = await get_session_by_token(self.telemetry_database, session_token)
            if session is None or session.person_id not in (None, person_id):
                await self.telemetry_database.rollback()
                return
            if (
                session.person_id is None
                and await link_session_person(
                    self.telemetry_database, session.session_id, person_id
                )
                is None
            ):
                await self.telemetry_database.rollback()
                return
            event_time = datetime.now(UTC).replace(tzinfo=None)
            events = [
                Event(
                    session_id=session.session_id,
                    person_id=person_id,
                    event_type="order_placed",
                    page_url="/orders/checkout",
                    order_id=order_id,
                    occurred_at=event_time,
                )
            ]
            if coupon_code is not None:
                events.append(
                    Event(
                        session_id=session.session_id,
                        person_id=person_id,
                        event_type="coupon_apply",
                        page_url="/orders/checkout",
                        order_id=order_id,
                        metadata_json=json.dumps(
                            {"coupon_code": coupon_code}, ensure_ascii=False
                        ),
                        occurred_at=event_time,
                    )
                )
            await create_events(self.telemetry_database, events)
            await update_session_last_seen(
                self.telemetry_database, session.session_id, event_time
            )
            await self.telemetry_database.commit()
        except Exception:
            await self.telemetry_database.rollback()
            logger.exception(
                "Failed to record order telemetry", extra={"order_id": order_id}
            )
