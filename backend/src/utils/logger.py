import asyncio
import atexit
import json
import logging
import sys
import threading
import traceback
from datetime import UTC, datetime
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, Field, field_validator

from ..database.models.log.log_model import Log
from ..database.repositories.connection import LogSessionLocal, log_engine
from ..database.repositories.log.log_repository import flush_logs

type LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


_STANDARD_LOG_RECORD_FIELDS = frozenset(logging.makeLogRecord({}).__dict__) | {
    "asctime",
    "message",
    "extra_context",
}
_SENSITIVE_CONTEXT_KEY_PARTS = (
    "password",
    "secret",
    "token",
    "otp",
    "credential",
    "authorization",
    "signature",
)


def _record_context(record: logging.LogRecord) -> dict[str, Any] | None:
    """Collect custom ``extra`` fields while redacting secret-like keys."""
    context: dict[str, Any] = {}
    supplied_context = getattr(record, "extra_context", None)
    if supplied_context is not None:
        context["extra_context"] = supplied_context

    for key, value in record.__dict__.items():
        if key in _STANDARD_LOG_RECORD_FIELDS:
            continue
        if any(part in key.casefold() for part in _SENSITIVE_CONTEXT_KEY_PARTS):
            context[key] = "[REDACTED]"
        else:
            context[key] = value
    return context or None


def _normalize_level(levelno: int) -> LogLevel:
    """Map a numeric logging level to the closest supported database level.

    Args:
        levelno: Numeric severity from a ``LogRecord``.

    Returns:
        A level accepted by the log table constraint.
    """
    if levelno >= logging.CRITICAL:
        return "CRITICAL"
    if levelno >= logging.ERROR:
        return "ERROR"
    if levelno >= logging.WARNING:
        return "WARNING"
    if levelno >= logging.INFO:
        return "INFO"
    return "DEBUG"


class LogCreate(BaseModel):
    """Validated structured log record ready for database persistence.

    Attributes:
        timestamp: UTC time when the original log record was created.
        level: Normalized severity used by the log table constraint.
        module: Logger name, limited to the database column length.
        message: Rendered log message, including exception details when present.
        extra_context: Optional JSON-encoded structured context.
    """

    timestamp: datetime
    level: LogLevel
    module: str = Field(max_length=150)
    message: str
    extra_context: str | None = None

    @field_validator("extra_context", mode="before")
    @classmethod
    def serialize_extra_context(cls, value: Any) -> str | None:
        """Serialize context to valid JSON for the database constraint.

        Args:
            value: Context value supplied by the logging call.

        Returns:
            A JSON string, or ``None`` when no context was provided.
        """
        if value is None:
            return None
        if isinstance(value, str):
            try:
                json.loads(value)
            except json.JSONDecodeError:
                return json.dumps(value, ensure_ascii=False)
            return value
        return json.dumps(value, default=str, ensure_ascii=False, allow_nan=False)

    def to_orm(self) -> Log:
        """Create the SQLAlchemy log row represented by this record.

        Returns:
            A new, unpersisted ``Log`` ORM instance.
        """
        return Log(
            timestamp=self.timestamp,
            level=self.level,
            module=self.module,
            message=self.message,
            extra_context=self.extra_context,
        )


class ConsoleOnlyFilter(logging.Filter):
    """Allow standard application log levels through the console handler."""

    def filter(self, record: logging.LogRecord) -> bool:
        """Return whether the console handler should emit ``record``.

        Args:
            record: Logging record being filtered.

        Returns:
            ``True`` for records at DEBUG or above.
        """
        return record.levelno >= logging.DEBUG


class ColoredConsoleFormatter(logging.Formatter):
    """Format console records with severity-specific ANSI colors."""

    COLORS: ClassVar[dict[int, str]] = {
        logging.DEBUG: "\033[36m",
        logging.INFO: "\033[32m",
    }
    RESET: ClassVar[str] = "\033[0m"

    def format(self, record: logging.LogRecord) -> str:
        """Format one record and colorize it when a color is configured.

        Args:
            record: Logging record to format.

        Returns:
            The formatted record, optionally wrapped in ANSI color codes.
        """
        color = self.COLORS.get(record.levelno, "")
        formatted = super().format(record)
        return f"{color}{formatted}{self.RESET}" if color else formatted


