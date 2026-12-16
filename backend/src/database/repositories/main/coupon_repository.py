"""Async persistence interfaces for coupons and redemptions."""

from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import case, func, or_, select, true, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.database.models.main.main_model import Coupon, CouponUsage


async def get_coupon_by_code(session: AsyncSession, code: str) -> Coupon | None:
    """Find a coupon by its normalized unique code.

    Args:
        session: Database session to query.
        code: Uppercase coupon code.

    Returns:
        The coupon record, or ``None`` when it does not exist.
    """
    stmt = select(Coupon).where(Coupon.code == code)
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def get_coupon_by_id(session: AsyncSession, coupon_id: int) -> Coupon | None:
    """Find a coupon by primary key.

    Args:
        session: Database session to query.
        coupon_id: Coupon identifier.

    Returns:
        The coupon record, or ``None`` when it does not exist.
    """
    return await session.scalar(select(Coupon).where(Coupon.coupon_id == coupon_id))


async def get_coupon_usage_counts(
    session: AsyncSession, coupon_id: int, person_id: int
) -> tuple[int, int]:
    """Count total and per-person redemptions of a coupon.

    Args:
        session: Database session to query.
        coupon_id: Coupon whose redemptions are counted.
        person_id: Person-specific usage scope.

    Returns:
        A tuple containing total redemptions and this person's redemptions.
    """
    stmt = (
        select(
            func.count().label("total_usage"),
            func.coalesce(
                func.sum(case((CouponUsage.person_id == person_id, 1), else_=0)),
                0,
            ).label("person_redemption"),
        )
        .select_from(CouponUsage)
        .where(CouponUsage.coupon_id == coupon_id)
    )

    row = (await session.execute(stmt)).one()
    return row.total_usage, row.person_redemption


async def validate_coupon_for_cart(
    session: AsyncSession,
    person_id: int,
    code: str,
    items_total: Decimal,
) -> tuple[Coupon, Decimal, Decimal] | None:
    """Validate a coupon against a person's current cart without redeeming it.

    Args:
        session: Database session to query.
        person_id: Person attempting to use the coupon.
        code: Normalized coupon code.
        items_total: Current cart total before shipping.

    Returns:
        The coupon, estimated discount, and final item total, or ``None``
        when the coupon is missing or invalid for this cart.
    """
    now = datetime.now(UTC).replace(tzinfo=None)
    usage_subq = (
        select(
            CouponUsage.coupon_id.label("coupon_id"),
            func.count().label("total_usage"),
            func.coalesce(
                func.sum(case((CouponUsage.person_id == person_id, 1), else_=0)),
                0,
            ).label("person_redemption"),
        )
        .group_by(CouponUsage.coupon_id)
        .subquery()
    )
    total_usage = func.coalesce(usage_subq.c.total_usage, 0)
    person_redemption = func.coalesce(usage_subq.c.person_redemption, 0)
    stmt = (
        select(Coupon)
        .outerjoin(usage_subq, Coupon.coupon_id == usage_subq.c.coupon_id)
        .where(
            Coupon.code == code,
            Coupon.is_active == true(),
            Coupon.valid_from <= now,
            Coupon.valid_until > now,
            or_(
                Coupon.min_order_amount.is_(None),
                items_total >= Coupon.min_order_amount,
            ),
            or_(
                Coupon.usage_limit_total.is_(None),
                total_usage < Coupon.usage_limit_total,
            ),
            or_(
                Coupon.usage_limit_per_person.is_(None),
                person_redemption < Coupon.usage_limit_per_person,
            ),
        )
    )
    coupon = await session.scalar(stmt)
    if coupon is None:
        return None

    if coupon.discount_type == "Percentage":
        discount = (items_total * coupon.discount_value) / Decimal(100)
        if coupon.max_discount is not None:
            discount = min(discount, coupon.max_discount)
    else:
        discount = min(coupon.discount_value, items_total)

    final_total = max(items_total - discount, Decimal("0.00"))
    return coupon, discount, final_total


