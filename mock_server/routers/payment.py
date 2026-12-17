"""HTTP endpoints for mock payment and refund operations."""

import asyncio
import uuid
from typing import Annotated

from fastapi import APIRouter, Body, status
from fastapi.exceptions import HTTPException

from ..config import get_settings
from ..logger import get_logger
from ..payment_state import forget_payment, start_payment
from ..queue_manager import QUEUE, Job
from ..schemas import (
    MockPaymentRequest,
    MockPaymentResponse,
    MockRefundRequest,
    MockRefundResponse,
)

logger = get_logger(__name__)
settings = get_settings()
router = APIRouter(
    prefix="/payments",
    tags=["Payments"],
)


@router.post(
    "/init",
    response_model=MockPaymentResponse,
    responses={
        403: {"description": "Callback or return origin is not allowed"},
        429: {"description": "Worker queue is full"},
    },
    status_code=status.HTTP_202_ACCEPTED,
    description="Queue a payment for asynchronous mock processing.",
)
async def init_payment(
    data: Annotated[
        MockPaymentRequest, Body(description="The payment request to process.")
    ],
) -> MockPaymentResponse:
    """Queue a payment for asynchronous mock processing.

    Args:
        data: The payment request to process.

    Returns:
        A response containing the simulated checkout URL.

    Raises:
        HTTPException: If the callback origin is not allowed or the worker queue
            has reached capacity.
    """
    if not settings.allows_callback_url(data.callback_url):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Callback URL origin is not allowed",
        )
    if data.return_url is not None and not settings.allows_callback_url(
        data.return_url
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Return URL origin is not allowed",
        )

    if data.return_url is not None:
        start_payment(data.payment_id, str(data.return_url))
    job = Job(job_type="Payment", data=data)
    try:
        QUEUE.put_nowait(job)
    except asyncio.QueueFull:
        forget_payment(data.payment_id)
        logger.warning(
            "Payment rejected because the worker queue is full",
            extra={
                "event": "payment.queue_full",
                "context": {"payment_id": data.payment_id},
            },
        )
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Worker queue is full"
        )
    logger.info(
        "Payment accepted",
        extra={"event": "payment.accepted", "context": {"payment_id": data.payment_id}},
    )
    return MockPaymentResponse(
        gateway_redirect_url=f"{settings.MOCK_SERVER_URL.rstrip('/')}/checkout-sim/{data.payment_id}"
    )


@router.post(
    "/refund",
    response_model=MockRefundResponse,
    description="Return a successful simulated refund response.",
)
async def refund_payment(
    data: Annotated[
        MockRefundRequest, Body(description="The parent transaction and refund amount.")
    ],
) -> MockRefundResponse:
    """Return a successful simulated refund response.

    Args:
        data: The parent transaction and refund amount.

    Returns:
        The generated provider transaction ID and refund status.
    """
    provider_txn_id = (
        f"prov_ref_{uuid.uuid5(uuid.NAMESPACE_URL, data.parent_provider_txn_id).hex}"
    )
    logger.info("Mock refund completed", extra={"event": "refund.completed"})
    return MockRefundResponse(provider_txn_id=provider_txn_id, status="Succeeded")
