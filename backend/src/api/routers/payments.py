"""Payment checkout, webhook, history, and refund routes."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from ...api.dependencies import PaymentsServiceDep
from ...schemas.error import ErrorResponse
from ...schemas.payment import (
    CreatePaymentRequest,
    CreatePaymentResponse,
    PaymentListQuery,
    PaymentListResponse,
    PaymentWebhookRequest,
    PaymentWebhookResponse,
    RefundPaymentRequest,
    RefundPaymentResponse,
)
from ...utils.exceptions.exceptions import UnauthorizedException
from ...utils.exceptions.status_codes import (
    HTTP_200_OK,
    HTTP_201_CREATED,
    HTTP_401_UNAUTHORIZED,
    HTTP_402_CONFLICT,
    HTTP_403_FORBIDDEN,
    HTTP_404_NOT_FOUND,
    HTTP_501_INTERNAL_SERVER_ERROR,
)

router = APIRouter(
    prefix="/payments",
    tags=["Payments"],
    responses={
        HTTP_501_INTERNAL_SERVER_ERROR: {
            "model": ErrorResponse,
            "description": "Internal Server Error",
        },
    },
)

_bearer_scheme = HTTPBearer(auto_error=False)
Credentials = Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)]
SessionToken = Annotated[UUID | None, Header(alias="X-Session-Token")]


def _require_bearer_token(credentials: HTTPAuthorizationCredentials | None) -> str:
    """Return bearer credentials or raise the API's standard auth error."""
    if credentials is None:
        raise UnauthorizedException("Bearer token is required")
    return credentials.credentials


@router.post(
    "",
    response_model=CreatePaymentResponse,
    status_code=HTTP_201_CREATED,
    summary="Create a new payment",
    responses={
        HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Unauthorized"},
        HTTP_402_CONFLICT: {
            "model": ErrorResponse,
            "description": "Order is not pending or payment details are invalid",
        },
        HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Order belongs to another account",
        },
        HTTP_404_NOT_FOUND: {"model": ErrorResponse, "description": "Order not found"},
    },
)
async def create_payment(
    payload: CreatePaymentRequest,
    credentials: Credentials,
    service: PaymentsServiceDep,
    session_token: SessionToken = None,
) -> CreatePaymentResponse:
    return await service.create_payment(
        _require_bearer_token(credentials), payload, session_token
    )


@router.post(
    "/webhook",
    response_model=PaymentWebhookResponse,
    status_code=HTTP_200_OK,
    summary="Handle a signed payment-provider callback",
    description="Public provider callback authenticated with the X-Webhook-Signature HMAC header.",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "schema": PaymentWebhookRequest.model_json_schema(),
                },
            },
        },
    },
    responses={
        HTTP_402_CONFLICT: {
            "model": ErrorResponse,
            "description": "Invalid payment state or duplicate transaction",
        },
        HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Invalid gateway signature",
        },
        HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "Payment not found",
        },
    },
)
async def handle_webhook(
    request: Request,
    service: PaymentsServiceDep,
    signature: Annotated[str | None, Header(alias="X-Webhook-Signature")] = None,
) -> PaymentWebhookResponse:
    return await service.handle_webhook(request, signature)


@router.get(
    "",
    response_model=PaymentListResponse,
    status_code=HTTP_200_OK,
    summary="List payments visible to the current account",
    responses={
        HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Unauthorized"},
    },
)
async def list_payments(
    query: Annotated[PaymentListQuery, Depends()],
    credentials: Credentials,
    service: PaymentsServiceDep,
    session_token: SessionToken = None,
) -> PaymentListResponse:
    return await service.list_payments(_require_bearer_token(credentials), query)


@router.post(
    "/{payment_id}/refund",
    response_model=RefundPaymentResponse,
    status_code=HTTP_201_CREATED,
    summary="Refund an owned payment or an admin-selected payment",
    responses={
        HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Unauthorized"},
        HTTP_402_CONFLICT: {
            "model": ErrorResponse,
            "description": "Charge is not refundable or refund amount is invalid",
        },
        HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Payment owner or Admin role required",
        },
        HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "Parent charge payment not found",
        },
    },
)
async def refund_payment(
    payment_id: int,
    payload: RefundPaymentRequest,
    credentials: Credentials,
    service: PaymentsServiceDep,
    session_token: SessionToken = None,
) -> RefundPaymentResponse:
    return await service.refund_payment(
        _require_bearer_token(credentials), payment_id, payload
    )
