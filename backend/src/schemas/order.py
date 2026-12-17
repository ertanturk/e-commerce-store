from pydantic import BaseModel, Field

from src.schemas.common import (
    Money,
    OrderStatus,
    ORMModel,
    PaginationResponse,
    UTCDatetime,
)
from src.schemas.payment import PaymentResponse
from src.schemas.shipment import ShipmentResponse


class CheckoutRequest(BaseModel):
    shipping_address_id: int
    coupon_code: str | None = Field(default=None, max_length=50)
    use_billing_profile: bool = False


class OrderCreatedResponse(ORMModel):
    order_id: int
    person_id: int
    order_number: str
    status: OrderStatus
    subtotal: Money
    total_discount: Money
    total_kdv: Money
    shipping_cost: Money
    total_price: Money
    created_at: UTCDatetime


class OrderItemResponse(ORMModel):
    order_item_id: int
    variant_id: int
    product_name_snapshot: str
    sku_snapshot: str
    color_snapshot: str | None
    size_snapshot: str | None
    quantity: int
    base_unit_price: Money
    unit_price: Money
    coupon_discount: Money
    kdv_rate: Money
    total_kdv: Money
    total_price: Money


class CheckoutResponse(BaseModel):
    order: OrderCreatedResponse
    items: list[OrderItemResponse]


class OrderListQuery(BaseModel):
    status: OrderStatus | None = None
    person_id: int | None = None
    page: int = Field(default=1, ge=1)
    limit: int = Field(default=20, ge=1, le=100)


class OrderResponse(ORMModel):
    order_id: int
    person_id: int
    order_number: str
    status: OrderStatus
    subtotal: Money
    total_discount: Money
    total_kdv: Money
    shipping_cost: Money
    total_price: Money
    created_at: UTCDatetime
    updated_at: UTCDatetime | None


class OrderListResponse(BaseModel):
    items: list[OrderResponse]
    pagination: PaginationResponse


class AdminSalesDay(BaseModel):
    day: str
    revenue: Money
    order_count: int


class AdminTopProduct(BaseModel):
    name: str
    units_sold: int


class AdminSalesSummary(BaseModel):
    paid_orders: int
    units_sold: int
    net_sales: Money
    daily_sales: list[AdminSalesDay]
    top_products: list[AdminTopProduct]


class OrderDetailOrderResponse(OrderResponse):
    shipping_address_snapshot: str
    billing_snapshot: str
    billing_tc_no: str | None = None


class CouponUsageResponse(ORMModel):
    coupon_usage_id: int
    coupon_id: int
    discount_applied: Money
    used_at: UTCDatetime


class OrderDetailResponse(BaseModel):
    order: OrderDetailOrderResponse
    items: list[OrderItemResponse]
    coupon_usage: CouponUsageResponse | None
    payments: list[PaymentResponse]
    shipments: list[ShipmentResponse]


class OrderStatusResponse(ORMModel):
    order_id: int
    status: OrderStatus
    updated_at: UTCDatetime


class UpdateOrderStatusRequest(BaseModel):
    status: OrderStatus