class AsyncDatabaseBatchHandler(logging.Handler):
    """Persist WARNING+ records in batches on a dedicated worker thread.

    The worker owns the asyncio event loop used by the log database engine. It
    flushes immediately for ERROR/CRITICAL records, when the batch threshold is
    reached, when the interval expires, or when the handler is closed.
    """

    def __init__(
        self,
        batch_threshold: int = 500,
        flush_interval_sec: float = 5.0,
        max_buffer_cap: int = 5_000,
    ) -> None:
        """Create the handler and start its database worker.

        Args:
            batch_threshold: Number of queued records that triggers a flush.
            flush_interval_sec: Maximum delay before a partial batch is flushed.
            max_buffer_cap: Maximum number of records waiting in memory.

        Raises:
            ValueError: If a limit is invalid or the cap is below the threshold.
        """
        if batch_threshold < 1:
            raise ValueError("batch_threshold must be at least 1")
        if flush_interval_sec <= 0:
            raise ValueError("flush_interval_sec must be greater than 0")
        if max_buffer_cap < batch_threshold:
            raise ValueError("max_buffer_cap must be at least batch_threshold")

        super().__init__(level=logging.WARNING)
        self._batch_threshold = batch_threshold
        self._flush_interval_sec = flush_interval_sec
        self._max_buffer_cap = max_buffer_cap

        self._queue: list[LogCreate] = []
        self._condition = threading.Condition(threading.Lock())
        self._closed = False

        self._worker = threading.Thread(
            target=self._worker_loop,
            name="shared-log-db-worker",
            daemon=True,
        )
        self._worker.start()

    def emit(self, record: logging.LogRecord) -> None:
        """Queue a warning-or-higher record for asynchronous persistence.

        Args:
            record: Logging record emitted by the application.
        """
        if self._closed or record.levelno < logging.WARNING:
            return

        try:
            message = record.getMessage()
            if record.exc_info:
                exc_str = "".join(traceback.format_exception(*record.exc_info))
                message = f"{message}\n{exc_str}"

            log_item = LogCreate(
                timestamp=datetime.fromtimestamp(record.created, tz=UTC),
                level=_normalize_level(record.levelno),
                module=record.name[:150],
                message=message,
                extra_context=_record_context(record),
            )

            overflow = False
            with self._condition:
                if self._closed:
                    return

                if len(self._queue) >= self._max_buffer_cap:
                    overflow = True
                else:
                    self._queue.append(log_item)
                    if len(self._queue) >= self._batch_threshold or log_item.level in {
                        "ERROR",
                        "CRITICAL",
                    }:
                        self._condition.notify_all()

            if overflow:
                self._fallback_to_terminal(
                    [log_item], reason="Queue buffer cap reached"
                )

        except Exception as exc:  # noqa: BLE001
            print(f"[LOGGER-ENQUEUE-ERROR] {exc}", file=sys.stderr)

    def _worker_loop(self) -> None:
        """Drain batches until closed, then dispose the engine's loop resources."""
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

        try:
            while True:
                with self._condition:
                    self._condition.wait_for(
                        lambda: (
                            len(self._queue) >= self._batch_threshold
                            or any(
                                item.level in {"ERROR", "CRITICAL"}
                                for item in self._queue
                            )
                            or self._closed
                        ),
                        timeout=self._flush_interval_sec,
                    )

                    if not self._queue and self._closed:
                        break

                    if not self._queue:
                        continue

                    # Lock is held: swap queue into local buffer and unlock immediately
                    buffer = self._queue
                    self._queue = []

                try:
                    loop.run_until_complete(self._flush_to_db(buffer))
                except Exception as exc:  # noqa: BLE001
                    self._fallback_to_terminal(buffer, reason=str(exc))

                with self._condition:
                    if self._closed and not self._queue:
                        break
        finally:
            try:
                loop.run_until_complete(log_engine.dispose())
                loop.run_until_complete(loop.shutdown_asyncgens())
            except Exception as exc:  # noqa: BLE001
                print(f"[LOGGER-SHUTDOWN-ERROR] {exc}", file=sys.stderr)
            finally:
                asyncio.set_event_loop(None)
                loop.close()

    async def _flush_to_db(self, buffer: list[LogCreate]) -> None:
        """Persist a batch and send it to stderr if persistence fails.

        Args:
            buffer: Validated log records removed from the in-memory queue.
        """
        try:
            orm_logs = [item.to_orm() for item in buffer]
            async with LogSessionLocal() as session:
                await flush_logs(session, orm_logs)
                await session.commit()
        except Exception as exc:  # noqa: BLE001
            self._fallback_to_terminal(buffer, reason=str(exc))

    @staticmethod
    def _fallback_to_terminal(buffer: list[LogCreate], reason: str) -> None:
        """Write a failed database batch to stderr as a last-resort fallback.

        Args:
            buffer: Log records that could not be persisted.
            reason: Error or capacity condition that triggered the fallback.
        """
        print(
            f"[DB-LOG-FALLBACK] Failed to persist {len(buffer)} log(s) ({reason}):",
            file=sys.stderr,
        )
        for item in buffer:
            print(
                f"  {item.timestamp.isoformat()} | {item.level} | {item.module} | {item.message}"
                + (f" | context={item.extra_context}" if item.extra_context else ""),
                file=sys.stderr,
            )

    def close(self) -> None:
        """Stop accepting records and wait for queued batches to flush.

        The wait is bounded so application shutdown cannot hang indefinitely.
        If the worker is still blocked after the timeout, queued records are
        written to stderr rather than being silently discarded.
        """
        with self._condition:
            if self._closed:
                super().close()
                return
            self._closed = True
            self._condition.notify_all()

        if threading.current_thread() is not self._worker:
            self._worker.join(timeout=10.0)

        worker_still_active = self._worker.is_alive()
        with self._condition:
            pending, self._queue = self._queue, []
        if pending:
            reason = (
                "Worker did not finish before shutdown timeout"
                if worker_still_active
                else "Worker stopped before flushing queued records"
            )
            self._fallback_to_terminal(pending, reason=reason)
        if worker_still_active:
            print(
                "[LOGGER-SHUTDOWN-WARNING] Database logging worker is still active; "
                "its current batch may not finish before process exit.",
                file=sys.stderr,
            )

        super().close()


