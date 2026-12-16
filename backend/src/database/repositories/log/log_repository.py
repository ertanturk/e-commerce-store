"""Async persistence interface for application log records."""

from sqlalchemy.ext.asyncio import AsyncSession

from src.database.models.log.log_model import Log


async def flush_logs(
    session: AsyncSession,
    logs: list[Log],
) -> list[Log]:
    """Persist a list of structured application log records.

    Args:
        session: Database session used to store the log.
        logs: List of log message.

    Returns:
        The persisted log records.
    """
    session.add_all(logs)
    await session.flush()
    return logs
