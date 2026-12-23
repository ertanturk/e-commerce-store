"""SQL Server SQL-shape checks for SQL Server-specific repository queries."""

from __future__ import annotations

from contextlib import asynccontextmanager
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy.dialects import mssql
from sqlalchemy.schema import CreateTable

from src.config.settings import get_db_settings
from src.database.models.main.main_model import (
    Comment,
    Coupon,
    EArchive,
    Order,
    Payment,
    ShipmentItem,
)
from src.database.repositories.main.comment_repository import (
    list_comments,
    update_comment,
)
from src.database.repositories.main.coupon_repository import update_coupon
from src.database.repositories.main.order_repository import (
    account_has_in_flight_orders,
    update_order_status,
)
from src.database.repositories.main.payment_repository import (
    create_charge_payment,
    get_refundable_charge,
)
from src.database.repositories.main.product_repository import (
    delete_product,
    delete_product_variant,
    list_products,
)


@pytest.mark.asyncio
async def test_product_list_uses_sql_server_bit_comparisons() -> None:
    """SQL Server BIT filters must compile as equality, not ``IS 1``."""
    session = AsyncMock()
    session.scalar.return_value = 0
    session.execute.return_value = SimpleNamespace(all=list)

    items, total = await list_products(session, category_id=8)

    assert items == []
    assert total == 0
    statements = (
        session.scalar.await_args.args[0],
        session.execute.await_args.args[0],
    )
    compiled = [
        str(statement.compile(dialect=mssql.dialect())).upper()
        for statement in statements
    ]
    assert all(" IS 1" not in sql for sql in compiled)
    assert all(" = 1" in sql for sql in compiled)
    assert all("WITH CATEGORY_TREE" in sql for sql in compiled)
    assert all("UNION ALL" in sql for sql in compiled)


def test_tables_with_triggers_disable_implicit_returning() -> None:
    """SQL Server rejects OUTPUT without INTO on trigger-enabled tables."""
    assert Payment.__table__.implicit_returning is False
    assert ShipmentItem.__table__.implicit_returning is False
    assert Comment.__table__.implicit_returning is False
    assert Coupon.__table__.implicit_returning is False
    assert Order.__table__.implicit_returning is False


@pytest.mark.asyncio
async def test_comment_list_verified_purchase_projection_compiles_for_sql_server() -> (
    None
):
    """SQL Server needs CASE around EXISTS when it appears in a SELECT list."""
    session = AsyncMock()
    session.scalar.return_value = 1
    session.execute.return_value = SimpleNamespace(all=list)

    await list_comments(session, status="Pending")

    statement = session.execute.await_args.args[0]
    sql = str(statement.compile(dialect=mssql.dialect())).upper()
    assert "CASE WHEN" in sql
    assert "EXISTS (" in sql
    assert "SELECT EXISTS" not in sql


@pytest.mark.asyncio
async def test_comment_update_avoids_sql_server_output_for_triggered_table() -> None:
    """Review updates must not emit OUTPUT against trigger-enabled Comment."""
    session = AsyncMock()
    updated = SimpleNamespace(comment_id=7, status="Approved")
    session.scalar.return_value = updated

    @asynccontextmanager
    async def nested_transaction():
        yield

    session.begin_nested = Mock(return_value=nested_transaction())
    result = await update_comment(session, 7, 12, True, {"status": "Approved"})

    assert result is updated
    statement = session.execute.await_args.args[0]
    sql = str(statement.compile(dialect=mssql.dialect())).upper()
    assert sql.startswith("UPDATE [CATALOG].[COMMENT]")
    assert "OUTPUT" not in sql


@pytest.mark.asyncio
async def test_coupon_update_uses_orm_flush_without_sql_server_output() -> None:
    """Coupon updates must avoid explicit OUTPUT on trigger-enabled SQL Server tables."""
    coupon = SimpleNamespace(coupon_id=7, name="Before")
    session = AsyncMock()
    session.scalar.return_value = coupon

    updated = await update_coupon(session, 7, {"name": "After"})

    assert updated is coupon
    assert coupon.name == "After"
    statement = session.scalar.await_args.args[0]
    sql = str(statement.compile(dialect=mssql.dialect())).upper()
    assert sql.startswith("SELECT ")
    assert "OUTPUT" not in sql
    session.flush.assert_awaited_once()
    session.execute.assert_not_awaited()


def test_tax_identifier_columns_are_plaintext_and_driver_does_not_enable_ae() -> None:
    database_settings = get_db_settings()
    url = database_settings.build_url("test_main")

    assert "ColumnEncryption" not in url.query
    assert EArchive.__table__.c.tc_no.type.length == 11
    assert Order.__table__.c.billing_tc_no.type.length == 11
    assert (
        "ENCRYPTED WITH"
        not in str(
            CreateTable(EArchive.__table__).compile(dialect=mssql.dialect())
        ).upper()
    )


@pytest.mark.asyncio
async def test_repository_exists_probes_compile_as_sql_server_predicates() -> None:
    """SQL Server supports EXISTS in WHERE, not as a selected scalar."""
    session = AsyncMock()
    session.add = Mock()
    session.scalar.side_effect = [
        SimpleNamespace(total_price=Decimal("10.00")),
        None,
    ]
    await create_charge_payment(session, 12, 7, "Credit Card", 1)
    payment_probe = session.scalar.await_args_list[1].args[0]

    session.reset_mock()
    session.scalar.side_effect = [SimpleNamespace(amount=Decimal("10.00")), None]
    await get_refundable_charge(session, 41, Decimal("10.00"))
    refund_probe = session.scalar.await_args_list[1].args[0]

    person_order = SimpleNamespace(status="Pending", order_id=12)
    session.reset_mock()
    session.scalar.side_effect = [7, True]
    await account_has_in_flight_orders(session, 7)
    in_flight_probe = session.scalar.await_args_list[1].args[0]

    session.reset_mock()
    session.scalar.side_effect = [person_order, True]
    await update_order_status(session, 12, "Paid")
    status_probe = session.scalar.await_args_list[1].args[0]

    session.reset_mock()
    session.scalar.side_effect = [SimpleNamespace(), 2, None]
    await delete_product_variant(session, 3, 4)
    order_history_probe = session.scalar.await_args_list[2].args[0]

    session.reset_mock()
    session.get.return_value = SimpleNamespace(product_id=3)
    session.scalar.side_effect = None
    session.scalar.return_value = True
    assert await delete_product(session, 3) is False
    product_order_history_probe = session.scalar.await_args.args[0]

    for statement in (
        payment_probe,
        refund_probe,
        in_flight_probe,
        status_probe,
        order_history_probe,
        product_order_history_probe,
    ):
        sql = str(statement.compile(dialect=mssql.dialect())).upper()
        assert "SELECT EXISTS" not in sql
        assert "WHERE EXISTS (" in sql
