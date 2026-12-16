"""HTTP endpoint for creating mock shipments."""

import asyncio
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Body, status
from fastapi.exceptions import HTTPException

from ..config import get_settings
from ..logger import get_logger
from ..queue_manager import QUEUE, Job
from ..schemas import MockShipmentRequest, MockShipmentResponse

logger = get_logger(__name__)
settings = get_settings()
router = APIRouter(
    prefix="/shipments",
    tags=["Shipments"],
    responses={404: {"description": "Not found"}},
)


@router.post(
    "/create",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=MockShipmentResponse,
    responses={
        403: {"description": "Callback origin is not allowed"},
        429: {"description": "Worker queue is full"},
    },
    description="Queue a shipment for asynchronous mock processing.",
)
async def create_shipment(
    data: Annotated[
        MockShipmentRequest, Body(description="The shipment request to process.")
    ],
) -> MockShipmentResponse:
    """Queue a shipment for asynchronous mock processing.

    Args:
        data: The shipment request to process.

    Returns:
        A response containing the tracking number and tracking URL.

    Raises:
        HTTPException: If the callback origin is not allowed or the worker queue
            has reached capacity.
    """
    if not settings.allows_callback_url(data.callback_url):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Callback URL origin is not allowed",
        )

    job = Job(job_type="Shipping", data=data)
    try:
        QUEUE.put_nowait(job)
    except asyncio.QueueFull:
        logger.warning(
            "Shipment rejected because the worker queue is full",
            extra={
                "event": "shipment.queue_full",
                "context": {"shipment_id": data.shipment_id},
            },
        )
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Worker queue is full"
        )
    logger.info(
        "Shipment accepted",
        extra={
            "event": "shipment.accepted",
            "context": {"shipment_id": data.shipment_id},
        },
    )
    return MockShipmentResponse(
        tracking_number=data.tracking_number,
        tracking_url=(
            f"{settings.MOCK_SERVER_URL.rstrip('/')}/track?"
            f"{urlencode({'tracking_number': data.tracking_number})}"
        ),
    )
