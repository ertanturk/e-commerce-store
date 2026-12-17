"""Async persistence interfaces for payment records."""

from collections.abc import Mapping
from decimal import Decimal
from typing import Literal

from sqlalchemy import exists, func, literal, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.database.models.main.main_model import Order, Payment


async def create_charge_payment(
    session: AsyncSession,
    order_id: int,
    person_id: int,
    method: str,
    installment_count: int,
) -> Payment | None:
    """Create a pending charge for an owned pending order.

    Args:
        session: Database session for the insert.
        order_id: Order to charge.
        person_id: Expected order owner.
        method: Payment method selected for the charge.
        installment_count: Requested number of installments.

    Returns:
        The pending payment, or ``None`` when the order is unavailable.
    """
    if method not in {"Credit Card", "Debit Card", "Bank Transfer"}:
        return None
    if installment_count < 1 or (method != "Credit Card" and installment_count != 1):
        return None
    order = await session.scalar(
        select(Order)
        .where(
            Order.order_id == order_id,
            Order.person_id == person_id,
            Order.status == "Pending",
        )
        .with_hint(Order, "WITH (UPDLOCK, HOLDLOCK)", dialect_name="mssql")
    )
    if order is None:
        return None
    active_charge = exists().where(
        Payment.order_id == order_id,
        Payment.type == "Charge",
        Payment.status.in_(["Pending", "Succeeded", "Refunded"]),
    )
    if await session.scalar(select(literal(True)).where(active_charge)):
        return None
    if order.total_price <= 0:
        return None
    payment = Payment(
        order_id=order_id,
        type="Charge",
        method=method,
        status="Pending",
        amount=order.total_price,
        installment_count=installment_count,
    )
    session.add(payment)
    await session.flush()
    return payment


async def get_payment_by_id(session: AsyncSession, payment_id: int) -> Payment | None:
    """Find a payment by primary key.

    Args:
        session: Database session to query.
        payment_id: Payment identifier.

    Returns:
        The payment record, or ``None`` when it does not exist.
    """
    return await session.get(Payment, payment_id)


async def get_refundable_charge(
    session: AsyncSession, payment_id: int, amount: Decimal
) -> Payment | None:
    """Lock and validate a charge before calling the refund provider.

    Keeping the caller's transaction open while the provider is contacted
    serializes concurrent refund requests for this charge.

    Args:
        session: Database session for the refund transaction.
        payment_id: Parent charge identifier.
        amount: Requested refund amount.

    Returns:
        A locked refundable charge, or ``None`` when it is ineligible.
    """
    parent = await session.scalar(
        select(Payment)
        .where(
            Payment.payment_id == payment_id,
            Payment.type == "Charge",
            Payment.status == "Succeeded",
        )
        .with_hint(Payment, "WITH (UPDLOCK, HOLDLOCK)", dialect_name="mssql")
    )
    if parent is None or amount <= 0 or amount != parent.amount:
        return None
    has_refund = await session.scalar(
        select(literal(True)).where(
            exists().where(Payment.parent_payment_id == payment_id)
        )
    )
    return None if has_refund else parent


async def apply_payment_webhook(
    session: AsyncSession,
    payment_id: int,
    provider_txn_id: str,
    status: Literal["Succeeded", "Failed"],
    failure_reason: str | None = None,
) -> tuple[Payment, Order] | None:
    """Apply a verified provider result and synchronize its order atomically.

    Args:
        session: Database session for the webhook transaction.
        payment_id: Payment attempt receiving the provider result.
        provider_txn_id: Unique provider transaction identifier.
        status: Final charge status from the provider.
        failure_reason: Optional reason supplied for a failed charge.

    Returns:
        The updated payment and order, or ``None`` when the payment is
        unavailable or its state transition is invalid.
    """
    row = (
        await session.execute(
            select(Payment, Order)
            .join(Order, Order.order_id == Payment.order_id)
            .where(
                Payment.payment_id == payment_id,
                Payment.type == "Charge",
            )
            .with_hint(Payment, "WITH (UPDLOCK, HOLDLOCK)", dialect_name="mssql")
            .with_hint(Order, "WITH (UPDLOCK, HOLDLOCK)", dialect_name="mssql")
        )
    ).one_or_none()
    if row is None:
        return None
    payment, order = row[0], row[1]
    if payment.status == status and payment.provider_txn_id == provider_txn_id:
        return payment, order
    if payment.status != "Pending":
        return None
    if status == "Succeeded" and order.status != "Pending":
        return None
    payment.provider_txn_id = provider_txn_id
    payment.status = status
    payment.failure_reason = failure_reason if status == "Failed" else None
    payment.updated_at = func.sysutcdatetime()
    if status == "Succeeded":
        payment.paid_at = func.sysutcdatetime()
        order.status = "Paid"
        order.updated_at = func.sysutcdatetime()
    await session.flush()
    return payment, order


