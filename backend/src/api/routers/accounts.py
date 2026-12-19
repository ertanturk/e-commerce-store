from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from ...api.dependencies import AccountsServiceDep
from ...schemas.account import (
    AccountListQuery,
    AccountListResponse,
    AddressDetailResponse,
    AddressListResponse,
    ConfirmVerificationRequest,
    ConfirmVerificationResponse,
    CreateAddressRequest,
    CreatePhoneRequest,
    CreateVerificationRequest,
    CreateVerificationResponse,
    DeleteProfileResponse,
    EArchiveDetailResponse,
    PhoneResponse,
    ProfileResponse,
    UpdateAccountStatusRequest,
    UpdateAccountStatusResponse,
    UpdateAddressRequest,
    UpdatePhoneRequest,
    UpdateProfileRequest,
    UpdateProfileResponse,
    UpsertEArchiveRequest,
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
    prefix="/accounts",
    tags=["Accounts"],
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


def _require_bearer_token(
    credentials: HTTPAuthorizationCredentials | None,
) -> str:
    """Return bearer credentials or raise the API's standard auth error."""
    if credentials is None:
        raise UnauthorizedException("Bearer token is required")
    return credentials.credentials


@router.get(
    "/me",
    response_model=ProfileResponse,
    status_code=HTTP_200_OK,
    summary="Get the current user's profile",
    responses={
        HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "Unauthorized",
        },
    },
)
async def me_get(
    credentials: Credentials,
    service: AccountsServiceDep,
    session_token: SessionToken = None,
) -> ProfileResponse:
    return await service.me_get(_require_bearer_token(credentials), session_token)


@router.patch(
    "/me",
    response_model=UpdateProfileResponse,
    status_code=HTTP_200_OK,
    summary="Update the current user's profile",
    responses={
        HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "Unauthorized",
        },
        HTTP_402_CONFLICT: {
            "model": ErrorResponse,
            "description": "Email conflict or unverified email",
        },
        HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Current password does not match",
        },
        HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "Account not found",
        },
    },
)
async def me_patch(
    payload: UpdateProfileRequest,
    credentials: Credentials,
    service: AccountsServiceDep,
    session_token: SessionToken = None,
) -> UpdateProfileResponse:
    return await service.me_patch(_require_bearer_token(credentials), payload)


@router.delete(
    "/me",
    response_model=DeleteProfileResponse,
    status_code=HTTP_200_OK,
    summary="Close the current user's account",
    responses={
        HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "Unauthorized",
        },
        HTTP_402_CONFLICT: {
            "model": ErrorResponse,
            "description": "Cannot close account with active orders in progress",
        },
        HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "Account not found",
        },
    },
)
async def me_delete(
    credentials: Credentials,
    service: AccountsServiceDep,
    session_token: SessionToken = None,
) -> DeleteProfileResponse:
    return await service.me_delete(_require_bearer_token(credentials))


@router.post(
    "/me/deactivate",
    response_model=MessageResponse,
    status_code=HTTP_200_OK,
    summary="Temporarily suspend the current user's account",
    responses={
        HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "Unauthorized",
        },
        HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "Account not found",
        },
    },
)
async def me_deactivate(
    credentials: Credentials,
    service: AccountsServiceDep,
) -> MessageResponse:
    return await service.me_deactivate(_require_bearer_token(credentials))


@router.post(
    "/me/phones",
    response_model=PhoneResponse,
    status_code=HTTP_201_CREATED,
    summary="Add a phone number to the current user's account",
    responses={
        HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "Unauthorized",
        },
        HTTP_402_CONFLICT: {
            "model": ErrorResponse,
            "description": "Phone number already registered",
        },
    },
)
async def me_phone_post(
    payload: CreatePhoneRequest,
    credentials: Credentials,
    service: AccountsServiceDep,
    session_token: SessionToken = None,
) -> PhoneResponse:
    return await service.me_phone_post(_require_bearer_token(credentials), payload)


