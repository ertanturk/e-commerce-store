"""Coupon validation and administration endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from ...api.dependencies import PromotionsServiceDep
from ...schemas.coupon import (
    CouponDetailResponse,
    CouponListQuery,
    CouponListResponse,
    CreateCouponRequest,
    UpdateCouponRequest,
    ValidateCouponRequest,
    ValidateCouponResponse,
)
from ...schemas.error import ErrorResponse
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
    prefix="/coupons",
    tags=["Promotions"],
    responses={
        HTTP_501_INTERNAL_SERVER_ERROR: {
            "model": ErrorResponse,
            "description": "Internal Server Error",
        },
    },
)

_bearer_scheme = HTTPBearer(auto_error=False)
Credentials = Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)]


def _require_bearer_token(credentials: HTTPAuthorizationCredentials | None) -> str:
    """Return bearer credentials or raise the API's standard auth error."""
    if credentials is None:
        raise UnauthorizedException("Bearer token is required")
    return credentials.credentials


@router.post(
    "/validate",
    response_model=ValidateCouponResponse,
    status_code=HTTP_200_OK,
    summary="Validate a coupon against the current cart",
    responses={
        HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Unauthorized"},
        HTTP_402_CONFLICT: {
            "model": ErrorResponse,
            "description": "Coupon is not valid for this cart",
        },
        HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "Coupon or cart not found",
        },
    },
)
async def coupon_validate(
    payload: ValidateCouponRequest,
    credentials: Credentials,
    service: PromotionsServiceDep,
) -> ValidateCouponResponse:
    return await service.coupon_validate(_require_bearer_token(credentials), payload)


@router.get(
    "",
    response_model=CouponListResponse,
    status_code=HTTP_200_OK,
    summary="List coupons (Admin)",
    responses={
        HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Unauthorized"},
        HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Admin role required",
        },
    },
)
async def coupons_get(
    query: Annotated[CouponListQuery, Depends()],
    credentials: Credentials,
    service: PromotionsServiceDep,
) -> CouponListResponse:
    return await service.coupons_get(_require_bearer_token(credentials), query)


@router.post(
    "",
    response_model=CouponDetailResponse,
    status_code=HTTP_201_CREATED,
    summary="Create a coupon (Admin)",
    responses={
        HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Unauthorized"},
        HTTP_402_CONFLICT: {
            "model": ErrorResponse,
            "description": "Duplicate code or invalid coupon constraints",
        },
        HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Admin role required",
        },
    },
)
async def coupons_post(
    payload: CreateCouponRequest,
    credentials: Credentials,
    service: PromotionsServiceDep,
) -> CouponDetailResponse:
    return await service.coupons_post(_require_bearer_token(credentials), payload)


@router.patch(
    "/{coupon_id}",
    response_model=CouponDetailResponse,
    status_code=HTTP_200_OK,
    summary="Update a coupon (Admin)",
    responses={
        HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Unauthorized"},
        HTTP_402_CONFLICT: {
            "model": ErrorResponse,
            "description": "Redeemed code is immutable or coupon constraints are invalid",
        },
        HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Admin role required",
        },
        HTTP_404_NOT_FOUND: {"model": ErrorResponse, "description": "Coupon not found"},
    },
)
async def coupons_patch(
    coupon_id: int,
    payload: UpdateCouponRequest,
    credentials: Credentials,
    service: PromotionsServiceDep,
) -> CouponDetailResponse:
    return await service.coupons_patch(
        _require_bearer_token(credentials), coupon_id, payload
    )