async def list_coupons(
    session: AsyncSession,
    *,
    is_active: bool | None = None,
    page: int = 1,
    limit: int = 20,
) -> tuple[list[tuple[Coupon, int]], int]:
    """List coupons with redemption counts and pagination.

    Args:
        session: Database session to query.
        is_active: Optional active-state filter.
        page: One-based result page.
        limit: Maximum results per page.

    Returns:
        Coupon and redemption-count rows with the total matching count.
    """
    count_stmt = select(func.count()).select_from(Coupon)
    if is_active is not None:
        count_stmt = count_stmt.where(Coupon.is_active == is_active)
    total = await session.scalar(count_stmt) or 0

    if total == 0:
        return [], 0

    usage_subq = (
        select(CouponUsage.coupon_id, func.count().label("usage_count"))
        .group_by(CouponUsage.coupon_id)
        .subquery()
    )

    usage_count_col = func.coalesce(usage_subq.c.usage_count, 0).label("usage_count")
    stmt = (
        select(Coupon, usage_count_col)
        .outerjoin(usage_subq, Coupon.coupon_id == usage_subq.c.coupon_id)
        .order_by(Coupon.coupon_id.desc())
    )

    if is_active is not None:
        stmt = stmt.where(Coupon.is_active == is_active)

    offset = (page - 1) * limit
    stmt = stmt.offset(offset).limit(limit)

    result = await session.execute(stmt)
    rows = [(row[0], row[1]) for row in result.all()]
    return rows, total


async def create_coupon(session: AsyncSession, coupon: Coupon) -> Coupon:
    """Create a coupon after its values have been validated.

    Args:
        session: Database session for the insert.
        coupon: Coupon values to persist.

    Returns:
        The persisted coupon record.
    """
    session.add(coupon)
    await session.flush()
    return coupon


async def update_coupon(
    session: AsyncSession, coupon_id: int, changes: Mapping[str, object]
) -> Coupon | None:
    """Update coupon fields and its modification timestamp.

    Args:
        session: Database session for the update.
        coupon_id: Coupon to update.
        changes: Fields explicitly supplied by the update request.

    Returns:
        The updated coupon, or ``None`` when it does not exist.
    """
    update_data = dict(changes)
    update_data.pop("updated_at", None)

    if not update_data:
        stmt = select(Coupon).where(Coupon.coupon_id == coupon_id)
        return await session.scalar(stmt)

    update_data["updated_at"] = func.sysutcdatetime()

    stmt = (
        update(Coupon)
        .where(Coupon.coupon_id == coupon_id)
        .values(**update_data)
        .returning(Coupon)
    )

    return await session.scalar(stmt)


async def create_coupon_usage(session: AsyncSession, usage: CouponUsage) -> CouponUsage:
    """Record a coupon redemption for an order.

    Args:
        session: Database session for the insert.
        usage: Coupon, person, order, and discount details.

    Returns:
        The persisted redemption record.
    """
    session.add(usage)
    await session.flush()
    return usage


async def redeem_coupon_for_order(
    session: AsyncSession,
    person_id: int,
    order_id: int,
    code: str,
    items_total: Decimal,
) -> tuple[Coupon, CouponUsage, Decimal, Decimal] | None:
    """Lock the coupon row, validate limits atomically, and record redemption.

    Args:
        session: Database session for the operation.
        person_id: ID of the person redeeming the coupon.
        order_id: ID of the order being redeemed.
        code: Coupon code to redeem.
        items_total: Total amount of the order.

    Returns:
        A tuple containing the coupon, usage, discount, and final total. or None when the coupon is missing or invalid.
    """

    now = datetime.now(UTC).replace(tzinfo=None)

    coupon_stmt = (
        select(Coupon)
        .where(
            Coupon.code == code,
            Coupon.is_active == true(),
            Coupon.valid_from <= now,
            Coupon.valid_until > now,
        )
        .with_hint(Coupon, "WITH (UPDLOCK, HOLDLOCK)", dialect_name="mssql")
    )
    coupon = await session.scalar(coupon_stmt)
    if coupon is None:
        return None

    if coupon.min_order_amount is not None and items_total < coupon.min_order_amount:
        return None

    total_usage, person_redemption = await get_coupon_usage_counts(
        session, coupon.coupon_id, person_id
    )

    if coupon.usage_limit_total is not None and total_usage >= coupon.usage_limit_total:
        return None

    if (
        coupon.usage_limit_per_person is not None
        and person_redemption >= coupon.usage_limit_per_person
    ):
        return None

    if coupon.discount_type == "Percentage":
        discount = (items_total * coupon.discount_value) / Decimal(100)
        if coupon.max_discount is not None:
            discount = min(discount, coupon.max_discount)
    else:
        discount = min(coupon.discount_value, items_total)

    final_total = max(items_total - discount, Decimal("0.00"))

    usage = CouponUsage(
        coupon_id=coupon.coupon_id,
        person_id=person_id,
        order_id=order_id,
        discount_applied=discount,
    )
    session.add(usage)
    await session.flush()

    return coupon, usage, discount, final_total
