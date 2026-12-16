"""Async persistence interfaces for shipments and shipment items."""

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.database.models.main.main_model import Order, OrderItem, Shipment, ShipmentItem

VALID_TRANSITIONS: dict[str, set[str]] = {
    "Preparing": {"Shipped"},
    "Shipped": {"In Transit", "Delivered", "Returned"},
    "In Transit": {"Delivered", "Returned"},
    "Delivered": {"Returned"},
    "Returned": set(),
}


async def create_shipment_with_items(
    session: AsyncSession,
    shipment: Shipment,
    items: Sequence[ShipmentItem],
) -> tuple[Shipment, list[ShipmentItem]] | None:
    """Create a shipment and its items within the caller's transaction.

    Args:
        session: Database session for the shipment transaction.
        shipment: Shipment values to persist.
        items: Order items and quantities assigned to the shipment.

    Returns:
        The persisted shipment and items, or ``None`` when order rules fail.
    """
    if not items or shipment.type not in {"Outbound", "Return"}:
        return None
    order = await session.scalar(
        select(Order)
        .where(Order.order_id == shipment.order_id)
        .with_hint(Order, "WITH (UPDLOCK, HOLDLOCK)", dialect_name="mssql")
    )
    if order is None:
        return None
    existing_shipment = await session.scalar(
        select(Shipment.shipment_id).where(
            Shipment.order_id == shipment.order_id,
            Shipment.type == shipment.type,
        )
    )
    if existing_shipment is not None:
        return None

    order_items = list(
        (
            await session.scalars(
                select(OrderItem).where(OrderItem.order_id == shipment.order_id)
            )
        ).all()
    )
    if not order_items:
        return None
    order_item_quantities = {
        order_item.order_item_id: order_item.quantity for order_item in order_items
    }
    requested_quantities = {item.order_item_id: item.quantity for item in items}
    if len(requested_quantities) != len(items) or any(
        quantity < 1 for quantity in requested_quantities.values()
    ):
        return None
    if not requested_quantities.keys() <= order_item_quantities.keys():
        return None

    if shipment.type == "Outbound":
        if order.status not in {"Paid", "Preparing"}:
            return None
        if requested_quantities != order_item_quantities:
            return None
    else:
        outbound = await session.scalar(
            select(Shipment).where(
                Shipment.order_id == shipment.order_id,
                Shipment.type == "Outbound",
                Shipment.status == "Delivered",
            )
        )
        if outbound is None:
            return None
        outbound_quantities = dict(
            (
                await session.execute(
                    select(ShipmentItem.order_item_id, ShipmentItem.quantity).where(
                        ShipmentItem.shipment_id == outbound.shipment_id
                    )
                )
            ).all()
        )
        if any(
            quantity > outbound_quantities.get(order_item_id, 0)
            for order_item_id, quantity in requested_quantities.items()
        ):
            return None

    shipment.status = "Preparing"
    persisted_items = list(items)
    async with session.begin_nested():
        if shipment.type == "Outbound":
            order.status = "Preparing"
            order.updated_at = func.sysutcdatetime()
        session.add(shipment)
        await session.flush()
        for item in persisted_items:
            item.shipment_id = shipment.shipment_id
        session.add_all(persisted_items)
        await session.flush()
    return shipment, persisted_items


async def get_shipment_by_tracking_number(
    session: AsyncSession, tracking_number: str
) -> Shipment | None:
    """Find a shipment by its unique tracking number.

    Args:
        session: Database session to query.
        tracking_number: Carrier tracking identifier.

    Returns:
        The shipment record, or ``None`` when it does not exist.
    """
    stmt = select(Shipment).where(Shipment.tracking_number == tracking_number)
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def update_shipment_from_webhook(
    session: AsyncSession,
    tracking_number: str,
    status: Literal["Shipped", "In Transit", "Delivered", "Returned"],
    occurred_at: datetime | None = None,
) -> tuple[Shipment, Order] | None:
    """Apply a carrier update idempotently and synchronize order status.

    Args:
        session: Database session for the webhook transaction.
        tracking_number: Shipment tracking identifier.
        status: Carrier-reported shipment status.
        occurred_at: Optional timestamp reported by the carrier.

    Returns:
        The updated shipment and order, or ``None`` when the shipment is
        unavailable or the transition is invalid.
    """
    event_time = occurred_at or datetime.now(UTC)
    stmt = (
        select(Shipment, Order)
        .join(Order, Order.order_id == Shipment.order_id)
        .where(Shipment.tracking_number == tracking_number)
        .with_hint(Shipment, "WITH (UPDLOCK, HOLDLOCK)", dialect_name="mssql")
        .with_hint(Order, "WITH (UPDLOCK, HOLDLOCK)", dialect_name="mssql")
    )
    row = (await session.execute(stmt)).one_or_none()
    if row is None:
        return None

    shipment, order = row[0], row[1]
    if shipment.status in {"Delivered", "Returned", "Cancelled"}:
        return shipment, order
    if shipment.status == status:
        return shipment, order

    allowed = VALID_TRANSITIONS.get(shipment.status, set())
    if status not in allowed:
        return None

    shipment.status = status
    shipment.updated_at = func.sysutcdatetime()
    if status == "Shipped":
        shipment.shipped_at = event_time
    if status in {"Delivered", "Returned"}:
        shipment.delivered_at = event_time
    if shipment.type == "Outbound":
        if status in {"Shipped", "In Transit"}:
            order.status = "Shipped"
        elif status == "Delivered":
            order.status = "Delivered"
        elif status == "Returned":
            order.status = "Returned"
        order.updated_at = func.sysutcdatetime()
    elif shipment.type == "Return" and status == "Returned":
        order.status = "Returned"
        order.updated_at = func.sysutcdatetime()

    await session.flush()
    return shipment, order


