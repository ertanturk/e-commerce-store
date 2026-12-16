import httpx
from fastapi import HTTPException
from pydantic import ValidationError

from .base import ShipmentRequest, ShipmentResponse, ShippingProvider


class HttpShippingProvider(ShippingProvider):
    def __init__(self, base_url: str):
        self.base_url = base_url

    async def create_shipment(self, request: ShipmentRequest) -> ShipmentResponse:
        async with httpx.AsyncClient(base_url=self.base_url, timeout=10.0) as client:
            try:
                response = await client.post(
                    "/shipments/create",
                    json=request.model_dump(mode="json"),
                )
                response.raise_for_status()
                return ShipmentResponse.model_validate_json(response.content)
            except httpx.HTTPError as exc:
                status_code = (
                    429
                    if isinstance(exc, httpx.HTTPStatusError)
                    and exc.response.status_code == 429
                    else 502
                )
                detail = (
                    "Shipping provider is temporarily busy"
                    if status_code == 429
                    else "Shipping provider error"
                )
                raise HTTPException(status_code=status_code, detail=detail) from exc
            except ValidationError as exc:
                raise HTTPException(
                    status_code=502,
                    detail="Invalid shipping provider response",
                ) from exc
