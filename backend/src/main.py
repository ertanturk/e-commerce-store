"""FastAPI application entry point."""

import asyncio
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .api.router import router as api_router
from .config.settings import (
    get_otp_settings,
    get_settings,
    get_token_settings,
    get_website_settings,
)
from .database.repositories.connection import dispose_engines
from .utils.exceptions.exceptions import AppException
from .utils.logger import AsyncDatabaseBatchHandler, setup_logging
from .web.routes.accounts import router as web_accounts_router
from .web.routes.admin import router as web_admin_router
from .web.routes.authentication import router as web_auth_router
from .web.routes.checkout import router as web_checkout_router
from .web.routes.database import router as web_database_router
from .web.routes.pages import router as web_router
from .web.routes.shopping import router as web_shopping_router

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncGenerator[None]:
    """Validate configuration and manage logging/database resources."""
    database_handler: AsyncDatabaseBatchHandler = setup_logging()
    try:
        get_settings()
        get_token_settings()
        get_otp_settings()
        get_website_settings()
        yield
    finally:
        try:
            await asyncio.to_thread(database_handler.close)
        finally:
            await dispose_engines()


main_router = APIRouter()
main_router.include_router(api_router, prefix="/api/v1")
main_router.include_router(web_router)
main_router.include_router(web_auth_router)
main_router.include_router(web_accounts_router)
main_router.include_router(web_shopping_router)
main_router.include_router(web_checkout_router)
main_router.include_router(web_admin_router)
main_router.include_router(web_database_router)


@main_router.get("/health", tags=["Health"], summary="Check API liveness")
async def health() -> dict[str, str]:
    """Report that the API process is running."""
    return {"status": "ok"}


app = FastAPI(
    title="E-Commerce Store API",
    version="1.0.0",
    lifespan=lifespan,
)
app.include_router(main_router)
app.mount(
    "/static",
    StaticFiles(directory=Path(__file__).resolve().parent / "web" / "static"),
    name="static",
)


def _log_server_error(request: Request, exc: Exception, *, event: str) -> None:
    logger.error(
        "Request failed with a server error",
        exc_info=(type(exc), exc, exc.__traceback__),
        extra={
            "event": event,
            "context": {
                "method": request.method,
                "path": request.url.path,
                "status_code": getattr(exc, "status_code", 500),
            },
        },
    )


@app.exception_handler(AppException)
async def handle_app_exception(request: Request, exc: AppException) -> JSONResponse:
    """Serialize domain exceptions and log server-side failures."""
    if exc.status_code >= 500:
        _log_server_error(request, exc, event="http.app_exception")
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail},
    )


@app.exception_handler(HTTPException)
async def handle_http_exception(request: Request, exc: HTTPException) -> JSONResponse:
    """Preserve HTTP error responses and record 5xx failures."""
    if exc.status_code >= 500:
        _log_server_error(request, exc, event="http.http_exception")
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail},
        headers=exc.headers,
    )


@app.exception_handler(Exception)
async def handle_unhandled_exception(request: Request, exc: Exception) -> JSONResponse:
    """Log unexpected request failures before returning a safe 500 response."""
    _log_server_error(request, exc, event="http.unhandled_exception")
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal Server Error"},
    )