async def list_shipments(
    session: AsyncSession,
    *,
    person_id: int | None = None,
    order_id: int | None = None,
    status: str | None = None,
    page: int = 1,
    limit: int = 20,
) -> tuple[list[Shipment], int]:
    """List shipments with owner, order, status, and pagination filters.

    Args:
        session: Database session to query.
        person_id: Optional owner filter for customer-scoped queries.
        order_id: Optional order filter.
        status: Optional shipment status filter.
        page: One-based result page.
        limit: Maximum results per page.

    Returns:
        Matching shipment records and the total number of matches.
    """
    filters = []
    if person_id is not None:
        filters.append(Order.person_id == person_id)
    if order_id is not None:
        filters.append(Shipment.order_id == order_id)
    if status is not None:
        filters.append(Shipment.status == status)
    total = (
        await session.scalar(
            select(func.count(Shipment.shipment_id))
            .join(Order, Order.order_id == Shipment.order_id)
            .where(*filters)
        )
        or 0
    )
    stmt = (
        select(Shipment)
        .join(Order, Order.order_id == Shipment.order_id)
        .where(*filters)
        .order_by(Shipment.created_at.desc(), Shipment.shipment_id.desc())
        .offset(max(page - 1, 0) * limit)
        .limit(limit)
    )
    return list((await session.scalars(stmt)).all()), total


async def update_shipment(
    session: AsyncSession,
    shipment_id: int,
    changes: Mapping[str, object],
) -> Shipment | None:
    """Update shipment metadata or status and synchronize related timestamps.

    Args:
        session: Database session for the update transaction.
        shipment_id: Shipment to update.
        changes: Fields explicitly supplied by the update request.

    Returns:
        The updated shipment, or ``None`` when it does not exist.
    """
    shipment = await session.get(Shipment, shipment_id)
    if shipment is None:
        return None
    order = await session.scalar(
        select(Order)
        .where(Order.order_id == shipment.order_id)
        .with_hint(Order, "WITH (UPDLOCK, HOLDLOCK)", dialect_name="mssql")
    )
    if order is None:
        return None
    allowed_fields = {"carrier", "tracking_number", "tracking_url"}
    for field, value in changes.items():
        if field in allowed_fields:
            setattr(shipment, field, value)

    requested_status = changes.get("status")
    if requested_status is not None:
        if not isinstance(requested_status, str):
            return None
        allowed_statuses = {
            "Preparing",
            "Shipped",
            "In Transit",
            "Delivered",
            "Returned",
            "Cancelled",
        }
        if requested_status not in allowed_statuses:
            return None
        previous_status = shipment.status
        shipment.status = requested_status
        event_time = func.sysutcdatetime()
        if requested_status == "Shipped" and previous_status != "Shipped":
            shipment.shipped_at = event_time
        if (
            requested_status in {"Delivered", "Returned"}
            and previous_status != requested_status
        ):
            shipment.delivered_at = event_time
        if shipment.type == "Outbound":
            if requested_status in {"Shipped", "In Transit"}:
                order.status = "Shipped"
            elif requested_status == "Delivered":
                order.status = "Delivered"
            elif requested_status == "Returned":
                order.status = "Returned"
        elif shipment.type == "Return" and requested_status == "Returned":
            order.status = "Returned"
        order.updated_at = event_time

    shipment.updated_at = func.sysutcdatetime()
    await session.flush()
    return shipment


async def list_shipment_items(
    session: AsyncSession, shipment_id: int
) -> list[ShipmentItem]:
    """List order items assigned to a shipment.

    Args:
        session: Database session to query.
        shipment_id: Shipment whose items are requested.

    Returns:
        Shipment item records.
    """
    stmt = (
        select(ShipmentItem)
        .where(ShipmentItem.shipment_id == shipment_id)
        .order_by(ShipmentItem.shipment_item_id.asc())
    )
    return list((await session.scalars(stmt)).all())
