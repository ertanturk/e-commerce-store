"""FastAPI application entry point."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .api.router import router as api_router
from .config.settings import get_otp_settings, get_settings, get_token_settings
from .database.repositories.connection import dispose_engines
from .utils.exceptions.exceptions import AppException
from .utils.logger import AsyncDatabaseBatchHandler, setup_logging
from .web.routes.pages import router as web_router


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncGenerator[None]:
    """Validate configuration and manage logging/database resources."""
    database_handler: AsyncDatabaseBatchHandler = setup_logging()
    try:
        get_settings()
        get_token_settings()
        get_otp_settings()
        yield
    finally:
        try:
            await asyncio.to_thread(database_handler.close)
        finally:
            await dispose_engines()


main_router = APIRouter()
main_router.include_router(api_router, prefix="/api/v1")
main_router.include_router(web_router)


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


@app.exception_handler(AppException)
async def handle_app_exception(_: Request, exc: AppException) -> JSONResponse:
    """Serialize domain exceptions using the shared API error shape."""
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail},
    )
