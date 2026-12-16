"""Authenticated order checkout and order-history routes."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from ...api.dependencies import OrdersServiceDep
from ...schemas.error import ErrorResponse
from ...schemas.order import (
    CheckoutRequest,
    CheckoutResponse,
    OrderDetailResponse,
    OrderListQuery,
    OrderListResponse,
    OrderStatusResponse,
    UpdateOrderStatusRequest,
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
    prefix="/orders",
    tags=["Orders"],
    responses={
        HTTP_501_INTERNAL_SERVER_ERROR: {
            "model": ErrorResponse,
            "description": "Internal Server Error",
        }
    },
)

_bearer_scheme = HTTPBearer(auto_error=False)
Credentials = Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)]
SessionToken = Annotated[UUID | None, Header(alias="X-Session-Token")]


def _require_token(credentials: HTTPAuthorizationCredentials | None) -> str:
    if credentials is None:
        raise UnauthorizedException("Bearer token is required")
    return credentials.credentials


@router.post(
    "/checkout",
    response_model=CheckoutResponse,
    status_code=HTTP_201_CREATED,
    summary="Create an order from the current user's cart",
    responses={
        HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Unauthorized"},
        HTTP_402_CONFLICT: {
            "model": ErrorResponse,
            "description": "Checkout requirements not satisfied",
        },
        HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "Shipping address not found",
        },
    },
)
async def checkout(
    payload: CheckoutRequest,
    credentials: Credentials,
    service: OrdersServiceDep,
    session_token: SessionToken = None,
) -> CheckoutResponse:
    return await service.checkout(_require_token(credentials), payload, session_token)


@router.get(
    "",
    response_model=OrderListResponse,
    status_code=HTTP_200_OK,
    summary="List the current user's orders (Admin may list all)",
    responses={
        HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Unauthorized"},
        HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Customer cannot list another person's orders",
        },
    },
)
async def list_orders(
    query: Annotated[OrderListQuery, Depends()],
    credentials: Credentials,
    service: OrdersServiceDep,
) -> OrderListResponse:
    return await service.list(_require_token(credentials), query)


@router.get(
    "/{order_id}",
    response_model=OrderDetailResponse,
    status_code=HTTP_200_OK,
    summary="Get an order and its related records",
    responses={
        HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Unauthorized"},
        HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Order belongs to another account",
        },
        HTTP_404_NOT_FOUND: {"model": ErrorResponse, "description": "Order not found"},
    },
)
async def get_order(
    order_id: int,
    credentials: Credentials,
    service: OrdersServiceDep,
) -> OrderDetailResponse:
    return await service.get(_require_token(credentials), order_id)


@router.post(
    "/{order_id}/cancel",
    response_model=OrderStatusResponse,
    status_code=HTTP_200_OK,
    summary="Cancel an eligible order",
    responses={
        HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Unauthorized"},
        HTTP_402_CONFLICT: {
            "model": ErrorResponse,
            "description": "Order cannot be cancelled",
        },
        HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Order belongs to another account",
        },
        HTTP_404_NOT_FOUND: {"model": ErrorResponse, "description": "Order not found"},
    },
)
async def cancel_order(
    order_id: int,
    credentials: Credentials,
    service: OrdersServiceDep,
) -> OrderStatusResponse:
    return await service.cancel(_require_token(credentials), order_id)


@router.patch(
    "/{order_id}/status",
    response_model=OrderStatusResponse,
    status_code=HTTP_200_OK,
    summary="Update an order status (Admin)",
    responses={
        HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Unauthorized"},
        HTTP_402_CONFLICT: {
            "model": ErrorResponse,
            "description": "Invalid order status transition",
        },
        HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Admin role required",
        },
        HTTP_404_NOT_FOUND: {"model": ErrorResponse, "description": "Order not found"},
    },
)
async def update_order_status(
    order_id: int,
    payload: UpdateOrderStatusRequest,
    credentials: Credentials,
    service: OrdersServiceDep,
) -> OrderStatusResponse:
    return await service.update_status(_require_token(credentials), order_id, payload)
