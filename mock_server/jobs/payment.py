"""Mock payment processing and callback delivery."""

import asyncio
import random
import uuid

import httpx

from ..logger import get_logger
from ..payment_state import complete_payment
from ..schemas import MockPaymentRequest, MockPaymentWebhookPayload
from .signment import sign_payload
from .webhook import post_signed_webhook

logger = get_logger(__name__)


async def process_payment(data: MockPaymentRequest) -> None:
    """Simulate a payment and deliver its signed webhook callback.

    Args:
        data: The payment request to process.
    """
    await asyncio.sleep(3)  # Simulate payment processing
    state = random.random()
    is_success = state < 0.8
    provider_txn_id = str(uuid.uuid4())
    if is_success:
        payload = MockPaymentWebhookPayload(
            payment_id=data.payment_id,
            provider_txn_id=provider_txn_id,
            status="Succeeded",
            failure_reason=None,
        )
    else:
        reason = random.choice(
            [
                "Insufficient funds",
                "Card expired",
                "3D Secure verification failed",
                "Bank declined transaction",
            ]
        )
        payload = MockPaymentWebhookPayload(
            payment_id=data.payment_id,
            provider_txn_id=provider_txn_id,
            status="Failed",
            failure_reason=reason,
        )

    signed_payload, payload_bytes = sign_payload(payload)
    logger.info(
        "Mock payment processed",
        extra={
            "event": "payment.processed",
            "context": {"payment_id": data.payment_id, "status": payload.status},
        },
    )
    try:
        async with httpx.AsyncClient() as client:
            await post_signed_webhook(
                client=client,
                callback_url=data.callback_url,
                payload=payload_bytes,
                signature=signed_payload,
            )
    except Exception:
        complete_payment(data.payment_id, payload.status, callback_delivered=False)
        raise
    complete_payment(data.payment_id, payload.status, callback_delivered=True)
    logger.info(
        "Payment webhook delivered",
        extra={
            "event": "payment.webhook_delivered",
            "context": {"payment_id": data.payment_id},
        },
    )
