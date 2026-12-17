import logging
import threading

import pytest
from fastapi import HTTPException, Request

from src.main import (
    handle_app_exception,
    handle_http_exception,
    handle_unhandled_exception,
)
from src.utils.exceptions.exceptions import (
    InternalServerException,
    UnauthorizedException,
)
from src.utils.logger import AsyncDatabaseBatchHandler, ConsoleOnlyFilter


def _request(path: str = "/broken") -> Request:
    return Request(
        {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "root_path": "",
            "headers": [],
            "client": ("127.0.0.1", 1234),
            "server": ("testserver", 80),
        }
    )


def test_console_filter_does_not_hide_warning_or_error_records():
    console_filter = ConsoleOnlyFilter()

    for level in (logging.DEBUG, logging.INFO, logging.WARNING, logging.ERROR):
        record = logging.makeLogRecord(
            {"levelno": level, "levelname": logging.getLevelName(level)}
        )
        assert console_filter.filter(record)


def test_error_records_flush_without_waiting_for_the_batch_interval():
    class TestHandler(AsyncDatabaseBatchHandler):
        def __init__(self):
            self.flushed = threading.Event()
            super().__init__(batch_threshold=10, flush_interval_sec=30)

        async def _flush_to_db(self, buffer):
            self.flushed.set()

    handler = TestHandler()
    record = logging.LogRecord(
        "test.logger", logging.ERROR, __file__, 1, "urgent error", (), None
    )
    try:
        handler.emit(record)
        assert handler.flushed.wait(timeout=1)
    finally:
        handler.close()


@pytest.mark.asyncio
async def test_unhandled_exception_is_logged_and_returns_safe_internal_error(caplog):
    request = _request("/account")
    exception = RuntimeError("template rendering failed")

    with caplog.at_level(logging.ERROR, logger="src.main"):
        response = await handle_unhandled_exception(request, exception)

    assert response.status_code == 500
    assert response.body == b'{"detail":"Internal Server Error"}'
    record = next(record for record in caplog.records if record.name == "src.main")
    assert record.event == "http.unhandled_exception"
    assert record.context == {
        "method": "GET",
        "path": "/account",
        "status_code": 500,
    }
    assert record.exc_info is not None


@pytest.mark.asyncio
async def test_internal_app_exception_is_logged_but_client_errors_are_not(caplog):
    request = _request("/api/v1/failing")

    with caplog.at_level(logging.ERROR, logger="src.main"):
        server_response = await handle_app_exception(
            request, InternalServerException("database operation failed")
        )

    assert server_response.status_code == 500
    assert any(record.event == "http.app_exception" for record in caplog.records)

    caplog.clear()
    with caplog.at_level(logging.ERROR, logger="src.main"):
        client_response = await handle_app_exception(
            request, UnauthorizedException("invalid credentials")
        )

    assert client_response.status_code == 401
    assert caplog.records == []


@pytest.mark.asyncio
async def test_http_server_error_keeps_status_and_is_logged(caplog):
    request = _request("/provider")

    with caplog.at_level(logging.ERROR, logger="src.main"):
        response = await handle_http_exception(
            request, HTTPException(status_code=503, detail="provider unavailable")
        )

    assert response.status_code == 503
    assert b"provider unavailable" in response.body
    assert any(record.event == "http.http_exception" for record in caplog.records)
