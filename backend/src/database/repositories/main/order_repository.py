"""Async persistence interfaces for checkout and order history."""

import json
import uuid
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import case, delete, exists, func, literal, select, true, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.database.models.main.main_model import (
    Address,
    Cart,
    CartItem,
    Coupon,
    CouponUsage,
    EArchive,
    Order,
    OrderItem,
    Payment,
    Person,
    Product,
    ProductVariant,
    Shipment,
    ShipmentItem,
)

MONEY = Decimal("0.01")


class _InsufficientStock(Exception):
    """Signal that the checkout stock savepoint must be rolled back."""


ORDER_TRANSITIONS: dict[str, set[str]] = {
    "Pending": {"Paid", "Cancelled"},
    "Paid": {"Preparing", "Refunded"},
    "Preparing": {"Shipped", "Refunded"},
    "Shipped": {"Delivered", "Returned", "Refunded"},
    "Delivered": {"Returned", "Refunded"},
    "Returned": {"Refunded"},
    "Cancelled": set(),
    "Refunded": set(),
}


async def checkout_order(
    session: AsyncSession,
    person_id: int,
    shipping_address_id: int,
    coupon_code: str | None = None,
    *,
    use_billing_profile: bool = False,
) -> tuple[Order, list[OrderItem], CouponUsage | None] | None:
    """Convert a person's cart into an order in one atomic transaction.

    Args:
        session: Database session for the checkout transaction.
        person_id: Owner of the cart and new order.
        shipping_address_id: Address to snapshot onto the order.
        coupon_code: Optional coupon code to redeem.
        use_billing_profile: Whether to snapshot the saved e-archive profile.

    Returns:
        The new order, its item snapshots, and optional coupon usage, or
        ``None`` when checkout prerequisites are not met.
    """
    person = await session.scalar(
        select(Person)
        .where(Person.person_id == person_id, Person.status == "Active")
        .with_hint(Person, "WITH (UPDLOCK, HOLDLOCK)", dialect_name="mssql")
    )
    if person is None:
        return None

    cart_stmt = (
        select(Cart)
        .where(Cart.person_id == person_id)
        .with_hint(Cart, "WITH (UPDLOCK, HOLDLOCK)", dialect_name="mssql")
    )
    cart = await session.scalar(cart_stmt)
    if cart is None:
        return None
    cart_rows = (
        await session.execute(
            select(CartItem, ProductVariant, Product)
            .join(ProductVariant, ProductVariant.variant_id == CartItem.variant_id)
            .join(Product, Product.product_id == ProductVariant.product_id)
            .where(CartItem.cart_id == cart.cart_id)
            .order_by(CartItem.cart_item_id.asc())
        )
    ).all()
    if not cart_rows:
        return None

    address = await session.scalar(
        select(Address).where(
            Address.address_id == shipping_address_id,
            Address.person_id == person_id,
        )
    )
    billing = None
    if use_billing_profile:
        billing = await session.scalar(
            select(EArchive).where(EArchive.person_id == person_id)
        )
    if address is None or (use_billing_profile and billing is None):
        return None
    if any(
        not variant.is_active or not product.is_active or item.quantity < 1
        for item, variant, product in cart_rows
    ):
        return None

    priced_items: list[tuple[CartItem, ProductVariant, Product, Decimal, Decimal]] = []
    subtotal = Decimal("0.00")
    discounted_items_total = Decimal("0.00")
    for item, variant, product in cart_rows:
        base_price = Decimal(variant.base_price).quantize(MONEY, rounding=ROUND_HALF_UP)
        unit_price = Decimal(variant.discount_price or variant.base_price).quantize(
            MONEY, rounding=ROUND_HALF_UP
        )
        subtotal += base_price * item.quantity
        discounted_items_total += unit_price * item.quantity
        priced_items.append((item, variant, product, base_price, unit_price))

    coupon: Coupon | None = None
    coupon_discount = Decimal("0.00")
    if coupon_code:
        coupon = await session.scalar(
            select(Coupon)
            .where(
                Coupon.code == coupon_code.strip().upper(),
                Coupon.is_active == true(),
                Coupon.valid_from <= func.sysutcdatetime(),
                Coupon.valid_until >= func.sysutcdatetime(),
            )
            .with_hint(Coupon, "WITH (UPDLOCK, HOLDLOCK)", dialect_name="mssql")
        )
        if coupon is None:
            return None
        if (
            coupon.min_order_amount is not None
            and discounted_items_total < coupon.min_order_amount
        ):
            return None
        usage_total, user_usage = (
            await session.execute(
                select(
                    func.count(CouponUsage.coupon_usage_id),
                    func.coalesce(
                        func.sum(
                            case((CouponUsage.person_id == person_id, 1), else_=0)
                        ),
                        0,
                    ),
                ).where(CouponUsage.coupon_id == coupon.coupon_id)
            )
        ).one()
        if (
            coupon.usage_limit_total is not None
            and usage_total >= coupon.usage_limit_total
        ):
            return None
        if (
            coupon.usage_limit_per_person is not None
            and user_usage >= coupon.usage_limit_per_person
        ):
            return None
        if coupon.discount_type == "Percentage":
            coupon_discount = (
                discounted_items_total * coupon.discount_value / Decimal(100)
            )
            if coupon.max_discount is not None:
                coupon_discount = min(coupon_discount, coupon.max_discount)
        else:
            coupon_discount = min(coupon.discount_value, discounted_items_total)
        coupon_discount = min(
            coupon_discount.quantize(MONEY, rounding=ROUND_HALF_UP),
            discounted_items_total,
        )

    shares = [Decimal("0.00") for _ in priced_items]
    if coupon_discount:
        for index, (_, _, _, _, unit_price) in enumerate(priced_items):
            line_total = unit_price * priced_items[index][0].quantity
            shares[index] = (
                coupon_discount * line_total / discounted_items_total
            ).quantize(MONEY, rounding=ROUND_HALF_UP)
        remainder = coupon_discount - sum(shares, Decimal("0.00"))
        largest_index = max(
            range(len(priced_items)),
            key=lambda index: priced_items[index][4] * priced_items[index][0].quantity,
        )
        shares[largest_index] += remainder

    now = datetime.now(UTC)
    order = Order(
        person_id=person_id,
        order_number=f"ORD-{now:%Y%m%d}-{uuid.uuid4().hex[:12].upper()}",
        status="Pending",
        subtotal=subtotal.quantize(MONEY, rounding=ROUND_HALF_UP),
        total_discount=(subtotal - discounted_items_total + coupon_discount).quantize(
            MONEY, rounding=ROUND_HALF_UP
        ),
        total_kdv=Decimal("0.00"),
        shipping_cost=Decimal("0.00"),
        total_price=(discounted_items_total - coupon_discount).quantize(
            MONEY, rounding=ROUND_HALF_UP
        ),
        shipping_address_snapshot=json.dumps(
            {
                key: getattr(address, key)
                for key in (
                    "title",
                    "recipient_name",
                    "recipient_phone",
                    "country",
                    "province",
                    "district",
                    "neighborhood",
                    "street",
                    "building_no",
                    "apartment_no",
                    "zip_code",
                )
            },
            ensure_ascii=False,
            default=str,
        ),
        billing_snapshot=json.dumps(
            {
                key: getattr(billing, key)
                for key in (
                    "customer_type",
                    "company_title",
                    "tax_office",
                    "tax_number",
                )
            }
            if billing is not None
            else {
                "customer_type": "Individual",
                "recipient_name": address.recipient_name,
                "recipient_phone": address.recipient_phone,
                "billing_address": {
                    key: getattr(address, key)
                    for key in (
                        "country",
                        "province",
                        "district",
                        "neighborhood",
                        "street",
                        "building_no",
                        "apartment_no",
                        "zip_code",
                    )
                },
            },
            ensure_ascii=False,
            default=str,
        ),
        billing_tc_no=billing.tc_no if billing is not None else None,
    )
    try:
        async with session.begin_nested():
            for cart_item, variant, _, _, _ in priced_items:
                reserved = await session.execute(
                    update(ProductVariant)
                    .where(
                        ProductVariant.variant_id == variant.variant_id,
                        ProductVariant.is_active == true(),
                        ProductVariant.stock >= cart_item.quantity,
                    )
                    .values(stock=ProductVariant.stock - cart_item.quantity)
                    .returning(ProductVariant.variant_id)
                )
                if reserved.scalar_one_or_none() is None:
                    raise _InsufficientStock
    except _InsufficientStock:
        return None

    session.add(order)
    await session.flush()
    await session.refresh(order)
    order_items: list[OrderItem] = []
    for index, (cart_item, variant, product, base_price, unit_price) in enumerate(
        priced_items
    ):
        line_gross = unit_price * cart_item.quantity
        line_price = line_gross - shares[index]
        tax = (
            line_price
            - line_price / (Decimal(1) + Decimal(variant.kdv_rate) / Decimal(100))
        ).quantize(MONEY, rounding=ROUND_HALF_UP)
        order_items.append(
            OrderItem(
                order_id=order.order_id,
                variant_id=variant.variant_id,
                product_name_snapshot=product.name,
                sku_snapshot=variant.sku,
                color_snapshot=variant.color,
                size_snapshot=variant.size,
                quantity=cart_item.quantity,
                base_unit_price=base_price,
                unit_price=unit_price,
                coupon_discount=shares[index],
                kdv_rate=variant.kdv_rate,
                total_kdv=tax,
                total_price=line_price,
            )
        )
    order.total_kdv = sum((item.total_kdv for item in order_items), Decimal("0.00"))
    session.add_all(order_items)
    usage = None
    if coupon is not None and coupon_discount > 0:
        usage = CouponUsage(
            coupon_id=coupon.coupon_id,
            person_id=person_id,
            order_id=order.order_id,
            discount_applied=coupon_discount,
        )
        session.add(usage)
    await session.execute(delete(CartItem).where(CartItem.cart_id == cart.cart_id))
    await session.flush()
    return order, order_items, usage