_shared_db_handler: AsyncDatabaseBatchHandler | None = None
_shared_console_handler: logging.StreamHandler | None = None
_setup_lock = threading.Lock()


def setup_logging(
    batch_threshold: int = 500,
    flush_interval_sec: float = 5.0,
) -> AsyncDatabaseBatchHandler:
    """Configure console and database logging without replacing app handlers.

    All standard records are sent to the colored console handler. WARNING and
    higher records are also queued for asynchronous database persistence.

    Args:
        batch_threshold: Number of records that triggers a database flush.
        flush_interval_sec: Maximum delay before flushing a partial batch.

    Returns:
        The shared asynchronous database handler.
    """
    global _shared_db_handler, _shared_console_handler

    with _setup_lock:
        root_logger = logging.getLogger()
        if _shared_db_handler is not None and not _shared_db_handler._closed:
            if (
                _shared_console_handler is not None
                and _shared_console_handler not in root_logger.handlers
            ):
                root_logger.addHandler(_shared_console_handler)
            if _shared_db_handler not in root_logger.handlers:
                root_logger.addHandler(_shared_db_handler)
            return _shared_db_handler

        if _shared_db_handler is not None:
            root_logger.removeHandler(_shared_db_handler)
        if _shared_console_handler is not None:
            root_logger.removeHandler(_shared_console_handler)

        root_logger.setLevel(logging.DEBUG)

        _shared_console_handler = logging.StreamHandler(sys.stdout)
        _shared_console_handler.setLevel(logging.DEBUG)
        _shared_console_handler.addFilter(ConsoleOnlyFilter())
        _shared_console_handler.setFormatter(
            ColoredConsoleFormatter(
                "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
            )
        )

        _shared_db_handler = AsyncDatabaseBatchHandler(
            batch_threshold=batch_threshold,
            flush_interval_sec=flush_interval_sec,
        )

        root_logger.addHandler(_shared_console_handler)
        root_logger.addHandler(_shared_db_handler)

        logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)

        atexit.register(_shared_db_handler.close)
        return _shared_db_handler
