"""Visitor session and activity-event endpoints."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from ...api.dependencies import TelemetryServiceDep
from ...schemas.error import ErrorResponse
from ...schemas.telemetry import (
    EndSessionResponse,
    EventListQuery,
    EventListResponse,
    RecordEventsRequest,
    RecordEventsResponse,
    SessionListQuery,
    SessionListResponse,
    StartSessionRequest,
    StartSessionResponse,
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
    prefix="/telemetry",
    tags=["Telemetry"],
    responses={
        HTTP_501_INTERNAL_SERVER_ERROR: {
            "model": ErrorResponse,
            "description": "Internal Server Error",
        }
    },
)

_bearer_scheme = HTTPBearer(auto_error=False)
Credentials = Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)]


def _optional_token(credentials: HTTPAuthorizationCredentials | None) -> str | None:
    return credentials.credentials if credentials else None


def _require_token(credentials: HTTPAuthorizationCredentials | None) -> str:
    token = _optional_token(credentials)
    if token is None:
        raise UnauthorizedException("Bearer token is required")
    return token


@router.post(
    "/sessions",
    response_model=StartSessionResponse,
    status_code=HTTP_201_CREATED,
    summary="Start a visitor telemetry session",
    responses={
        HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "Invalid bearer token",
        }
    },
)
async def start_session(
    payload: StartSessionRequest,
    request: Request,
    service: TelemetryServiceDep,
    credentials: Credentials,
) -> StartSessionResponse:
    client_ip = request.client.host if request.client else None
    return await service.start_session(
        payload,
        raw_token=_optional_token(credentials),
        ip_address=client_ip,
        user_agent=request.headers.get("user-agent"),
    )


@router.post(
    "/events",
    response_model=RecordEventsResponse,
    status_code=HTTP_201_CREATED,
    summary="Record a batch of visitor events",
    responses={
        HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "Invalid bearer token",
        },
        HTTP_402_CONFLICT: {
            "model": ErrorResponse,
            "description": "Session ownership conflict",
        },
        HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Session belongs to another account",
        },
        HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "Active session not found",
        },
    },
)
async def record_events(
    payload: RecordEventsRequest,
    service: TelemetryServiceDep,
    session_token: Annotated[UUID, Header(alias="X-Session-Token")],
    credentials: Credentials,
) -> RecordEventsResponse:
    return await service.record_events(
        session_token, payload, _optional_token(credentials)
    )


@router.post(
    "/sessions/{session_token}/end",
    response_model=EndSessionResponse,
    status_code=HTTP_200_OK,
    summary="End a telemetry session",
    responses={
        HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "Bearer token required for an account-linked session",
        },
        HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Session belongs to another account",
        },
        HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "Active session not found",
        },
    },
)
async def end_session(
    session_token: UUID,
    service: TelemetryServiceDep,
    credentials: Credentials,
) -> EndSessionResponse:
    return await service.end_session(session_token, _optional_token(credentials))


@router.get(
    "/sessions",
    response_model=SessionListResponse,
    status_code=HTTP_200_OK,
    summary="List telemetry sessions (Admin)",
    responses={
        HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Unauthorized"},
        HTTP_402_CONFLICT: {
            "model": ErrorResponse,
            "description": "date_from must be earlier than or equal to date_to",
        },
        HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Admin role required",
        },
    },
)
async def list_sessions(
    query: Annotated[SessionListQuery, Depends()],
    credentials: Credentials,
    service: TelemetryServiceDep,
) -> SessionListResponse:
    return await service.list_sessions(_require_token(credentials), query)


@router.get(
    "/events",
    response_model=EventListResponse,
    status_code=HTTP_200_OK,
    summary="List telemetry events (Admin)",
    responses={
        HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Unauthorized"},
        HTTP_402_CONFLICT: {
            "model": ErrorResponse,
            "description": "date_from must be earlier than or equal to date_to",
        },
        HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Admin role required",
        },
    },
)
async def list_events(
    query: Annotated[EventListQuery, Depends()],
    credentials: Credentials,
    service: TelemetryServiceDep,
) -> EventListResponse:
    return await service.list_events(_require_token(credentials), query)