async def account_has_in_flight_orders(session: AsyncSession, person_id: int) -> bool:
    """Return whether an account has an order that is still being fulfilled.

    Pending, paid, preparing, and shipped orders prevent account closure.

    Args:
        session: Database session used to check the account's orders.
        person_id: Account whose orders are checked.

    Returns:
        Whether the account has an in-flight order.
    """
    # Serialize this check with checkout, which locks the same person row.
    await session.scalar(
        select(Person.person_id)
        .where(Person.person_id == person_id)
        .with_hint(Person, "WITH (UPDLOCK, HOLDLOCK)", dialect_name="mssql")
    )
    stmt = select(literal(True)).where(
        exists().where(
            Order.person_id == person_id,
            Order.status.in_(("Pending", "Paid", "Preparing", "Shipped")),
        )
    )
    return bool(await session.scalar(stmt))


async def list_orders(
    session: AsyncSession,
    *,
    person_id: int | None = None,
    status: str | None = None,
    page: int = 1,
    limit: int = 20,
) -> tuple[list[Order], int]:
    """List orders with optional owner and status filters.

    Args:
        session: Database session to query.
        person_id: Optional owner filter; required for customer-scoped queries.
        status: Optional order status filter.
        page: One-based result page.
        limit: Maximum results per page.

    Returns:
        Matching orders and the total number of matches.
    """
    filters = []
    if person_id is not None:
        filters.append(Order.person_id == person_id)
    if status is not None:
        filters.append(Order.status == status)
    total = (
        await session.scalar(select(func.count()).select_from(Order).where(*filters))
        or 0
    )
    stmt = (
        select(Order)
        .where(*filters)
        .order_by(Order.created_at.desc(), Order.order_id.desc())
        .offset(max(page - 1, 0) * limit)
        .limit(limit)
    )
    return list((await session.scalars(stmt)).all()), total


