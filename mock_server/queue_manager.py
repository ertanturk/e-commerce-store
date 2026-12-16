"""In-memory job queue and asynchronous worker processing."""

import asyncio
from collections import deque
from datetime import UTC, datetime
from typing import Literal, Self

from pydantic import BaseModel, model_validator

from .jobs.notification import process_notification
from .jobs.payment import process_payment
from .jobs.shipping import process_shipping
from .logger import get_logger
from .schemas import MockNotificationRequest, MockPaymentRequest, MockShipmentRequest

logger = get_logger(__name__)

QUEUE = asyncio.Queue(maxsize=100)
FAILED_JOBS: deque[dict[str, str]] = deque(maxlen=100)


class Job(BaseModel):
    """A validated job queued for asynchronous mock processing.

    Attributes:
        job_type: The operation represented by this job.
        data: The validated request payload for the operation.
    """

    job_type: Literal["Payment", "Shipping", "Notification"]
    data: MockPaymentRequest | MockShipmentRequest | MockNotificationRequest

    @model_validator(mode="after")
    def verify_job_type_matches_data(self) -> Self:
        """Ensure the job type corresponds to its request payload.

        Returns:
            The validated job instance.

        Raises:
            ValueError: If the payload model does not match the job type.
        """
        expected_map = {
            "Payment": MockPaymentRequest,
            "Shipping": MockShipmentRequest,
            "Notification": MockNotificationRequest,
        }
        expected_cls = expected_map[self.job_type]
        if not isinstance(self.data, expected_cls):
            raise ValueError(  # noqa: TRY004
                f"Expected {expected_cls.__name__}, got {type(self.data).__name__}"
            )
        return self


async def worker(worker_id: int) -> None:
    """Consume queued jobs until the worker task is cancelled.

    Args:
        worker_id: Identifier included in worker lifecycle and job logs.
    """
    logger.info(
        "Worker started",
        extra={"event": "worker.started", "context": {"worker_id": worker_id}},
    )
    while True:
        job = await QUEUE.get()

        try:
            logger.info(
                "Processing queued job",
                extra={
                    "event": "job.started",
                    "context": {"worker_id": worker_id, "job_type": job.job_type},
                },
            )
            if job.job_type == "Payment":
                await process_payment(job.data)
            elif job.job_type == "Shipping":
                await process_shipping(job.data)
            elif job.job_type == "Notification":
                await process_notification(job.data)
            logger.info(
                "Queued job completed",
                extra={
                    "event": "job.completed",
                    "context": {"worker_id": worker_id, "job_type": job.job_type},
                },
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception(
                "Queued job failed and was recorded in the in-memory failure history",
                extra={
                    "event": "job.failed",
                    "context": {"worker_id": worker_id, "job_type": job.job_type},
                },
            )
            FAILED_JOBS.append(
                {
                    "job_type": job.job_type,
                    "failed_at": datetime.now(UTC).isoformat(),
                    "error_type": type(exc).__name__,
                }
            )
        finally:
            QUEUE.task_done()
