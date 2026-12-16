from typing import Literal

from pydantic import BaseModel, Field

from src.schemas.common import (
    OrderStatus,
    ORMModel,
    PaginationResponse,
    ShipmentStatus,
    ShipmentType,
    UTCDatetime,
)


class ShipmentItemRequest(BaseModel):
    order_item_id: int
    quantity: int = Field(ge=1)


class CreateShipmentRequest(BaseModel):
    order_id: int
    type: ShipmentType
    carrier: str = Field(min_length=1, max_length=100)
    tracking_number: str | None = Field(default=None, max_length=100)
    tracking_url: str | None = Field(default=None, max_length=500)
    items: list[ShipmentItemRequest] = Field(min_length=1)


class ShipmentResponse(ORMModel):
    shipment_id: int
    order_id: int
    type: ShipmentType
    carrier: str
    tracking_number: str | None
    tracking_url: str | None
    status: ShipmentStatus
    shipped_at: UTCDatetime | None
    delivered_at: UTCDatetime | None
    created_at: UTCDatetime


class ShipmentItemResponse(ORMModel):
    shipment_item_id: int
    shipment_id: int
    order_item_id: int
    quantity: int


class CreateShipmentResponse(BaseModel):
    shipment: ShipmentResponse
    items: list[ShipmentItemResponse]


class ShipmentWebhookRequest(BaseModel):
    tracking_number: str = Field(min_length=1, max_length=100)
    status: Literal["Shipped", "In Transit", "Delivered", "Returned"]
    occurred_at: UTCDatetime | None = None


class ShipmentWebhookResponse(BaseModel):
    shipment_id: int
    tracking_number: str
    status: ShipmentStatus
    order_status: OrderStatus


class ShipmentListQuery(BaseModel):
    order_id: int | None = None
    status: ShipmentStatus | None = None
    page: int = Field(default=1, ge=1)
    limit: int = Field(default=20, ge=1, le=100)


class ShipmentListResponse(BaseModel):
    items: list[ShipmentResponse]
    pagination: PaginationResponse


class UpdateShipmentRequest(BaseModel):
    carrier: str | None = Field(default=None, min_length=1, max_length=100)
    tracking_number: str | None = Field(default=None, max_length=100)
    tracking_url: str | None = Field(default=None, max_length=500)
    status: ShipmentStatus | None = None


class ShipmentUpdatedResponse(ORMModel):
    shipment_id: int
    order_id: int
    type: ShipmentType
    carrier: str
    tracking_number: str | None
    tracking_url: str | None
    status: ShipmentStatus
    shipped_at: UTCDatetime | None
    delivered_at: UTCDatetime | None
    updated_at: UTCDatetime | None


class UpdateShipmentResponse(BaseModel):
    shipment: ShipmentUpdatedResponse
