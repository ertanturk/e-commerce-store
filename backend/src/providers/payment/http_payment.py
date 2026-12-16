import httpx
from fastapi import HTTPException
from pydantic import AnyHttpUrl, ValidationError

from .base import (
    PaymentInitResponse,
    PaymentProvider,
    PaymentRequest,
    RefundRequest,
    RefundResponse,
)


class HttpPaymentProvider(PaymentProvider):
    def __init__(self, base_url: str):
        self.base_url = base_url

    async def send_payment(self, request: PaymentRequest) -> AnyHttpUrl:
        async with httpx.AsyncClient(base_url=self.base_url, timeout=10.0) as client:
            try:
                response = await client.post(
                    "/payments/init",
                    json=request.model_dump(mode="json"),
                )
                response.raise_for_status()
                data = PaymentInitResponse.model_validate_json(response.content)
                return data.gateway_redirect_url
            except httpx.HTTPError as exc:
                status_code = (
                    429
                    if isinstance(exc, httpx.HTTPStatusError)
                    and exc.response.status_code == 429
                    else 502
                )
                detail = (
                    "Payment provider is temporarily busy"
                    if status_code == 429
                    else "Payment provider error"
                )
                raise HTTPException(status_code=status_code, detail=detail) from exc
            except ValidationError as exc:
                raise HTTPException(
                    status_code=502,
                    detail="Invalid payment provider response",
                ) from exc

    async def refund_payment(self, request: RefundRequest) -> str:
        async with httpx.AsyncClient(base_url=self.base_url, timeout=10.0) as client:
            try:
                response = await client.post(
                    "/payments/refund",
                    json=request.model_dump(mode="json"),
                )
                response.raise_for_status()
                data = RefundResponse.model_validate_json(response.content)
                if data.status != "Succeeded":
                    raise HTTPException(
                        status_code=502,
                        detail="Payment provider did not complete the refund",
                    )
                return data.provider_txn_id
            except httpx.HTTPError as exc:
                status_code = (
                    429
                    if isinstance(exc, httpx.HTTPStatusError)
                    and exc.response.status_code == 429
                    else 502
                )
                detail = (
                    "Payment provider is temporarily busy"
                    if status_code == 429
                    else "Payment refund provider error"
                )
                raise HTTPException(status_code=status_code, detail=detail) from exc
            except ValidationError as exc:
                raise HTTPException(
                    status_code=502,
                    detail="Invalid payment refund response",
                ) from exc
