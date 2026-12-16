"""Shipment administration, tracking, and signed carrier callback routes."""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from ...api.dependencies import ShipmentsServiceDep
from ...schemas.error import ErrorResponse
from ...schemas.shipment import (
    CreateShipmentRequest,
    CreateShipmentResponse,
    ShipmentListQuery,
    ShipmentListResponse,
    ShipmentWebhookRequest,
    ShipmentWebhookResponse,
    UpdateShipmentRequest,
    UpdateShipmentResponse,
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
    prefix="/shipments",
    tags=["Shipments"],
    responses={
        HTTP_501_INTERNAL_SERVER_ERROR: {
            "model": ErrorResponse,
            "description": "Internal Server Error",
        }
    },
)

_bearer_scheme = HTTPBearer(auto_error=False)
Credentials = Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)]


def _require_token(credentials: HTTPAuthorizationCredentials | None) -> str:
    if credentials is None:
        raise UnauthorizedException("Bearer token is required")
    return credentials.credentials


@router.post(
    "",
    response_model=CreateShipmentResponse,
    status_code=HTTP_201_CREATED,
    summary="Create a shipment (Admin)",
    responses={
        HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Unauthorized"},
        HTTP_402_CONFLICT: {
            "model": ErrorResponse,
            "description": "Shipment rules or uniqueness conflict",
        },
        HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Admin role required",
        },
        HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "Order or order item not found",
        },
    },
)
async def create_shipment(
    payload: CreateShipmentRequest,
    credentials: Credentials,
    service: ShipmentsServiceDep,
) -> CreateShipmentResponse:
    return await service.create(_require_token(credentials), payload)


@router.post(
    "/webhook",
    response_model=ShipmentWebhookResponse,
    status_code=HTTP_200_OK,
    summary="Process a signed carrier status callback",
    description="Public carrier callback authenticated with X-Webhook-Signature.",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "schema": ShipmentWebhookRequest.model_json_schema(),
                },
            },
        },
    },
    responses={
        422: {
            "model": ErrorResponse,
            "description": "Invalid shipment webhook payload",
        },
        HTTP_402_CONFLICT: {
            "model": ErrorResponse,
            "description": "Invalid shipment status transition",
        },
        HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Invalid carrier signature",
        },
        HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "Shipment not found",
        },
    },
)
async def handle_shipment_webhook(
    request: Request,
    service: ShipmentsServiceDep,
    signature: Annotated[str | None, Header(alias="X-Webhook-Signature")] = None,
) -> ShipmentWebhookResponse:
    return await service.handle_webhook(request, signature)


@router.get(
    "",
    response_model=ShipmentListResponse,
    status_code=HTTP_200_OK,
    summary="List shipments visible to the current account",
    responses={
        HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Unauthorized"}
    },
)
async def list_shipments(
    query: Annotated[ShipmentListQuery, Depends()],
    credentials: Credentials,
    service: ShipmentsServiceDep,
) -> ShipmentListResponse:
    return await service.list(_require_token(credentials), query)


@router.patch(
    "/{shipment_id}",
    response_model=UpdateShipmentResponse,
    status_code=HTTP_200_OK,
    summary="Update shipment details (Admin)",
    responses={
        HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Unauthorized"},
        HTTP_402_CONFLICT: {
            "model": ErrorResponse,
            "description": "Tracking number conflict or invalid update",
        },
        HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Admin role required",
        },
        HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "Shipment not found",
        },
    },
)
async def update_shipment(
    shipment_id: int,
    payload: UpdateShipmentRequest,
    credentials: Credentials,
    service: ShipmentsServiceDep,
) -> UpdateShipmentResponse:
    return await service.update(_require_token(credentials), shipment_id, payload)
