import hashlib
import hmac
from typing import Literal

from ...config.settings import get_settings


class SignatureVerifier:
    def __init__(self):
        self.settings = get_settings()

    def verify(
        self,
        raw_payload: bytes,
        signature: str,
        payload_type: Literal["Payment", "Shipment"],
    ) -> bool:
        secret = (
            self.settings.PAYMENT_WEBHOOK_SECRET.get_secret_value()
            if payload_type == "Payment"
            else self.settings.SHIPMENT_WEBHOOK_SECRET.get_secret_value()
        )
        return hmac.compare_digest(
            hmac.new(secret.encode("utf-8"), raw_payload, hashlib.sha256).hexdigest(),
            signature,
        )
