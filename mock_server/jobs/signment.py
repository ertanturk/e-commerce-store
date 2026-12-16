"""Webhook payload signing helpers."""

import hashlib
import hmac

from ..config import get_settings
from ..schemas import MockPaymentWebhookPayload, MockShipmentWebhookPayload


def sign_payload(
    payload: MockPaymentWebhookPayload | MockShipmentWebhookPayload,
) -> tuple[str, bytes]:
    """Serialize and sign a payment or shipment webhook payload.

    Args:
        payload: The webhook payload to serialize and sign.

    Returns:
        A tuple containing the hexadecimal HMAC signature and payload bytes.
    """
    payload_str = payload.model_dump_json()
    payload_bytes = payload_str.encode("utf-8")

    settings = get_settings()
    secret = (
        settings.PAYMENT_WEBHOOK_SECRET.get_secret_value()
        if isinstance(payload, MockPaymentWebhookPayload)
        else settings.SHIPMENT_WEBHOOK_SECRET.get_secret_value()
    )
    secret_bytes = secret.encode("utf-8")
    hmac_obj = hmac.new(secret_bytes, payload_bytes, hashlib.sha256)
    signature = hmac_obj.hexdigest()
    return signature, payload_bytes
