from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from ...schemas.auth import (
    LoginRequest,
    LoginResponse,
    LogoutResponse,
    RegisterRequest,
    RegisterResponse,
)
from ...schemas.error import ErrorResponse
from ...utils.exceptions.exceptions import UnauthorizedException
from ...utils.exceptions.status_codes import (
    HTTP_200_OK,
    HTTP_201_CREATED,
    HTTP_401_UNAUTHORIZED,
    HTTP_402_CONFLICT,
    HTTP_403_FORBIDDEN,
    HTTP_501_INTERNAL_SERVER_ERROR,
)
from ..dependencies import AuthenticationServiceDep

router = APIRouter(
    prefix="/auth",
    tags=["Authentication"],
    responses={
        HTTP_501_INTERNAL_SERVER_ERROR: {
            "model": ErrorResponse,
            "description": "Internal Server Error",
        },
    },
)

_bearer_scheme = HTTPBearer(auto_error=False)


@router.post(
    "/register",
    response_model=RegisterResponse,
    status_code=HTTP_201_CREATED,
    summary="Register a new customer account",
    responses={
        HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "User is already registered",
        },
        HTTP_402_CONFLICT: {
            "model": ErrorResponse,
            "description": "User Conflict has occurred",
        },
    },
)
async def register(
    payload: RegisterRequest,
    authentication_service: AuthenticationServiceDep,
    session_token: Annotated[UUID | None, Header(alias="X-Session-Token")] = None,
) -> RegisterResponse:
    """Register an account and send verification codes to both contacts."""
    return await authentication_service.register(payload, session_token)


@router.post(
    "/login",
    response_model=LoginResponse,
    status_code=HTTP_200_OK,
    summary="Authenticate user and issue bearer token",
    responses={
        HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "Invalid credentials",
        },
        HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Required contact verification incomplete",
        },
    },
)
async def login(
    payload: LoginRequest,
    request: Request,
    authentication_service: AuthenticationServiceDep,
    session_token: Annotated[UUID | None, Header(alias="X-Session-Token")] = None,
) -> LoginResponse:
    """Authenticate a verified user and return an access token."""
    ip_address = request.client.host if request.client is not None else None
    return await authentication_service.login(payload, ip_address, session_token)


@router.post(
    "/logout",
    response_model=LogoutResponse,
    status_code=HTTP_200_OK,
    summary="Revoke current bearer token",
    responses={
        HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "Invalid, expired, or already revoked token",
        },
    },
)
async def logout(
    authentication_service: AuthenticationServiceDep,
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)
    ],
    session_token: Annotated[UUID | None, Header(alias="X-Session-Token")] = None,
) -> LogoutResponse:
    """Revoke the bearer token and close its optional telemetry session."""
    if credentials is None or not credentials.credentials.strip():
        raise UnauthorizedException(detail="Missing bearer token")
    if credentials.scheme.casefold() != "bearer":
        raise UnauthorizedException(detail="Invalid authorization scheme")
    return await authentication_service.logout(credentials.credentials, session_token)
