from pydantic import BaseModel, Field

from src.schemas.common import Money, ORMModel, UTCDatetime


class CartItemDetailResponse(ORMModel):
    cart_item_id: int
    variant_id: int
    product_id: int
    product_name: str
    primary_image_url: str | None = None
    color: str | None
    size: str | None
    sku: str
    quantity: int
    base_unit_price: Money
    effective_unit_price: Money
    kdv_rate: Money
    line_total: Money
    available_stock: int
    is_available: bool


class CartSummaryResponse(BaseModel):
    subtotal: Money
    variant_discount: Money
    items_total: Money


class CartResponse(BaseModel):
    cart_id: int
    items: list[CartItemDetailResponse]
    summary: CartSummaryResponse


class AddCartItemRequest(BaseModel):
    variant_id: int
    quantity: int = Field(ge=1)


class UpdateCartItemRequest(BaseModel):
    quantity: int = Field(ge=1)


class CartItemResponse(ORMModel):
    cart_item_id: int
    cart_id: int
    variant_id: int
    quantity: int
    added_at: UTCDatetime
    updated_at: UTCDatetime | None


class CartItemEnvelope(BaseModel):
    cart_item: CartItemResponse


class WishlistItemDetailResponse(ORMModel):
    wishlist_item_id: int
    variant_id: int
    product_id: int
    product_name: str
    primary_image_url: str | None = None
    color: str | None
    size: str | None
    base_price: Money
    discount_price: Money | None
    in_stock: bool
    added_at: UTCDatetime


class WishlistResponse(BaseModel):
    wishlist_id: int
    items: list[WishlistItemDetailResponse]


class AddWishlistItemRequest(BaseModel):
    variant_id: int


class WishlistItemResponse(ORMModel):
    wishlist_item_id: int
    wishlist_id: int
    variant_id: int
    added_at: UTCDatetime


class WishlistItemEnvelope(BaseModel):
    wishlist_item: WishlistItemResponse
