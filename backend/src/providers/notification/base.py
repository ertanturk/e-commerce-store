from abc import ABC, abstractmethod
from typing import Literal

from pydantic import BaseModel, Field


class VerificationRequest(BaseModel):
    channel: Literal["Email", "Phone"]
    target: str = Field(min_length=1, max_length=255)
    code: str = Field(min_length=6, max_length=6, pattern=r"^\d{6}$")


class NotificationResponse(BaseModel):
    """Acknowledgement returned when a notification is accepted for delivery."""

    status: Literal["accepted"]


class NotificationProvider(ABC):
    @abstractmethod
    async def send_verification_code(
        self,
        request: VerificationRequest,
    ) -> None:
        pass