@router.patch(
    "/me/phones/{phone_id}",
    response_model=PhoneResponse,
    status_code=HTTP_200_OK,
    summary="Set the primary phone number",
    responses={
        HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "Unauthorized",
        },
        HTTP_402_CONFLICT: {
            "model": ErrorResponse,
            "description": "Phone number cannot be made primary",
        },
        HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "Phone number not found",
        },
    },
)
async def me_phone_patch(
    phone_id: int,
    payload: UpdatePhoneRequest,
    credentials: Credentials,
    service: AccountsServiceDep,
    session_token: SessionToken = None,
) -> PhoneResponse:
    return await service.me_phone_patch(
        _require_bearer_token(credentials), phone_id, payload
    )


@router.delete(
    "/me/phones/{phone_id}",
    response_model=MessageResponse,
    status_code=HTTP_200_OK,
    summary="Remove a phone number from the current user's account",
    responses={
        HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "Unauthorized",
        },
        HTTP_402_CONFLICT: {
            "model": ErrorResponse,
            "description": "Cannot delete the primary phone while secondary phones exist",
        },
        HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "Phone number not found",
        },
    },
)
async def me_phone_delete(
    phone_id: int,
    credentials: Credentials,
    service: AccountsServiceDep,
    session_token: SessionToken = None,
) -> MessageResponse:
    return await service.me_phone_delete(_require_bearer_token(credentials), phone_id)


@router.get(
    "/me/addresses",
    response_model=AddressListResponse,
    status_code=HTTP_200_OK,
    summary="List the current user's addresses",
    responses={
        HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "Unauthorized",
        },
    },
)
async def me_addresses_get(
    credentials: Credentials,
    service: AccountsServiceDep,
    session_token: SessionToken = None,
) -> AddressListResponse:
    return await service.me_addresses_get(_require_bearer_token(credentials))


@router.post(
    "/me/addresses",
    response_model=AddressDetailResponse,
    status_code=HTTP_201_CREATED,
    summary="Add an address to the current user's account",
    responses={
        HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "Unauthorized",
        },
        HTTP_402_CONFLICT: {
            "model": ErrorResponse,
            "description": "Address data conflicts with account constraints",
        },
    },
)
async def me_addresses_post(
    payload: CreateAddressRequest,
    credentials: Credentials,
    service: AccountsServiceDep,
    session_token: SessionToken = None,
) -> AddressDetailResponse:
    return await service.me_addresses_post(_require_bearer_token(credentials), payload)


@router.patch(
    "/me/addresses/{address_id}",
    response_model=AddressDetailResponse,
    status_code=HTTP_200_OK,
    summary="Update an address on the current user's account",
    responses={
        HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "Unauthorized",
        },
        HTTP_402_CONFLICT: {
            "model": ErrorResponse,
            "description": "Address data conflicts with account constraints",
        },
        HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "Address not found",
        },
    },
)
async def me_addresses_patch(
    address_id: int,
    payload: UpdateAddressRequest,
    credentials: Credentials,
    service: AccountsServiceDep,
    session_token: SessionToken = None,
) -> AddressDetailResponse:
    return await service.me_addresses_patch(
        _require_bearer_token(credentials), address_id, payload
    )


@router.delete(
    "/me/addresses/{address_id}",
    response_model=MessageResponse,
    status_code=HTTP_200_OK,
    summary="Delete an address from the current user's account",
    responses={
        HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "Unauthorized",
        },
        HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "Address not found",
        },
    },
)
async def me_addresses_delete(
    address_id: int,
    credentials: Credentials,
    service: AccountsServiceDep,
    session_token: SessionToken = None,
) -> MessageResponse:
    return await service.me_addresses_delete(
        _require_bearer_token(credentials), address_id
    )