async def list_payments(
    session: AsyncSession,
    *,
    person_id: int | None = None,
    order_id: int | None = None,
    status: str | None = None,
    page: int = 1,
    limit: int = 20,
) -> tuple[list[Payment], int]:
    """List payments with owner, order, status, and pagination filters.

    Args:
        session: Database session to query.
        person_id: Optional owner filter for customer-scoped queries.
        order_id: Optional order filter.
        status: Optional payment status filter.
        page: One-based result page.
        limit: Maximum results per page.

    Returns:
        Matching payment records and the total number of matches.
    """
    filters = []
    if person_id is not None:
        filters.append(Order.person_id == person_id)
    if order_id is not None:
        filters.append(Payment.order_id == order_id)
    if status is not None:
        filters.append(Payment.status == status)
    total = (
        await session.scalar(
            select(func.count(Payment.payment_id))
            .join(Order, Order.order_id == Payment.order_id)
            .where(*filters)
        )
        or 0
    )
    stmt = (
        select(Payment)
        .join(Order, Order.order_id == Payment.order_id)
        .where(*filters)
        .order_by(Payment.created_at.desc(), Payment.payment_id.desc())
        .offset(max(page - 1, 0) * limit)
        .limit(limit)
    )
    return list((await session.scalars(stmt)).all()), total


async def create_refund_payment(
    session: AsyncSession,
    payment_id: int,
    amount: Decimal,
    provider_txn_id: str,
) -> Payment | None:
    """Create a successful refund linked to an eligible charge.

    Args:
        session: Database session for the refund transaction.
        payment_id: Parent charge payment identifier.
        amount: Refund amount.
        provider_txn_id: Transaction identifier returned by the provider.

    Returns:
        The refund payment, or ``None`` when the charge is not refundable.
    """
    if amount <= 0:
        return None
    parent = await session.scalar(
        select(Payment)
        .where(
            Payment.payment_id == payment_id,
            Payment.type == "Charge",
            Payment.status == "Succeeded",
        )
        .with_hint(Payment, "WITH (UPDLOCK, HOLDLOCK)", dialect_name="mssql")
    )
    if parent is None or amount != parent.amount:
        return None
    existing_refund = await session.scalar(
        select(Payment.payment_id).where(Payment.parent_payment_id == payment_id)
    )
    if existing_refund is not None:
        return None
    order = await session.get(Order, parent.order_id)
    if order is None:
        return None
    refund = Payment(
        order_id=parent.order_id,
        parent_payment_id=parent.payment_id,
        provider_txn_id=provider_txn_id,
        type="Refund",
        method=parent.method,
        status="Succeeded",
        amount=amount,
        installment_count=1,
        paid_at=func.sysutcdatetime(),
    )
    parent.status = "Refunded"
    parent.updated_at = func.sysutcdatetime()
    order.status = "Refunded"
    order.updated_at = func.sysutcdatetime()
    session.add(refund)
    await session.flush()
    return refund


async def update_payment(
    session: AsyncSession, payment_id: int, changes: Mapping[str, object]
) -> Payment | None:
    """Update payment fields and its modification timestamp.

    Args:
        session: Database session for the update.
        payment_id: Payment to update.
        changes: Fields explicitly supplied by the payment workflow.

    Returns:
        The updated payment, or ``None`` when it does not exist.
    """
    payment = await get_payment_by_id(session, payment_id)
    if payment is None:
        return None
    allowed_fields = {"provider_txn_id", "failure_reason"}
    update_data = {
        field: value for field, value in changes.items() if field in allowed_fields
    }
    if not update_data:
        return payment
    for field, value in update_data.items():
        setattr(payment, field, value)
    payment.updated_at = func.sysutcdatetime()
    await session.flush()
    return payment
