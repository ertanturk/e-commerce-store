"""Mock shipment progression and callback delivery."""

import asyncio
import random
from datetime import UTC, datetime

import httpx

from ..logger import get_logger
from ..schemas import MockShipmentRequest, MockShipmentWebhookPayload, ShipmentStatus
from .signment import sign_payload
from .webhook import post_signed_webhook

logger = get_logger(__name__)


async def process_shipping(data: MockShipmentRequest) -> None:
    """Simulate shipment status updates and deliver signed callbacks.

    Args:
        data: The shipment request to process.
    """
    await asyncio.sleep(5)  # Simulate the shipment
    state = random.random()
    flow: list[ShipmentStatus] = (
        ["Shipped", "In Transit", "Delivered"]
        if state < 0.9
        else ["Shipped", "In Transit", "Returned"]
    )
    async with httpx.AsyncClient() as client:
        for status in flow:
            await asyncio.sleep(5)  # Delay between status updates
            payload = MockShipmentWebhookPayload(
                tracking_number=data.tracking_number,
                status=status,
                occurred_at=datetime.now(UTC),
            )
            signed_payload, payload_bytes = sign_payload(payload)
            await post_signed_webhook(
                client=client,
                callback_url=data.callback_url,
                payload=payload_bytes,
                signature=signed_payload,
            )
            logger.info(
                "Shipment status webhook delivered",
                extra={
                    "event": "shipment.webhook_delivered",
                    "context": {"shipment_id": data.shipment_id, "status": status},
                },
            )
