from abc import ABC, abstractmethod

from pydantic import AnyHttpUrl, BaseModel


class ShipmentRequest(BaseModel):
    shipment_id: int
    carrier: str
    tracking_number: str
    callback_url: AnyHttpUrl


class ShipmentResponse(BaseModel):
    tracking_number: str
    tracking_url: AnyHttpUrl


class ShippingProvider(ABC):
    @abstractmethod
    async def create_shipment(
        self,
        request: ShipmentRequest,
    ) -> ShipmentResponse:
        pass
