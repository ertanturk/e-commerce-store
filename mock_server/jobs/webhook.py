"""Retry helper for signed mock-server webhook delivery."""

import asyncio

import httpx
from pydantic import AnyHttpUrl

from ..logger import get_logger

logger = get_logger(__name__)
MAX_WEBHOOK_ATTEMPTS = 3
RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


async def post_signed_webhook(
    client: httpx.AsyncClient,
    callback_url: AnyHttpUrl,
    payload: bytes,
    signature: str,
) -> None:
    """Deliver one signed callback, retrying transient network/server failures.

    Args:
        client: HTTP client used for callback delivery.
        callback_url: Validated and allowlisted callback destination.
        payload: Serialized request body that was used to compute the signature.
        signature: Hexadecimal HMAC signature for ``payload``.

    Raises:
        httpx.HTTPError: If the callback fails after retries or returns a
            non-retryable HTTP error.
    """
    for attempt in range(1, MAX_WEBHOOK_ATTEMPTS + 1):
        try:
            response = await client.post(
                str(callback_url),
                content=payload,
                headers={
                    "X-Webhook-Signature": signature,
                    "Content-Type": "application/json",
                },
                timeout=10,
            )
            response.raise_for_status()
            return
        except httpx.HTTPStatusError as exc:
            if (
                exc.response.status_code not in RETRYABLE_STATUS_CODES
                or attempt == MAX_WEBHOOK_ATTEMPTS
            ):
                raise
            retry_reason = f"HTTP {exc.response.status_code}"
        except httpx.RequestError as exc:
            if attempt == MAX_WEBHOOK_ATTEMPTS:
                raise
            retry_reason = type(exc).__name__

        logger.warning(
            "Retrying webhook delivery after a transient failure",
            extra={
                "event": "webhook.retry",
                "context": {"attempt": attempt, "reason": retry_reason},
            },
        )
        await asyncio.sleep(0.25 * (2 ** (attempt - 1)))
