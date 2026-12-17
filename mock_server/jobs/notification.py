"""Notification job processing and in-memory mock inbox."""

import asyncio
from collections import deque
from datetime import UTC, datetime

from ..logger import get_logger
from ..schemas import MockNotificationRequest

logger = get_logger(__name__)

INBOX: deque[dict[str, str]] = deque(maxlen=50)


async def process_notification(data: MockNotificationRequest) -> None:
    """Simulate sending a notification and store it in the mock inbox.

    Args:
        data: The notification destination, channel, and verification code.
    """
    await asyncio.sleep(0.5)  # Delay to simulate network latency

    record = {
        "channel": data.channel,
        "target": data.target,
        "code": data.code,
        "sent_at": datetime.now(UTC).isoformat(),
    }
    INBOX.appendleft(record)
    logger.info(
        "Mock notification sent",
        extra={
            "event": "notification.sent",
            "context": {
                "channel": data.channel,
                "target": data.target,
                "verification_code": data.code,
            },
        },
    )
