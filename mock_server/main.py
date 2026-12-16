"""FastAPI application entry point for the mock server."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI, status

from .logger import get_logger
from .queue_manager import FAILED_JOBS, QUEUE, worker
from .routers import notification, pages, payment, shipping

logger = get_logger(__name__)

MAX_WORKERS = 5


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    """Start background workers and stop them during application shutdown.

    Args:
        app: The FastAPI application using this lifespan context.

    Yields:
        Control to the running application between startup and shutdown.
    """
    logger.info(
        "Starting mock server workers",
        extra={"event": "workers.starting", "context": {"worker_count": MAX_WORKERS}},
    )
    tasks = [asyncio.create_task(worker(i)) for i in range(MAX_WORKERS)]

    yield

    for task in tasks:
        task.cancel()

    await asyncio.gather(*tasks, return_exceptions=True)
    logger.info("Mock server workers stopped", extra={"event": "workers.stopped"})


app = FastAPI(title="Mock Server", lifespan=lifespan)
app.include_router(notification.router)
app.include_router(pages.router)
app.include_router(payment.router)
app.include_router(shipping.router)


@app.get("/health", status_code=status.HTTP_200_OK)
async def health() -> dict[str, str | int]:
    """Report liveness and bounded-queue processing health.

    Returns:
        Liveness status, current queue depth, and retained failure count.
    """
    failed_job_count = len(FAILED_JOBS)
    queue_depth = QUEUE.qsize()
    health_status = "degraded" if failed_job_count else "ok"
    logger.info(
        "Health check completed",
        extra={
            "event": "health.check",
            "context": {
                "status": health_status,
                "queue_depth": queue_depth,
                "failed_job_count": failed_job_count,
            },
        },
    )
    return {
        "status": health_status,
        "queue_depth": queue_depth,
        "failed_job_count": failed_job_count,
    }
