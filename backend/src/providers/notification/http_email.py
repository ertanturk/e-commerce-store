import httpx
from fastapi import HTTPException
from pydantic import ValidationError

from .base import NotificationProvider, NotificationResponse, VerificationRequest


class HttpEmailNotification(NotificationProvider):
    def __init__(self, base_url: str):
        self.base_url = base_url

    async def send_verification_code(self, request: VerificationRequest) -> None:
        async with httpx.AsyncClient(base_url=self.base_url, timeout=10.0) as client:
            try:
                response = await client.post(
                    "/notifications/send", json=request.model_dump()
                )
                response.raise_for_status()
                NotificationResponse.model_validate_json(response.content)
            except httpx.HTTPError as exc:
                status_code = (
                    429
                    if isinstance(exc, httpx.HTTPStatusError)
                    and exc.response.status_code == 429
                    else 502
                )
                detail = (
                    "Notification provider is temporarily busy"
                    if status_code == 429
                    else "Notification provider error"
                )
                raise HTTPException(status_code=status_code, detail=detail) from exc
            except ValidationError as exc:
                raise HTTPException(
                    status_code=502,
                    detail="Invalid notification provider response",
                ) from exc
