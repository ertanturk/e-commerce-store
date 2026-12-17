"""Pydantic request, response, and webhook models for the mock server."""

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import AnyHttpUrl, BaseModel, PlainSerializer
from pydantic.types import Annotated

Money = Annotated[Decimal, PlainSerializer(float, return_type=float, when_used="json")]
PaymentMethod = Literal["Credit Card", "Bank Transfer", "Debit Card"]
PaymentStatus = Literal["Succeeded", "Failed"]
VerificationChannel = Literal["Phone", "Email"]
ShipmentStatus = Literal["Shipped", "In Transit", "Delivered", "Returned"]


# Payment
class MockPaymentRequest(BaseModel):
    """Input required to start a simulated payment."""

    payment_id: int
    amount: Money
    method: PaymentMethod
    installment_count: int
    callback_url: AnyHttpUrl
    return_url: AnyHttpUrl | None = None


class MockRefundRequest(BaseModel):
    """Input required to simulate a refund."""

    parent_provider_txn_id: str
    amount: Money


class MockPaymentResponse(BaseModel):
    """Response containing the simulated payment checkout URL."""

    gateway_redirect_url: AnyHttpUrl


class MockRefundResponse(BaseModel):
    """Result of a simulated refund operation."""

    provider_txn_id: str
    status: PaymentStatus


class MockPaymentWebhookPayload(BaseModel):
    """Payment result delivered to the configured callback URL."""

    payment_id: int
    provider_txn_id: str
    status: PaymentStatus
    failure_reason: str | None = None


# Shipment
class MockShipmentRequest(BaseModel):
    """Input required to create a simulated shipment."""

    shipment_id: int
    carrier: str
    tracking_number: str
    callback_url: AnyHttpUrl


class MockShipmentResponse(BaseModel):
    """Response containing shipment tracking information."""

    tracking_number: str
    tracking_url: AnyHttpUrl


class MockShipmentWebhookPayload(BaseModel):
    """Shipment status update delivered to the configured callback URL."""

    tracking_number: str
    status: ShipmentStatus
    occurred_at: datetime | None = None


# Notification
class MockNotificationRequest(BaseModel):
    """Input required to simulate a verification notification."""

    channel: VerificationChannel
    target: str
    code: str


class MockNotificationResponse(BaseModel):
    """Acknowledgement that a notification was accepted for delivery."""

    status: Literal["accepted"]
