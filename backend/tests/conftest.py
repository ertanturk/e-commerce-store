"""Shared test fixtures for the async FastAPI backend.

SQLite is a lightweight test backend, not an emulation of SQL Server. The ORM
metadata is intentionally not passed to ``create_all`` here: SQL Server
server-defaults, checks, filtered indexes, and locking behavior are not
portable to SQLite without changing their semantics.
"""

from __future__ import annotations

import json
import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# Set development-only defaults before importing any app modules. setdefault
# preserves explicit test-runner configuration while supplying safe local values.
_TEST_ENV = {
    "MAIN_DB_NAME": "test_main",
    "TELEMETRY_DB_NAME": "test_telemetry",
    "LOG_DB_NAME": "test_log",
    "MOCK_SERVER_URL": "http://localhost:8001",
    "APP_BASE_URL": "http://localhost:8000/api/v1",
    "PAYMENT_WEBHOOK_SECRET": "test-payment-webhook-secret-32-bytes",
    "SHIPMENT_WEBHOOK_SECRET": "test-shipment-webhook-secret-32b",
    "JWT_SECRET_KEY": "test-jwt-signing-secret-at-least-32-bytes",
    "OTP_SECRET_KEY": "test-otp-secret-at-least-32-bytes-long",
}
for _name, _value in _TEST_ENV.items():
    os.environ.setdefault(_name, _value)

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import URL, event
from sqlalchemy.dialects.mssql import BIT, CHAR, DATETIME2
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.ext.compiler import compiles

from src.database.repositories.connection import (
    get_main_session,
    get_telemetry_session,
)
from src.main import app

SQLITE_SCHEMA_TRANSLATE_MAP = {
    "Account": None,
    "Catalog": None,
    "Sales": None,
    "Shipping": None,
    "Shopping": None,
    "Telemetry": None,
}


@compiles(DATETIME2, "sqlite")
def _compile_datetime2_for_sqlite(_: Any, __: Any, **___: Any) -> str:
    """Compile SQL Server datetime columns to SQLite's compatible storage type."""
    return "DATETIME"


@compiles(BIT, "sqlite")
def _compile_bit_for_sqlite(_: Any, __: Any, **___: Any) -> str:
    """Compile SQL Server bit columns to SQLite integers for test-only schemas."""
    return "INTEGER"


@compiles(CHAR, "sqlite")
def _compile_char_for_sqlite(type_: CHAR, _: Any, **__: Any) -> str:
    """Ignore SQL Server-only collation metadata in lightweight SQLite schemas."""
    return f"CHAR({type_.length})" if type_.length is not None else "CHAR"


def _sqlite_sysutcdatetime() -> str:
    return (
        datetime.now(UTC)
        .replace(tzinfo=None)
        .isoformat(sep=" ", timespec="microseconds")
    )


def _sqlite_isjson(value: str | None) -> int | None:
    if value is None:
        return None
    try:
        parsed: Any = json.loads(value)
    except TypeError, ValueError:
        return 0
    # SQL Server's default ISJSON form accepts objects and arrays, not scalars.
    return int(isinstance(parsed, (dict, list)))


@pytest_asyncio.fixture
async def sqlite_engine(tmp_path: Path) -> AsyncIterator[AsyncEngine]:
    """Yield a temporary file-backed aiosqlite engine with schema flattening and UDFs.

    No ORM tables are created automatically. Tests can create targeted tables
    or override service dependencies when SQL Server-specific behavior matters.
    """
    database_url = URL.create(
        "sqlite+aiosqlite", database=str(tmp_path / "backend-tests.sqlite3")
    )
    engine = create_async_engine(
        database_url,
        connect_args={"timeout": 5},
        execution_options={"schema_translate_map": SQLITE_SCHEMA_TRANSLATE_MAP},
    )

    @event.listens_for(engine.sync_engine, "connect")
    def _register_sqlite_functions(dbapi_connection: Any, _: Any) -> None:
        dbapi_connection.execute("PRAGMA journal_mode=WAL")
        dbapi_connection.execute("PRAGMA busy_timeout=5000")
        dbapi_connection.create_function("SYSUTCDATETIME", 0, _sqlite_sysutcdatetime)
        dbapi_connection.create_function("ISJSON", 1, _sqlite_isjson)
        dbapi_connection.create_function(
            "LEN",
            1,
            lambda value: None if value is None else len(str(value).rstrip()),
        )

    try:
        yield engine
    finally:
        await engine.dispose()


@pytest_asyncio.fixture
async def sqlite_session_factory(
    sqlite_engine: AsyncEngine,
) -> async_sessionmaker[AsyncSession]:
    """Return an ``AsyncSession`` factory bound to the test SQLite engine."""
    return async_sessionmaker(sqlite_engine, expire_on_commit=False)


@pytest_asyncio.fixture
async def db_session(
    sqlite_session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    """Yield a reusable SQLite-backed async session for a test."""
    async with sqlite_session_factory() as session:
        yield session


@pytest_asyncio.fixture
async def client(
    sqlite_session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncClient]:
    """Yield an async HTTP client with app DB dependencies overridden.

    Only the two database-session providers are replaced. Tests that exercise
    business services should create compatible tables or override the relevant
    service dependency; SQLite does not reproduce SQL Server locking semantics.
    """
    session_dependencies = (get_main_session, get_telemetry_session)
    missing = object()
    previous = {
        dependency: app.dependency_overrides.get(dependency, missing)
        for dependency in session_dependencies
    }

    async def override_main_session() -> AsyncIterator[AsyncSession]:
        async with sqlite_session_factory() as session:
            yield session

    async def override_telemetry_session() -> AsyncIterator[AsyncSession]:
        async with sqlite_session_factory() as session:
            yield session

    app.dependency_overrides[get_main_session] = override_main_session
    app.dependency_overrides[get_telemetry_session] = override_telemetry_session

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://testserver",
        ) as async_client:
            yield async_client
    finally:
        for dependency, original in previous.items():
            if original is missing:
                app.dependency_overrides.pop(dependency, None)
            else:
                app.dependency_overrides[dependency] = original
