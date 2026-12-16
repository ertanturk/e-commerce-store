"""Shopping cart and wishlist endpoints."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from ...api.dependencies import ShoppingServiceDep
from ...schemas.common import MessageResponse
from ...schemas.error import ErrorResponse
from ...schemas.shopping import (
    AddCartItemRequest,
    AddWishlistItemRequest,
    CartItemEnvelope,
    CartResponse,
    UpdateCartItemRequest,
    WishlistItemEnvelope,
    WishlistResponse,
)
from ...utils.exceptions.exceptions import UnauthorizedException
from ...utils.exceptions.status_codes import (
    HTTP_200_OK,
    HTTP_201_CREATED,
    HTTP_401_UNAUTHORIZED,
    HTTP_402_CONFLICT,
    HTTP_404_NOT_FOUND,
    HTTP_501_INTERNAL_SERVER_ERROR,
)

router_cart = APIRouter(
    prefix="/cart",
    tags=["Shopping"],
    responses={
        HTTP_501_INTERNAL_SERVER_ERROR: {
            "model": ErrorResponse,
            "description": "Internal Server Error",
        },
    },
)
router_wishlist = APIRouter(
    prefix="/wishlist",
    tags=["Shopping"],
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


@router_cart.get(
    "",
    response_model=CartResponse,
    status_code=HTTP_200_OK,
    summary="Get the current user's cart",
    responses={
        HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Unauthorized"},
        HTTP_404_NOT_FOUND: {"model": ErrorResponse, "description": "Cart not found"},
    },
)
async def cart_get(
    credentials: Credentials,
    service: ShoppingServiceDep,
) -> CartResponse:
    return await service.cart_get(_require_bearer_token(credentials))


@router_cart.post(
    "/items",
    response_model=CartItemEnvelope,
    status_code=HTTP_201_CREATED,
    summary="Add a product variant to the cart",
    responses={
        HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Unauthorized"},
        HTTP_402_CONFLICT: {
            "model": ErrorResponse,
            "description": "Variant inactive or insufficient stock",
        },
        HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "Variant or cart not found",
        },
    },
)
async def cart_item_post(
    payload: AddCartItemRequest,
    credentials: Credentials,
    service: ShoppingServiceDep,
    session_token: SessionToken = None,
) -> CartItemEnvelope:
    return await service.cart_item_post(
        _require_bearer_token(credentials), payload, session_token
    )


@router_cart.patch(
    "/items/{cart_item_id}",
    response_model=CartItemEnvelope,
    status_code=HTTP_200_OK,
    summary="Update a cart item's quantity",
    responses={
        HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Unauthorized"},
        HTTP_402_CONFLICT: {
            "model": ErrorResponse,
            "description": "Insufficient stock",
        },
        HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "Cart item not found",
        },
    },
)
async def cart_item_patch(
    cart_item_id: int,
    payload: UpdateCartItemRequest,
    credentials: Credentials,
    service: ShoppingServiceDep,
    session_token: SessionToken = None,
) -> CartItemEnvelope:
    return await service.cart_item_patch(
        _require_bearer_token(credentials), cart_item_id, payload, session_token
    )


@router_cart.delete(
    "/items/{cart_item_id}",
    response_model=MessageResponse,
    status_code=HTTP_200_OK,
    summary="Remove an item from the cart",
    responses={
        HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Unauthorized"},
        HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "Cart item not found",
        },
    },
)
async def cart_item_delete(
    cart_item_id: int,
    credentials: Credentials,
    service: ShoppingServiceDep,
    session_token: SessionToken = None,
) -> MessageResponse:
    return await service.cart_item_delete(
        _require_bearer_token(credentials), cart_item_id, session_token
    )


@router_wishlist.get(
    "",
    response_model=WishlistResponse,
    status_code=HTTP_200_OK,
    summary="Get the current user's wishlist",
    responses={
        HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Unauthorized"},
        HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "Wishlist not found",
        },
    },
)
async def wishlist_get(
    credentials: Credentials,
    service: ShoppingServiceDep,
) -> WishlistResponse:
    return await service.wishlist_get(_require_bearer_token(credentials))


@router_wishlist.post(
    "/items",
    response_model=WishlistItemEnvelope,
    status_code=HTTP_201_CREATED,
    summary="Add a product variant to the wishlist",
    responses={
        HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Unauthorized"},
        HTTP_402_CONFLICT: {
            "model": ErrorResponse,
            "description": "Variant already in wishlist",
        },
        HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "Variant or wishlist not found",
        },
    },
)
async def wishlist_item_post(
    payload: AddWishlistItemRequest,
    credentials: Credentials,
    service: ShoppingServiceDep,
    session_token: SessionToken = None,
) -> WishlistItemEnvelope:
    return await service.wishlist_item_post(
        _require_bearer_token(credentials), payload, session_token
    )


@router_wishlist.delete(
    "/items/{wishlist_item_id}",
    response_model=MessageResponse,
    status_code=HTTP_200_OK,
    summary="Remove an item from the wishlist",
    responses={
        HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Unauthorized"},
        HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "Wishlist item not found",
        },
    },
)
async def wishlist_item_delete(
    wishlist_item_id: int,
    credentials: Credentials,
    service: ShoppingServiceDep,
    session_token: SessionToken = None,
) -> MessageResponse:
    return await service.wishlist_item_delete(
        _require_bearer_token(credentials), wishlist_item_id, session_token
    )
