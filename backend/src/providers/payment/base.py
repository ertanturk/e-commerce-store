from abc import ABC, abstractmethod
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import AnyHttpUrl, BaseModel, Field, PlainSerializer

PaymentMethod = Literal["Credit Card", "Bank Transfer", "Debit Card"]


class PaymentRequest(BaseModel):
    payment_id: int
    amount: Annotated[
        Decimal, PlainSerializer(float, return_type=float, when_used="json")
    ]
    method: Literal["Credit Card", "Bank Transfer", "Debit Card"]
    installment_count: int
    callback_url: AnyHttpUrl
    return_url: AnyHttpUrl | None = None


class RefundRequest(BaseModel):
    """Input required to simulate a refund."""

    parent_provider_txn_id: str
    amount: Annotated[
        Decimal, PlainSerializer(float, return_type=float, when_used="json")
    ]


class PaymentInitResponse(BaseModel):
    """Validated response returned when a payment is initialized."""

    gateway_redirect_url: AnyHttpUrl


class RefundResponse(BaseModel):
    """Validated result returned by a refund provider."""

    provider_txn_id: str = Field(min_length=1)
    status: Literal["Succeeded", "Failed"]


class PaymentProvider(ABC):
    @abstractmethod
    async def send_payment(
        self,
        request: PaymentRequest,
    ) -> AnyHttpUrl:
        pass

    @abstractmethod
    async def refund_payment(
        self,
        request: RefundRequest,
    ) -> str:
        pass
