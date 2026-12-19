# This file is only for presentation purposes

import asyncio
import random
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.database.repositories.connection import MainSessionLocal, main_engine

ITERATION_TIME = 3


async def get_orders_by_status_sp(
    session: AsyncSession, status: str, from_date: datetime | None = None
) -> list[dict[str, Any]] | str:
    result = await session.execute(
        text("EXEC Sales.usp_GetOrdersByStatus @status = :status, @from = :from_date"),
        {"status": status, "from_date": from_date or datetime(1900, 1, 1)},
    )
    return [dict(row._mapping) for row in result] or "There is no matching data"


async def main(status: str) -> None:
    async with MainSessionLocal() as session:
        result = await get_orders_by_status_sp(session, status)
        if isinstance(result, str):
            print(result)
        else:
            for index, row in enumerate(result):
                print(f"Entry {index}: {row}")

    await main_engine.dispose()


status = [
    "Pending",
    "Paid",
    "Preparing",
    "Shipped",
    "Delivered",
    "Cancelled",
    "Returned",
    "Refunded",
]

for _ in range(ITERATION_TIME):
    rand_status = random.choice(status)
    print("---------------------")
    print(f"Calling procedure with status: {rand_status}\n")
    asyncio.run(main(rand_status))
    print("---------------------\n")
