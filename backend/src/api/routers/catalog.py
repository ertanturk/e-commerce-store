"""Category and product catalog endpoints."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from ...api.dependencies import CatalogServiceDep
from ...schemas.catalog import (
    CategoryDetailResponse,
    CategoryListQuery,
    CategoryListResponse,
    CreateCategoryRequest,
    CreateImageRequest,
    CreateProductRequest,
    CreateProductResponse,
    CreateVariantRequest,
    ImageDetailResponse,
    ProductDetailResponse,
    ProductListQuery,
    ProductListResponse,
    UpdateCategoryRequest,
    UpdateProductRequest,
    UpdateProductResponse,
    UpdateVariantRequest,
    VariantDetailResponse,
)
from ...schemas.common import MessageResponse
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

router_categories = APIRouter(
    prefix="/categories",
    tags=["Catalog"],
    responses={
        HTTP_501_INTERNAL_SERVER_ERROR: {
            "model": ErrorResponse,
            "description": "Internal Server Error",
        },
    },
)

router_products = APIRouter(
    prefix="/products",
    tags=["Catalog"],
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


@router_categories.get(
    "",
    response_model=CategoryListResponse,
    status_code=HTTP_200_OK,
    summary="List categories as a hierarchy",
    responses={
        HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Unauthorized"},
        HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Admin role required",
        },
    },
)
async def categories_get(
    query: Annotated[CategoryListQuery, Depends()],
    service: CatalogServiceDep,
    credentials: Credentials,
    session_token: SessionToken = None,
) -> CategoryListResponse:
    token = credentials.credentials if credentials is not None else None
    return await service.categories_get(query, token, session_token)


@router_categories.post(
    "",
    response_model=CategoryDetailResponse,
    status_code=HTTP_201_CREATED,
    summary="Create a category (Admin)",
    responses={
        HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Unauthorized"},
        HTTP_402_CONFLICT: {"model": ErrorResponse, "description": "Duplicate slug"},
        HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Admin role required",
        },
        HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "Parent category not found",
        },
    },
)
async def categories_post(
    payload: CreateCategoryRequest,
    credentials: Credentials,
    service: CatalogServiceDep,
    session_token: SessionToken = None,
) -> CategoryDetailResponse:
    return await service.categories_post(_require_bearer_token(credentials), payload)


@router_categories.patch(
    "/{category_id}",
    response_model=CategoryDetailResponse,
    status_code=HTTP_200_OK,
    summary="Update a category (Admin)",
    responses={
        HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Unauthorized"},
        HTTP_402_CONFLICT: {
            "model": ErrorResponse,
            "description": "Duplicate slug or parent cycle",
        },
        HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Admin role required",
        },
        HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "Category not found",
        },
    },
)
async def categories_patch(
    category_id: int,
    payload: UpdateCategoryRequest,
    credentials: Credentials,
    service: CatalogServiceDep,
    session_token: SessionToken = None,
) -> CategoryDetailResponse:
    return await service.categories_patch(
        _require_bearer_token(credentials), category_id, payload
    )


@router_categories.delete(
    "/{category_id}",
    response_model=MessageResponse,
    status_code=HTTP_200_OK,
    summary="Delete a category (Admin)",
    responses={
        HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Unauthorized"},
        HTTP_402_CONFLICT: {
            "model": ErrorResponse,
            "description": "Category has dependent records",
        },
        HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Admin role required",
        },
        HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "Category not found",
        },
    },
)
async def categories_delete(
    category_id: int,
    credentials: Credentials,
    service: CatalogServiceDep,
    session_token: SessionToken = None,
) -> MessageResponse:
    return await service.categories_delete(
        _require_bearer_token(credentials), category_id
    )


@router_products.get(
    "",
    response_model=ProductListResponse,
    status_code=HTTP_200_OK,
    summary="List products",
    responses={
        HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "Invalid bearer token",
        },
        HTTP_402_CONFLICT: {
            "model": ErrorResponse,
            "description": "min_price cannot exceed max_price",
        },
    },
)
async def products_get(
    query: Annotated[ProductListQuery, Depends()],
    service: CatalogServiceDep,
    credentials: Credentials,
    session_token: SessionToken = None,
) -> ProductListResponse:
    token = credentials.credentials if credentials is not None else None
    return await service.products_get(query, session_token, token)


@router_products.get(
    "/{product_id}",
    response_model=ProductDetailResponse,
    status_code=HTTP_200_OK,
    summary="Get product details",
    responses={
        HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "Invalid bearer token",
        },
        HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "Product not found or inactive",
        },
    },
)
async def products_detail_get(
    product_id: int,
    service: CatalogServiceDep,
    credentials: Credentials,
    session_token: SessionToken = None,
) -> ProductDetailResponse:
    token = credentials.credentials if credentials is not None else None
    return await service.products_detail_get(product_id, session_token, token)


@router_products.post(
    "",
    response_model=CreateProductResponse,
    status_code=HTTP_201_CREATED,
    summary="Create a product with initial variants (Admin)",
    responses={
        HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Unauthorized"},
        HTTP_402_CONFLICT: {
            "model": ErrorResponse,
            "description": "Duplicate slug, SKU, or variant options",
        },
        HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Admin role required",
        },
        HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "Category not found",
        },
    },
)
async def products_post(
    payload: CreateProductRequest,
    credentials: Credentials,
    service: CatalogServiceDep,
    session_token: SessionToken = None,
) -> CreateProductResponse:
    return await service.products_post(_require_bearer_token(credentials), payload)


@router_products.patch(
    "/{product_id}",
    response_model=UpdateProductResponse,
    status_code=HTTP_200_OK,
    summary="Update a product (Admin)",
    responses={
        HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Unauthorized"},
        HTTP_402_CONFLICT: {"model": ErrorResponse, "description": "Duplicate slug"},
        HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Admin role required",
        },
        HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "Product or category not found",
        },
    },
)
async def products_patch(
    product_id: int,
    payload: UpdateProductRequest,
    credentials: Credentials,
    service: CatalogServiceDep,
    session_token: SessionToken = None,
) -> UpdateProductResponse:
    return await service.products_patch(
        _require_bearer_token(credentials), product_id, payload
    )


@router_products.delete(
    "/{product_id}",
    response_model=MessageResponse,
    status_code=HTTP_200_OK,
    summary="Delete a product (Admin)",
    responses={
        HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Unauthorized"},
        HTTP_402_CONFLICT: {
            "model": ErrorResponse,
            "description": "Product has historical orders",
        },
        HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Admin role required",
        },
        HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "Product not found",
        },
    },
)
async def products_delete(
    product_id: int,
    credentials: Credentials,
    service: CatalogServiceDep,
    session_token: SessionToken = None,
) -> MessageResponse:
    return await service.products_delete(_require_bearer_token(credentials), product_id)


@router_products.post(
    "/{product_id}/variants",
    response_model=VariantDetailResponse,
    status_code=HTTP_201_CREATED,
    summary="Add a product variant (Admin)",
    responses={
        HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Unauthorized"},
        HTTP_402_CONFLICT: {
            "model": ErrorResponse,
            "description": "Duplicate SKU or product options",
        },
        HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Admin role required",
        },
        HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "Product not found",
        },
    },
)
async def variants_post(
    product_id: int,
    payload: CreateVariantRequest,
    credentials: Credentials,
    service: CatalogServiceDep,
    session_token: SessionToken = None,
) -> VariantDetailResponse:
    return await service.variants_post(
        _require_bearer_token(credentials), product_id, payload
    )


@router_products.patch(
    "/{product_id}/variants/{variant_id}",
    response_model=VariantDetailResponse,
    status_code=HTTP_200_OK,
    summary="Update a product variant (Admin)",
    responses={
        HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Unauthorized"},
        HTTP_402_CONFLICT: {
            "model": ErrorResponse,
            "description": "Variant constraint or uniqueness violation",
        },
        HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Admin role required",
        },
        HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "Variant not found",
        },
    },
)
async def variants_patch(
    product_id: int,
    variant_id: int,
    payload: UpdateVariantRequest,
    credentials: Credentials,
    service: CatalogServiceDep,
    session_token: SessionToken = None,
) -> VariantDetailResponse:
    return await service.variants_patch(
        _require_bearer_token(credentials), product_id, variant_id, payload
    )


@router_products.delete(
    "/{product_id}/variants/{variant_id}",
    response_model=MessageResponse,
    status_code=HTTP_200_OK,
    summary="Delete a product variant (Admin)",
    responses={
        HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Unauthorized"},
        HTTP_402_CONFLICT: {
            "model": ErrorResponse,
            "description": "Last variant or historical orders prevent deletion",
        },
        HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Admin role required",
        },
        HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "Variant not found",
        },
    },
)
async def variants_delete(
    product_id: int,
    variant_id: int,
    credentials: Credentials,
    service: CatalogServiceDep,
    session_token: SessionToken = None,
) -> MessageResponse:
    return await service.variants_delete(
        _require_bearer_token(credentials), product_id, variant_id
    )


@router_products.post(
    "/{product_id}/images",
    response_model=ImageDetailResponse,
    status_code=HTTP_201_CREATED,
    summary="Add a product image (Admin)",
    responses={
        HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Unauthorized"},
        HTTP_402_CONFLICT: {
            "model": ErrorResponse,
            "description": "Variant does not belong to product",
        },
        HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Admin role required",
        },
        HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "Product not found",
        },
    },
)
async def images_post(
    product_id: int,
    payload: CreateImageRequest,
    credentials: Credentials,
    service: CatalogServiceDep,
    session_token: SessionToken = None,
) -> ImageDetailResponse:
    return await service.images_post(
        _require_bearer_token(credentials), product_id, payload
    )


@router_products.delete(
    "/{product_id}/images/{image_id}",
    response_model=MessageResponse,
    status_code=HTTP_200_OK,
    summary="Delete a product image (Admin)",
    responses={
        HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Unauthorized"},
        HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Admin role required",
        },
        HTTP_404_NOT_FOUND: {"model": ErrorResponse, "description": "Image not found"},
    },
)
async def images_delete(
    product_id: int,
    image_id: int,
    credentials: Credentials,
    service: CatalogServiceDep,
    session_token: SessionToken = None,
) -> MessageResponse:
    return await service.images_delete(
        _require_bearer_token(credentials), product_id, image_id
    )
