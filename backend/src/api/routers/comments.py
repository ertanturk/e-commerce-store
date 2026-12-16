"""Public review reads and authenticated review management routes."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from ...api.dependencies import ReviewsServiceDep
from ...schemas.comment import (
    CommentDetailResponse,
    CommentListQuery,
    CommentListResponse,
    CreateCommentRequest,
    UpdateCommentRequest,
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

router = APIRouter(
    prefix="/comments",
    tags=["Reviews"],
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


def _optional_token(credentials: HTTPAuthorizationCredentials | None) -> str | None:
    return credentials.credentials if credentials else None


def _require_token(credentials: HTTPAuthorizationCredentials | None) -> str:
    token = _optional_token(credentials)
    if token is None:
        raise UnauthorizedException("Bearer token is required")
    return token


@router.get(
    "",
    response_model=CommentListResponse,
    status_code=HTTP_200_OK,
    summary="List approved reviews (Admin may inspect moderation queues)",
    responses={
        HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "Invalid bearer token",
        },
        HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Admin role required for unapproved reviews",
        },
    },
)
async def list_comments(
    query: Annotated[CommentListQuery, Depends()],
    credentials: Credentials,
    service: ReviewsServiceDep,
    session_token: SessionToken = None,
) -> CommentListResponse:
    return await service.list(query, _optional_token(credentials), session_token)


@router.post(
    "",
    response_model=CommentDetailResponse,
    status_code=HTTP_201_CREATED,
    summary="Submit a review for moderation",
    responses={
        HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Unauthorized"},
        HTTP_402_CONFLICT: {
            "model": ErrorResponse,
            "description": "Review already exists or purchase is ineligible",
        },
        HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "Variant or order item not found",
        },
    },
)
async def create_comment(
    payload: CreateCommentRequest,
    credentials: Credentials,
    service: ReviewsServiceDep,
) -> CommentDetailResponse:
    return await service.create(_require_token(credentials), payload)


@router.patch(
    "/{comment_id}",
    response_model=CommentDetailResponse,
    status_code=HTTP_200_OK,
    summary="Edit a review or moderate it (Admin)",
    responses={
        HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Unauthorized"},
        HTTP_402_CONFLICT: {
            "model": ErrorResponse,
            "description": "Invalid moderation fields or review state conflict",
        },
        HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Not the review author or Admin",
        },
        HTTP_404_NOT_FOUND: {"model": ErrorResponse, "description": "Review not found"},
    },
)
async def update_comment(
    comment_id: int,
    payload: UpdateCommentRequest,
    credentials: Credentials,
    service: ReviewsServiceDep,
) -> CommentDetailResponse:
    return await service.update(_require_token(credentials), comment_id, payload)


@router.delete(
    "/{comment_id}",
    response_model=MessageResponse,
    status_code=HTTP_200_OK,
    summary="Delete a review",
    responses={
        HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Unauthorized"},
        HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Not the review author or Admin",
        },
        HTTP_404_NOT_FOUND: {"model": ErrorResponse, "description": "Review not found"},
    },
)
async def delete_comment(
    comment_id: int,
    credentials: Credentials,
    service: ReviewsServiceDep,
) -> MessageResponse:
    await service.delete(_require_token(credentials), comment_id)
    return MessageResponse(message="Comment deleted")
