"""SQLite integration checks for payment persistence and read/write overlap.

These tests use independent sessions against SQLite. SQLite does not reproduce
SQL Server's UPDLOCK/HOLDLOCK behavior, so they verify persisted repository
results and read/write compatibility, not production lock serialization.
"""

from __future__ import annotations

import asyncio
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from src.database.repositories.main.payment_repository import (
    create_charge_payment,
    create_refund_payment,
    get_refundable_charge,
    list_payments,
)

pytestmark = pytest.mark.asyncio


async def create_payment_tables(
    engine: AsyncEngine, *, seed_charge: bool = False
) -> None:
    """Create the minimal mapped order/payment tables used by the repository."""
    async with engine.begin() as connection:
        await connection.exec_driver_sql(
            'CREATE TABLE "Order" ('
            "order_id INTEGER PRIMARY KEY, person_id INTEGER NOT NULL, "
            "order_number TEXT NOT NULL, status TEXT NOT NULL, subtotal NUMERIC NOT NULL, "
            "total_discount NUMERIC NOT NULL, total_kdv NUMERIC NOT NULL, "
            "shipping_cost NUMERIC NOT NULL, total_price NUMERIC NOT NULL, "
            "shipping_address_snapshot TEXT NOT NULL, billing_snapshot TEXT NOT NULL, "
            "billing_tc_no TEXT, created_at DATETIME NOT NULL, updated_at DATETIME)"
        )
        await connection.exec_driver_sql(
            'CREATE TABLE "Payment" ('
            "payment_id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL, "
            "parent_payment_id INTEGER, provider_txn_id TEXT, type TEXT NOT NULL, "
            "method TEXT NOT NULL, status TEXT NOT NULL, amount NUMERIC NOT NULL, "
            "installment_count INTEGER NOT NULL, failure_reason TEXT, paid_at DATETIME, "
            "created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at DATETIME)"
        )
        await connection.exec_driver_sql(
            'INSERT INTO "Order" VALUES '
            "(12, 7, 'ord-12', 'Pending', 45.5, 0, 0, 0, 45.5, '{}', '{}', "
            "NULL, CURRENT_TIMESTAMP, NULL)"
        )
        if seed_charge:
            await connection.exec_driver_sql(
                'INSERT INTO "Payment" '
                "(payment_id, order_id, type, method, status, amount, installment_count, "
                "provider_txn_id, paid_at) VALUES "
                "(41, 12, 'Charge', 'Credit Card', 'Succeeded', 45.5, 1, "
                "'charge-txn', CURRENT_TIMESTAMP)"
            )
            await connection.exec_driver_sql(
                "UPDATE \"Order\" SET status = 'Paid' WHERE order_id = 12"
            )


async def test_payment_repository_create_overlaps_independent_read_and_persists(
    sqlite_engine: AsyncEngine,
    sqlite_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """A separate SQLite reader can overlap charge creation and see committed data."""
    await create_payment_tables(sqlite_engine)

    reader_ready = asyncio.Event()
    write_flushed = asyncio.Event()
    read_finished = asyncio.Event()

    async def create_charge() -> int:
        await reader_ready.wait()
        async with sqlite_session_factory() as session:
            try:
                payment = await create_charge_payment(
                    session,
                    order_id=12,
                    person_id=7,
                    method="Credit Card",
                    installment_count=1,
                )
                assert payment is not None
                payment_id = payment.payment_id
            finally:
                write_flushed.set()
            await read_finished.wait()
            await session.commit()
            return payment_id

    async def read_during_uncommitted_create() -> int:
        async with sqlite_session_factory() as session:
            await session.connection()
            reader_ready.set()
            await write_flushed.wait()
            try:
                _, total = await list_payments(session, person_id=7)
                return total
            finally:
                read_finished.set()

    payment_id, count_during_write = await asyncio.gather(
        create_charge(), read_during_uncommitted_create()
    )

    # WAL permits an independent reader to see the last committed snapshot.
    assert count_during_write == 0
    async with sqlite_session_factory() as session:
        payments, total = await list_payments(session, person_id=7)
        payment_rows = [
            (payment.payment_id, payment.status, payment.amount) for payment in payments
        ]
    assert total == 1
    assert payment_rows == [(payment_id, "Pending", Decimal("45.50"))]


async def test_payment_repository_refund_overlaps_independent_read_and_rejects_duplicate(
    sqlite_engine: AsyncEngine,
    sqlite_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Refund state persists while another session reads; duplicate refund is rejected."""
    await create_payment_tables(sqlite_engine, seed_charge=True)

    reader_ready = asyncio.Event()
    write_flushed = asyncio.Event()
    read_finished = asyncio.Event()

    async def create_refund() -> int:
        await reader_ready.wait()
        async with sqlite_session_factory() as session:
            try:
                parent = await get_refundable_charge(
                    session, payment_id=41, amount=Decimal("45.50")
                )
                assert parent is not None
                refund = await create_refund_payment(
                    session,
                    payment_id=41,
                    amount=Decimal("45.50"),
                    provider_txn_id="refund-txn",
                )
                assert refund is not None
                refund_id = refund.payment_id
            finally:
                write_flushed.set()
            await read_finished.wait()
            await session.commit()
            return refund_id

    async def read_during_uncommitted_refund() -> int:
        async with sqlite_session_factory() as session:
            await session.connection()
            reader_ready.set()
            await write_flushed.wait()
            try:
                _, total = await list_payments(session, person_id=7)
                return total
            finally:
                read_finished.set()

    refund_id, count_during_write = await asyncio.gather(
        create_refund(), read_during_uncommitted_refund()
    )

    # The independent reader must not observe the uncommitted refund row.
    assert count_during_write == 1
    async with sqlite_session_factory() as session:
        payments, total = await list_payments(session, person_id=7)
        refundable = await get_refundable_charge(
            session, payment_id=41, amount=Decimal("45.50")
        )
        duplicate = await create_refund_payment(
            session,
            payment_id=41,
            amount=Decimal("45.50"),
            provider_txn_id="duplicate-refund-txn",
        )
        order_status = await session.scalar(
            text('SELECT status FROM "Order" WHERE order_id = 12')
        )
        payment_states = {
            payment.payment_id: (payment.status, payment.type) for payment in payments
        }

    assert total == 2
    assert set(payment_states) == {41, refund_id}
    assert payment_states[41][0] == "Refunded"
    assert payment_states[refund_id][1] == "Refund"
    assert refundable is None
    assert duplicate is None
    assert order_status == "Refunded"