async def get_order_details(
    session: AsyncSession, order_id: int, person_id: int | None = None
) -> (
    tuple[
        Order,
        list[OrderItem],
        CouponUsage | None,
        list[Payment],
        list[tuple[Shipment, list[ShipmentItem]]],
    ]
    | None
):
    """Load an order and its items, redemption, payments, and shipments.

    Args:
        session: Database session to query.
        order_id: Order identifier.
        person_id: Optional owner constraint for customer access.

    Returns:
        The order and related records, or ``None`` when it is unavailable.
    """
    order_stmt = select(Order).where(Order.order_id == order_id)
    if person_id is not None:
        order_stmt = order_stmt.where(Order.person_id == person_id)
    order = await session.scalar(order_stmt)
    if order is None:
        return None
    items = list(
        (
            await session.scalars(
                select(OrderItem)
                .where(OrderItem.order_id == order_id)
                .order_by(OrderItem.order_item_id.asc())
            )
        ).all()
    )
    usage = await session.scalar(
        select(CouponUsage).where(CouponUsage.order_id == order_id)
    )
    payments = list(
        (
            await session.scalars(
                select(Payment)
                .where(Payment.order_id == order_id)
                .order_by(Payment.created_at.asc(), Payment.payment_id.asc())
            )
        ).all()
    )
    shipments = list(
        (
            await session.scalars(
                select(Shipment)
                .where(Shipment.order_id == order_id)
                .order_by(Shipment.created_at.asc(), Shipment.shipment_id.asc())
            )
        ).all()
    )
    shipment_details = []
    for shipment in shipments:
        shipment_items = list(
            (
                await session.scalars(
                    select(ShipmentItem)
                    .where(ShipmentItem.shipment_id == shipment.shipment_id)
                    .order_by(ShipmentItem.shipment_item_id.asc())
                )
            ).all()
        )
        shipment_details.append((shipment, shipment_items))
    return order, items, usage, payments, shipment_details