@router.get(
    "/me/earchive",
    response_model=EArchiveDetailResponse,
    status_code=HTTP_200_OK,
    summary="Get the current user's billing profile",
    responses={
        HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "Unauthorized",
        },
    },
)
async def me_earchive_get(
    credentials: Credentials,
    service: AccountsServiceDep,
    session_token: SessionToken = None,
) -> EArchiveDetailResponse:
    return await service.me_earchive_get(_require_bearer_token(credentials))


@router.put(
    "/me/earchive",
    response_model=EArchiveDetailResponse,
    status_code=HTTP_200_OK,
    summary="Create or update the current user's billing profile",
    responses={
        HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "Unauthorized",
        },
        HTTP_402_CONFLICT: {
            "model": ErrorResponse,
            "description": "Invalid fields for the selected customer type",
        },
    },
)
async def me_earchive_put(
    payload: UpsertEArchiveRequest,
    credentials: Credentials,
    service: AccountsServiceDep,
    session_token: SessionToken = None,
) -> EArchiveDetailResponse:
    return await service.me_earchive_put(_require_bearer_token(credentials), payload)


@router.post(
    "/me/verifications",
    response_model=CreateVerificationResponse,
    status_code=HTTP_201_CREATED,
    summary="Send a verification code to a contact method",
    responses={
        HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "Unauthorized",
        },
    },
)
async def me_verifications_post(
    payload: CreateVerificationRequest,
    credentials: Credentials,
    service: AccountsServiceDep,
    session_token: SessionToken = None,
) -> CreateVerificationResponse:
    return await service.me_verifications_post(
        _require_bearer_token(credentials), payload
    )


@router.post(
    "/me/verifications/confirm",
    response_model=ConfirmVerificationResponse,
    status_code=HTTP_200_OK,
    summary="Confirm a contact verification code",
    description=(
        "Bearer authentication is optional for the original registration pair. "
        "Without a bearer token, provide both registration verification IDs."
    ),
    openapi_extra={"security": [{"HTTPBearer": []}, {}]},
    responses={
        HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "Invalid bearer token or missing registration verification IDs",
        },
        HTTP_402_CONFLICT: {
            "model": ErrorResponse,
            "description": "Verification expired or maximum attempts exceeded",
        },
        HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Invalid verification code",
        },
        HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "Verification record not found",
        },
    },
)
async def me_verifications_confirm_post(
    payload: ConfirmVerificationRequest,
    request: Request,
    credentials: Credentials,
    service: AccountsServiceDep,
    session_token: SessionToken = None,
) -> ConfirmVerificationResponse:
    if request.headers.get("authorization") is not None and credentials is None:
        raise UnauthorizedException("Bearer token is required")
    return await service.me_verifications_confirm_post(
        credentials.credentials if credentials is not None else None, payload
    )


@router.get(
    "",
    response_model=AccountListResponse,
    status_code=HTTP_200_OK,
    summary="List accounts (Admin)",
    responses={
        HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "Unauthorized",
        },
        HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Admin role required",
        },
    },
)
async def accounts_get(
    query: Annotated[AccountListQuery, Depends()],
    credentials: Credentials,
    service: AccountsServiceDep,
    session_token: SessionToken = None,
) -> AccountListResponse:
    return await service.accounts_get(_require_bearer_token(credentials), query)


@router.patch(
    "/{person_id}/status",
    response_model=UpdateAccountStatusResponse,
    status_code=HTTP_200_OK,
    summary="Update an account's status (Admin)",
    responses={
        HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "Unauthorized",
        },
        HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Admin role required",
        },
        HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "Account not found",
        },
    },
)
async def accounts_status_patch(
    person_id: int,
    payload: UpdateAccountStatusRequest,
    credentials: Credentials,
    service: AccountsServiceDep,
    session_token: SessionToken = None,
) -> UpdateAccountStatusResponse:
    return await service.accounts_status_patch(
        _require_bearer_token(credentials), person_id, payload
    )
