"""HTTP endpoints for sending and inspecting mock notifications."""

import asyncio
import hmac
from typing import Annotated

from fastapi import APIRouter, Body, Header, HTTPException, status

from ..config import get_settings
from ..jobs.notification import INBOX
from ..logger import get_logger
from ..queue_manager import QUEUE, Job
from ..schemas import MockNotificationRequest, MockNotificationResponse

logger = get_logger(__name__)

router = APIRouter(
    prefix="/notifications",
    tags=["Notifications"],
    responses={404: {"description": "Not found"}},
)


@router.post(
    "/send",
    status_code=status.HTTP_202_ACCEPTED,
    responses={429: {"description": "Worker queue is full"}},
    response_model=MockNotificationResponse,
    description="Queue a notification for asynchronous mock delivery.",
)
async def send_notification(
    data: Annotated[
        MockNotificationRequest,
        Body(description="The notification request to process."),
    ],
) -> MockNotificationResponse:
    """Queue a notification for asynchronous mock delivery.

    Args:
        data: The requested notification details.

    Returns:
        A response indicating that the notification was accepted.

    Raises:
        HTTPException: If the worker queue has reached capacity.
    """
    job = Job(job_type="Notification", data=data)
    try:
        QUEUE.put_nowait(job)
    except asyncio.QueueFull:
        logger.warning(
            "Notification rejected because the worker queue is full",
            extra={"event": "notification.queue_full"},
        )
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Worker queue is full"
        )
    logger.info(
        "Notification accepted",
        extra={"event": "notification.accepted", "context": {"channel": data.channel}},
    )
    return MockNotificationResponse(status="accepted")


@router.get(
    "/inbox",
    status_code=status.HTTP_200_OK,
    response_model=Annotated[
        dict[str, list[dict[str, str]]],
        Body(description="The most recently processed mock notifications."),
    ],
    description="Return the most recently processed mock notifications.",
)
async def get_inbox(
    x_mock_inbox_token: Annotated[str | None, Header()] = None,
) -> dict[str, list[dict[str, str]]]:
    """Return the mock inbox only to callers with its configured token.

    Args:
        x_mock_inbox_token: Secret provided in the ``X-Mock-Inbox-Token`` header.

    Returns:
        The in-memory notification inbox.

    Raises:
        HTTPException: If the inbox token is missing, unconfigured, or invalid.
    """
    configured_token = get_settings().MOCK_INBOX_TOKEN
    if configured_token is None or not hmac.compare_digest(
        configured_token.get_secret_value(), x_mock_inbox_token or ""
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    return {"messages": list(INBOX)}