async def cancel_order(
    session: AsyncSession, order_id: int, person_id: int | None = None
) -> Order | None:
    """Cancel an eligible order and restore its reserved stock atomically.

    Args:
        session: Database session for the cancellation transaction.
        order_id: Order to cancel.
        person_id: Optional owner constraint for customer access.

    Returns:
        The updated order, or ``None`` when it is not found or not owned.
    """
    stmt = (
        select(Order)
        .where(Order.order_id == order_id)
        .with_hint(Order, "WITH (UPDLOCK, HOLDLOCK)", dialect_name="mssql")
    )
    if person_id is not None:
        stmt = stmt.where(Order.person_id == person_id)
    order = await session.scalar(stmt)
    if order is None or order.status != "Pending":
        return None
    if await restore_order_stock(session, order_id) == 0:
        return None
    order.status = "Cancelled"
    order.updated_at = func.sysutcdatetime()
    await session.flush()
    return order


async def update_order_status(
    session: AsyncSession, order_id: int, status: str
) -> Order | None:
    """Update an order's status after validating its state transition.

    Args:
        session: Database session for the update.
        order_id: Order to update.
        status: Requested order status.

    Returns:
        The updated order, or ``None`` when it does not exist.
    """
    order = await session.scalar(
        select(Order)
        .where(Order.order_id == order_id)
        .with_hint(Order, "WITH (UPDLOCK, HOLDLOCK)", dialect_name="mssql")
    )
    if order is None:
        return None
    if status == order.status:
        return order
    if status not in ORDER_TRANSITIONS.get(order.status, set()):
        return None
    if status == "Cancelled":
        return await cancel_order(session, order_id)

    related_state = {
        "Paid": exists().where(
            Payment.order_id == order_id,
            Payment.type == "Charge",
            Payment.status == "Succeeded",
        ),
        "Preparing": exists().where(
            Shipment.order_id == order_id,
            Shipment.type == "Outbound",
            Shipment.status == "Preparing",
        ),
        "Shipped": exists().where(
            Shipment.order_id == order_id,
            Shipment.type == "Outbound",
            Shipment.status.in_(["Shipped", "In Transit"]),
        ),
        "Delivered": exists().where(
            Shipment.order_id == order_id,
            Shipment.type == "Outbound",
            Shipment.status == "Delivered",
        ),
        "Returned": exists().where(
            Shipment.order_id == order_id,
            Shipment.status == "Returned",
        ),
        "Refunded": exists().where(
            Payment.order_id == order_id,
            Payment.type == "Refund",
            Payment.status == "Succeeded",
        ),
    }
    if status in related_state and not await session.scalar(
        select(literal(True)).where(related_state[status])
    ):
        return None
    order.status = status
    order.updated_at = func.sysutcdatetime()
    await session.flush()
    return order


async def decrement_variant_stock(
    session: AsyncSession, variant_id: int, quantity: int
) -> bool:
    """Atomically reserve stock when sufficient active stock is available.

    Args:
        session: Database session for the stock update.
        variant_id: Variant whose stock is reserved.
        quantity: Number of units to reserve.

    Returns:
        Whether the requested quantity was reserved.
    """
    if quantity <= 0:
        return False
    stmt = (
        update(ProductVariant)
        .where(
            ProductVariant.variant_id == variant_id,
            ProductVariant.is_active == true(),
            ProductVariant.stock >= quantity,
        )
        .values(stock=ProductVariant.stock - quantity)
        .returning(ProductVariant.variant_id)
    )
    result = await session.scalar(stmt)
    await session.flush()
    return result is not None


async def restore_order_stock(session: AsyncSession, order_id: int) -> int:
    """Restore stock for all items in an order being cancelled.

    Args:
        session: Database session for the stock updates.
        order_id: Order whose item quantities are restored.

    Returns:
        The number of variant rows updated.
    """
    quantities = (
        await session.execute(
            select(OrderItem.variant_id, func.sum(OrderItem.quantity))
            .where(OrderItem.order_id == order_id)
            .group_by(OrderItem.variant_id)
        )
    ).all()
    updated = 0
    for variant_id, quantity in quantities:
        result = await session.execute(
            update(ProductVariant)
            .where(ProductVariant.variant_id == variant_id)
            .values(stock=ProductVariant.stock + quantity)
            .returning(ProductVariant.variant_id)
        )
        if result.scalar_one_or_none() is not None:
            updated += 1
    await session.flush()
    return updated
