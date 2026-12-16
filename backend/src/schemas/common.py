from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer


def _format_utc(value: datetime) -> str:
    if value.tzinfo is not None:
        value = value.astimezone(UTC)
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


UTCDatetime = Annotated[
    datetime, PlainSerializer(_format_utc, return_type=str, when_used="json")
]

Money = Annotated[Decimal, PlainSerializer(float, return_type=float, when_used="json")]

PersonRole = Literal["Customer", "Admin"]
PersonStatus = Literal["Active", "Inactive", "Deleted"]
CustomerType = Literal["Individual", "Company"]
VerificationType = Literal["Phone", "Email"]
DiscountType = Literal["Percentage", "Fixed Amount"]
OrderStatus = Literal[
    "Pending",
    "Paid",
    "Preparing",
    "Shipped",
    "Delivered",
    "Cancelled",
    "Returned",
    "Refunded",
]
PaymentType = Literal["Charge", "Refund"]
PaymentMethod = Literal["Credit Card", "Bank Transfer", "Debit Card"]
PaymentStatus = Literal["Pending", "Succeeded", "Failed", "Refunded"]
ShipmentType = Literal["Outbound", "Return"]
ShipmentStatus = Literal[
    "Preparing", "Shipped", "In Transit", "Delivered", "Returned", "Cancelled"
]
CommentStatus = Literal["Pending", "Approved", "Rejected"]
DeviceType = Literal["Desktop", "Mobile", "Tablet", "Bot", "Unknown"]
ClientEventType = Literal[
    "page_view",
    "category_view",
    "search",
    "filter_apply",
    "product_view",
    "variant_select",
    "image_zoom",
    "review_read",
    "wishlist_add",
    "wishlist_remove",
    "cart_add",
    "cart_update",
    "cart_remove",
]
EventType = Literal[
    "page_view",
    "category_view",
    "search",
    "filter_apply",
    "product_view",
    "variant_select",
    "image_zoom",
    "review_read",
    "wishlist_add",
    "wishlist_remove",
    "cart_add",
    "cart_update",
    "cart_remove",
    "coupon_apply",
    "checkout_start",
    "order_placed",
    "payment_succeeded",
    "payment_failed",
    "login",
    "register",
    "logout",
]


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class PaginationParams(BaseModel):
    page: int = Field(default=1, ge=1)
    limit: int = Field(default=20, ge=1, le=100)

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.limit


class PaginationResponse(BaseModel):
    page: int
    limit: int
    total_items: int
    total_pages: int


class MessageResponse(BaseModel):
    message: str
