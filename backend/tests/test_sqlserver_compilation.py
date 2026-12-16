"""SQL Server SQL-shape checks for SQL Server-specific repository queries."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.dialects import mssql

from src.database.repositories.main.product_repository import list_products


@pytest.mark.asyncio
async def test_product_list_uses_sql_server_bit_comparisons() -> None:
    """SQL Server BIT filters must compile as equality, not ``IS 1``."""
    session = AsyncMock()
    session.scalar.return_value = 0
    session.execute.return_value = SimpleNamespace(all=list)

    items, total = await list_products(session)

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
