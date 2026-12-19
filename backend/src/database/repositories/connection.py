from collections.abc import AsyncGenerator

import pyodbc
from sqlalchemy import event, text
from sqlalchemy.dialects.mssql import CHAR
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from ...config.settings import get_db_settings

db_settings = get_db_settings()


def _create_engine(
    database_name: str, pool_size: int, max_overflow: int
) -> AsyncEngine:
    return create_async_engine(
        db_settings.build_url(database_name),
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_timeout=30,
        pool_recycle=1800,
        pool_pre_ping=True,
    )


main_engine = _create_engine(
    db_settings.MAIN_DB_NAME,
    db_settings.MAIN_DB_POOL_SIZE,
    db_settings.MAIN_DB_MAX_OVERFLOW,
)


def _set_fixed_char_input_sizes(
    inputsizes: dict[object, object],
    _cursor: object,
    _statement: str,
    _parameters: object,
    _context: object,
) -> None:
    """Bind SQL Server CHAR values as fixed-width ODBC CHAR parameters.

    Python strings otherwise get inferred as variable-length VARCHAR values,
    which Always Encrypted rejects for the CHAR(11) tax-ID columns.
    """
    for bind_parameter in inputsizes:
        column_type = getattr(bind_parameter, "type", None)
        if isinstance(column_type, CHAR) and column_type.length is not None:
            inputsizes[bind_parameter] = (
                pyodbc.SQL_CHAR,
                column_type.length,
                0,
            )


event.listen(main_engine.sync_engine, "do_setinputsizes", _set_fixed_char_input_sizes)
telemetry_engine = _create_engine(
    db_settings.TELEMETRY_DB_NAME,
    db_settings.TELEMETRY_DB_POOL_SIZE,
    db_settings.TELEMETRY_DB_MAX_OVERFLOW,
)
log_engine = _create_engine(
    db_settings.LOG_DB_NAME,
    db_settings.LOG_DB_POOL_SIZE,
    db_settings.LOG_DB_MAX_OVERFLOW,
)

MainSessionLocal = async_sessionmaker(main_engine, expire_on_commit=False)
TelemetrySessionLocal = async_sessionmaker(telemetry_engine, expire_on_commit=False)
LogSessionLocal = async_sessionmaker(log_engine, expire_on_commit=False)


async def get_main_session() -> AsyncGenerator[AsyncSession]:
    async with MainSessionLocal() as session:
        try:
            await session.execute(
                text("EXEC sp_set_session_context N'person_id', NULL")
            )
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def get_telemetry_session() -> AsyncGenerator[AsyncSession]:
    async with TelemetrySessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def dispose_engines() -> None:
    """Close request-scoped database pools on application shutdown.

    The log engine is disposed by the logging handler on its owning worker loop.
    """
    await main_engine.dispose()
    await telemetry_engine.dispose()
