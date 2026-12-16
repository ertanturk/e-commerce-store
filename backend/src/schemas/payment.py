from decimal import Decimal
from typing import Literal, Self

from pydantic import BaseModel, Field, model_validator

from src.schemas.common import (
    Money,
    OrderStatus,
    ORMModel,
    PaginationResponse,
    PaymentMethod,
    PaymentStatus,
    PaymentType,
    UTCDatetime,
)


class CreatePaymentRequest(BaseModel):
    order_id: int
    method: PaymentMethod
    installment_count: int = Field(default=1, ge=1)

    @model_validator(mode="after")
    def _check_installments(self) -> Self:
        if self.method != "Credit Card" and self.installment_count != 1:
            raise ValueError(
                "installment_count must be 1 for Debit Card and Bank Transfer"
            )
        return self


class PaymentCreatedResponse(ORMModel):
    payment_id: int
    order_id: int
    parent_payment_id: int | None
    provider_txn_id: str | None
    type: PaymentType
    method: PaymentMethod
    status: PaymentStatus
    amount: Money
    installment_count: int
    created_at: UTCDatetime


class CreatePaymentResponse(BaseModel):
    payment: PaymentCreatedResponse
    gateway_redirect_url: str


class PaymentWebhookRequest(BaseModel):
    payment_id: int
    provider_txn_id: str = Field(min_length=1, max_length=255)
    status: Literal["Succeeded", "Failed"]
    failure_reason: str | None = Field(default=None, max_length=255)


class PaymentWebhookResponse(BaseModel):
    payment_id: int
    status: PaymentStatus
    order_status: OrderStatus


class PaymentListQuery(BaseModel):
    order_id: int | None = None
    status: PaymentStatus | None = None
    page: int = Field(default=1, ge=1)
    limit: int = Field(default=20, ge=1, le=100)


class PaymentResponse(ORMModel):
    payment_id: int
    order_id: int
    parent_payment_id: int | None
    provider_txn_id: str | None
    type: PaymentType
    method: PaymentMethod
    status: PaymentStatus
    amount: Money
    installment_count: int
    failure_reason: str | None
    paid_at: UTCDatetime | None
    created_at: UTCDatetime


class PaymentListResponse(BaseModel):
    items: list[PaymentResponse]
    pagination: PaginationResponse


class RefundPaymentRequest(BaseModel):
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)


class RefundPaymentSummaryResponse(ORMModel):
    payment_id: int
    order_id: int
    parent_payment_id: int | None
    provider_txn_id: str | None
    type: PaymentType
    method: PaymentMethod
    status: PaymentStatus
    amount: Money
    installment_count: int
    paid_at: UTCDatetime | None
    created_at: UTCDatetime


class RefundPaymentResponse(BaseModel):
    refund_payment: RefundPaymentSummaryResponse
