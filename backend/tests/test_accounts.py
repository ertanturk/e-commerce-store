from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest
import pytest_asyncio
from sqlalchemy import select

from src.api.dependencies import get_accounts_service
from src.api.services import accounts as accounts_module
from src.api.services.accounts import AccountsService
from src.database.models.main.main_model import Base, Person, Verification
from src.main import app
from src.schemas.account import (
    AccountListQuery,
    ConfirmVerificationRequest,
    CreateAddressRequest,
    CreatePhoneRequest,
    CreateVerificationRequest,
    UpdateAccountStatusRequest,
    UpdateAddressRequest,
    UpdatePhoneRequest,
    UpdateProfileRequest,
    UpsertEArchiveRequest,
)
from src.utils.exceptions.exceptions import (
    ConflictException,
    ForbiddenException,
    InternalServerException,
    NotFoundException,
    UnauthorizedException,
)

TOKEN = "account-test-token"
PERSON_ID = 17
NOW = datetime(2025, 1, 2, 3, 4, 5, tzinfo=UTC)


def _person(
    person_id: int = PERSON_ID,
    *,
    role: str = "Customer",
    status: str = "Active",
    email: str = "customer@example.com",
    first_name: str = "Avery",
    password_hash: str = "stored-hash",
) -> SimpleNamespace:
    return SimpleNamespace(
        person_id=person_id,
        role=role,
        username=f"customer-{person_id}",
        password_hash=password_hash,
        first_name=first_name,
        middle_name=None,
        last_name="Customer",
        email=email,
        status=status,
        created_at=NOW,
        updated_at=None,
    )


def _service(db_session: object) -> AccountsService:
    return AccountsService(
        db_session,  # type: ignore[arg-type]
        db_session,  # type: ignore[arg-type]
        SimpleNamespace(
            verify_password=Mock(return_value=True),
            hash_password=Mock(return_value="new-hash"),
        ),  # type: ignore[arg-type]
        SimpleNamespace(  # type: ignore[arg-type]
            generate_otp=Mock(return_value="123456"),
            hash_otp=Mock(return_value="hashed-otp"),
            verify_otp=Mock(return_value=True),
        ),
        SimpleNamespace(hash_token=lambda token: f"hashed:{token}"),  # type: ignore[arg-type]
    )


def _authenticate(
    monkeypatch: pytest.MonkeyPatch,
    people: dict[str, object] | object,
) -> None:
    async def resolve_token(
        _session: object, token_hash: str
    ) -> tuple[None, object] | None:
        if isinstance(people, dict):
            person = people.get(token_hash.removeprefix("hashed:"))
        else:
            person = people
        return None if person is None else (None, person)

    monkeypatch.setattr(accounts_module, "get_valid_token_by_hash", resolve_token)


def _mock_transaction(
    monkeypatch: pytest.MonkeyPatch, service: AccountsService
) -> None:
    monkeypatch.setattr(service.main_database, "commit", AsyncMock(), raising=False)
    monkeypatch.setattr(service.main_database, "rollback", AsyncMock(), raising=False)
    monkeypatch.setattr(service.main_database, "refresh", AsyncMock(), raising=False)


# Router dependency overrides deliberately keep these tests at the HTTP boundary;
# the service behavior is exercised separately below.
class _RouterService:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[object, ...]]] = []
        self.results: dict[str, object] = {}
        self.errors: dict[str, Exception] = {}

    def __getattr__(self, method_name: str):
        async def invoke(*args: object) -> object:
            self.calls.append((method_name, args))
            if method_name in self.errors:
                raise self.errors[method_name]
            return self.results[method_name]

        return invoke


@pytest_asyncio.fixture
async def accounts_http_client(client):
    previous = app.dependency_overrides.get(get_accounts_service)
    service = _RouterService()

    async def override_accounts_service() -> _RouterService:
        return service

    app.dependency_overrides[get_accounts_service] = override_accounts_service
    try:
        yield client, service
    finally:
        if previous is None:
            app.dependency_overrides.pop(get_accounts_service, None)
        else:
            app.dependency_overrides[get_accounts_service] = previous


@pytest.mark.parametrize(
    ("method", "path", "payload", "expected_status", "service_method", "result"),
    [
        (
            "GET",
            "/api/v1/accounts/me",
            None,
            200,
            "me_get",
            {
                "person": {
                    "person_id": 17,
                    "role": "Customer",
                    "username": "customer-17",
                    "first_name": "Avery",
                    "middle_name": None,
                    "last_name": "Customer",
                    "email": "customer@example.com",
                    "status": "Active",
                    "created_at": "2025-01-02T03:04:05Z",
                    "updated_at": None,
                },
                "phones": [],
                "addresses": [],
                "earchive": None,
            },
        ),
        (
            "PATCH",
            "/api/v1/accounts/me",
            {"first_name": "Jordan"},
            200,
            "me_patch",
            {
                "person": {
                    "person_id": 17,
                    "role": "Customer",
                    "username": "customer-17",
                    "first_name": "Jordan",
                    "middle_name": None,
                    "last_name": "Customer",
                    "email": "customer@example.com",
                    "status": "Active",
                    "created_at": "2025-01-02T03:04:05Z",
                    "updated_at": None,
                }
            },
        ),
        (
            "DELETE",
            "/api/v1/accounts/me",
            None,
            200,
            "me_delete",
            {"message": "Account closed successfully"},
        ),
        (
            "POST",
            "/api/v1/accounts/me/deactivate",
            None,
            200,
            "me_deactivate",
            {"message": "Account suspended successfully"},
        ),
        (
            "POST",
            "/api/v1/accounts/me/phones",
            {"calling_code": "90", "phone_number": "5551234567", "is_primary": True},
            201,
            "me_phone_post",
            {
                "phone_number": {
                    "phone_id": 2,
                    "person_id": 17,
                    "calling_code": "90",
                    "phone_number": "5551234567",
                    "is_primary": True,
                }
            },
        ),
        (
            "PATCH",
            "/api/v1/accounts/me/phones/2",
            {"is_primary": True},
            200,
            "me_phone_patch",
            {
                "phone_number": {
                    "phone_id": 2,
                    "person_id": 17,
                    "calling_code": "90",
                    "phone_number": "5551234567",
                    "is_primary": True,
                }
            },
        ),
        (
            "DELETE",
            "/api/v1/accounts/me/phones/2",
            None,
            200,
            "me_phone_delete",
            {"message": "Phone number deleted"},
        ),
        (
            "GET",
            "/api/v1/accounts/me/addresses",
            None,
            200,
            "me_addresses_get",
            {"addresses": []},
        ),
        (
            "POST",
            "/api/v1/accounts/me/addresses",
            {
                "title": "Home",
                "recipient_name": "Avery Customer",
                "recipient_phone": "5551234567",
                "country": "Türkiye",
                "province": "Istanbul",
                "district": "Kadikoy",
                "neighborhood": "Moda",
                "street": "Example St",
                "building_no": "1",
                "zip_code": "34000",
            },
            201,
            "me_addresses_post",
            {
                "address": {
                    "address_id": 3,
                    "person_id": 17,
                    "title": "Home",
                    "recipient_name": "Avery Customer",
                    "recipient_phone": "5551234567",
                    "country": "Türkiye",
                    "province": "Istanbul",
                    "district": "Kadikoy",
                    "neighborhood": "Moda",
                    "street": "Example St",
                    "building_no": "1",
                    "apartment_no": None,
                    "zip_code": "34000",
                    "is_default": True,
                }
            },
        ),
        (
            "PATCH",
            "/api/v1/accounts/me/addresses/3",
            {"title": "Office"},
            200,
            "me_addresses_patch",
            {
                "address": {
                    "address_id": 3,
                    "person_id": 17,
                    "title": "Office",
                    "recipient_name": "Avery Customer",
                    "recipient_phone": "5551234567",
                    "country": "Türkiye",
                    "province": "Istanbul",
                    "district": "Kadikoy",
                    "neighborhood": "Moda",
                    "street": "Example St",
                    "building_no": "1",
                    "apartment_no": None,
                    "zip_code": "34000",
                    "is_default": True,
                }
            },
        ),
        (
            "DELETE",
            "/api/v1/accounts/me/addresses/3",
            None,
            200,
            "me_addresses_delete",
            {"message": "Address deleted"},
        ),
        (
            "GET",
            "/api/v1/accounts/me/earchive",
            None,
            200,
            "me_earchive_get",
            {"earchive": None},
        ),
        (
            "PUT",
            "/api/v1/accounts/me/earchive",
            {"customer_type": "Individual", "tc_no": "12345678901"},
            200,
            "me_earchive_put",
            {
                "earchive": {
                    "earchive_id": 4,
                    "person_id": 17,
                    "customer_type": "Individual",
                    "company_title": None,
                    "tc_no": "12345678901",
                    "tax_office": None,
                    "tax_number": None,
                }
            },
        ),
        (
            "POST",
            "/api/v1/accounts/me/verifications",
            {"type": "Email", "target_value": "customer@example.com"},
            201,
            "me_verifications_post",
            {
                "verification_id": 5,
                "type": "Email",
                "target_value": "customer@example.com",
                "expires_at": "2025-01-02T03:14:05Z",
            },
        ),
        (
            "POST",
            "/api/v1/accounts/me/verifications/confirm",
            {
                "verification_id": 5,
                "code": "123456",
                "registration_email_verification_id": 5,
                "registration_phone_verification_id": 6,
            },
            200,
            "me_verifications_confirm_post",
            {
                "verification_id": 5,
                "type": "Email",
                "target_value": "customer@example.com",
                "verified_at": "2025-01-02T03:04:05Z",
            },
        ),
        (
            "GET",
            "/api/v1/accounts?role=Customer&status=Active&page=2&limit=10&search=avery",
            None,
            200,
            "accounts_get",
            {
                "items": [],
                "pagination": {
                    "page": 2,
                    "limit": 10,
                    "total_items": 0,
                    "total_pages": 0,
                },
            },
        ),
        (
            "PATCH",
            "/api/v1/accounts/17/status",
            {"status": "Inactive"},
            200,
            "accounts_status_patch",
            {
                "person_id": 17,
                "status": "Inactive",
                "updated_at": "2025-01-02T03:04:05Z",
            },
        ),
    ],
)
@pytest.mark.asyncio
async def test_router_routes_forward_bearer_and_validate_responses(
    accounts_http_client,
    method: str,
    path: str,
    payload: dict[str, object] | None,
    expected_status: int,
    service_method: str,
    result: dict[str, object],
) -> None:
    http_client, service = accounts_http_client
    service.results[service_method] = result
    headers = {}
    if service_method != "me_verifications_confirm_post":
        headers["Authorization"] = f"Bearer {TOKEN}"
    if service_method == "me_get":
        headers["X-Session-Token"] = "12345678-1234-5678-1234-567812345678"

    response = await http_client.request(method, path, json=payload, headers=headers)

    assert response.status_code == expected_status
    assert response.json() == result
    assert len(service.calls) == 1
    called_method, args = service.calls[0]
    assert called_method == service_method
    expected_token = (
        None if service_method == "me_verifications_confirm_post" else TOKEN
    )
    assert args[0] == expected_token
    if service_method == "me_get":
        assert args[1] == UUID("12345678-1234-5678-1234-567812345678")


def test_optional_confirmation_authentication_is_documented() -> None:
    operation = app.openapi()["paths"]["/api/v1/accounts/me/verifications/confirm"][
        "post"
    ]
    assert {} in operation["security"]
    assert {"HTTPBearer": []} in operation["security"]


@pytest.mark.asyncio
async def test_router_confirmation_forwards_optional_bearer_token(
    accounts_http_client,
) -> None:
    http_client, service = accounts_http_client
    service.results["me_verifications_confirm_post"] = {
        "verification_id": 5,
        "type": "Email",
        "target_value": "customer@example.com",
        "verified_at": "2025-01-02T03:04:05Z",
    }

    response = await http_client.post(
        "/api/v1/accounts/me/verifications/confirm",
        headers={"Authorization": f"Bearer {TOKEN}"},
        json={"verification_id": 5, "code": "123456"},
    )

    assert response.status_code == 200
    assert service.calls[0][1][0] == TOKEN


@pytest.mark.asyncio
async def test_router_rejects_malformed_optional_confirmation_credentials(
    accounts_http_client,
) -> None:
    http_client, service = accounts_http_client

    response = await http_client.post(
        "/api/v1/accounts/me/verifications/confirm",
        headers={"Authorization": "Basic invalid"},
        json={
            "verification_id": 5,
            "code": "123456",
            "registration_email_verification_id": 5,
            "registration_phone_verification_id": 6,
        },
    )

    assert response.status_code == 401
    assert service.calls == []


@pytest.mark.parametrize(
    ("headers", "expected_status", "expected_detail"),
    [
        ({}, 401, "Bearer token is required"),
        ({"Authorization": "Basic abc"}, 401, "Bearer token is required"),
    ],
)
@pytest.mark.asyncio
async def test_router_rejects_missing_or_non_bearer_auth(
    accounts_http_client,
    headers: dict[str, str],
    expected_status: int,
    expected_detail: str,
) -> None:
    http_client, service = accounts_http_client

    response = await http_client.get("/api/v1/accounts/me", headers=headers)

    assert response.status_code == expected_status
    assert response.json() == {"detail": expected_detail}
    assert service.calls == []


@pytest.mark.parametrize(
    ("method", "path", "payload"),
    [
        (
            "POST",
            "/api/v1/accounts/me/phones",
            {"calling_code": "+90", "phone_number": "5551234567"},
        ),
        (
            "POST",
            "/api/v1/accounts/me/addresses",
            {
                "title": "",
                "recipient_name": "A",
                "recipient_phone": "1",
                "country": "Türkiye",
                "province": "I",
                "district": "D",
                "neighborhood": "N",
                "street": "S",
                "building_no": "1",
                "zip_code": "1",
            },
        ),
        (
            "PUT",
            "/api/v1/accounts/me/earchive",
            {
                "customer_type": "Individual",
                "company_title": "Must not be set",
                "tc_no": "12345678901",
            },
        ),
        (
            "POST",
            "/api/v1/accounts/me/verifications",
            {"type": "Email", "target_value": ""},
        ),
        ("PATCH", "/api/v1/accounts/17/status", {"status": "Unknown"}),
    ],
)
@pytest.mark.asyncio
async def test_router_rejects_invalid_payloads_before_service_call(
    accounts_http_client, method: str, path: str, payload: dict[str, object]
) -> None:
    http_client, service = accounts_http_client

    response = await http_client.request(
        method, path, json=payload, headers={"Authorization": f"Bearer {TOKEN}"}
    )

    assert response.status_code == 422
    assert service.calls == []


@pytest.mark.asyncio
async def test_router_validates_admin_query_bounds(accounts_http_client) -> None:
    http_client, service = accounts_http_client

    response = await http_client.get(
        "/api/v1/accounts?page=0&limit=101",
        headers={"Authorization": f"Bearer {TOKEN}"},
    )

    assert response.status_code == 422
    assert service.calls == []


@pytest.mark.asyncio
async def test_router_serializes_service_domain_errors(accounts_http_client) -> None:
    http_client, service = accounts_http_client
    service.errors["me_patch"] = ConflictException(
        "Email address has not been verified"
    )

    response = await http_client.patch(
        "/api/v1/accounts/me",
        json={"email": "new@example.com"},
        headers={"Authorization": f"Bearer {TOKEN}"},
    )

    assert response.status_code == 409
    assert response.json() == {"detail": "Email address has not been verified"}


@pytest.fixture
def service(db_session) -> AccountsService:
    return _service(db_session)


@pytest.mark.asyncio
async def test_me_get_returns_profile_and_records_optional_telemetry(
    service: AccountsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    person = _person()
    _authenticate(monkeypatch, person)
    phone = SimpleNamespace(
        phone_id=1, calling_code="90", phone_number="5551234567", is_primary=True
    )
    monkeypatch.setattr(
        accounts_module, "list_phone_numbers", AsyncMock(return_value=[phone])
    )
    monkeypatch.setattr(accounts_module, "list_addresses", AsyncMock(return_value=[]))
    monkeypatch.setattr(accounts_module, "get_earchive", AsyncMock(return_value=None))
    record_view = AsyncMock()
    monkeypatch.setattr(service, "_record_profile_view", record_view)
    session_token = UUID("12345678-1234-5678-1234-567812345678")

    result = await service.me_get(TOKEN, session_token)

    assert result.person.person_id == PERSON_ID
    assert result.phones[0].phone_id == 1
    assert result.addresses == []
    assert result.earchive is None
    record_view.assert_awaited_once_with(session_token, PERSON_ID)


@pytest.mark.asyncio
async def test_me_get_wraps_profile_repository_failure(
    service: AccountsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _authenticate(monkeypatch, _person())
    monkeypatch.setattr(
        accounts_module, "list_phone_numbers", AsyncMock(side_effect=RuntimeError("db"))
    )

    with pytest.raises(InternalServerException, match="Failed to load account profile"):
        await service.me_get(TOKEN)


@pytest.mark.asyncio
async def test_me_patch_updates_only_explicit_fields_and_commits(
    service: AccountsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    person = _person()
    _authenticate(monkeypatch, person)
    _mock_transaction(monkeypatch, service)
    updated = _person(first_name="Jordan")
    update = AsyncMock(return_value=updated)
    monkeypatch.setattr(accounts_module, "update_person_profile", update)

    response = await service.me_patch(TOKEN, UpdateProfileRequest(first_name="Jordan"))

    assert response.person.first_name == "Jordan"
    assert update.await_args.args[1] == PERSON_ID
    assert update.await_args.args[2] == {"first_name": "Jordan"}
    service.main_database.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_me_patch_requires_verified_unique_email(
    service: AccountsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    person = _person()
    _authenticate(monkeypatch, person)
    monkeypatch.setattr(
        accounts_module,
        "get_person_by_email",
        AsyncMock(return_value=_person(18, email="new@example.com")),
    )
    monkeypatch.setattr(
        service.main_database, "scalar", AsyncMock(return_value=None), raising=False
    )

    with pytest.raises(ConflictException, match="already in use"):
        await service.me_patch(TOKEN, UpdateProfileRequest(email="new@example.com"))

    monkeypatch.setattr(
        accounts_module, "get_person_by_email", AsyncMock(return_value=None)
    )
    with pytest.raises(ConflictException, match="has not been verified"):
        await service.me_patch(TOKEN, UpdateProfileRequest(email="new@example.com"))


@pytest.mark.asyncio
async def test_me_patch_accepts_verified_email_and_hashes_password(
    service: AccountsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    person = _person()
    _authenticate(monkeypatch, person)
    _mock_transaction(monkeypatch, service)
    monkeypatch.setattr(
        accounts_module, "get_person_by_email", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(
        service.main_database, "scalar", AsyncMock(return_value=42), raising=False
    )
    updated = _person(email="new@example.com", first_name="Avery")
    update = AsyncMock(return_value=updated)
    monkeypatch.setattr(accounts_module, "update_person_profile", update)

    await service.me_patch(
        TOKEN,
        UpdateProfileRequest(
            email="new@example.com", current_password="old", new_password="new-password"
        ),
    )

    changes = update.await_args.args[2]
    assert changes["email"] == "new@example.com"
    assert changes["password_hash"] == "new-hash"
    service.argon2.verify_password.assert_called_once_with("old", "stored-hash")
    service.argon2.hash_password.assert_called_once_with("new-password")


@pytest.mark.asyncio
async def test_me_patch_rejects_wrong_current_password(
    service: AccountsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _authenticate(monkeypatch, _person())
    service.argon2.verify_password.return_value = False

    with pytest.raises(ForbiddenException, match="Current password"):
        await service.me_patch(
            TOKEN, UpdateProfileRequest(current_password="wrong", new_password="new")
        )


@pytest.mark.parametrize(
    "payload",
    [
        {"new_password": "next-password"},
        {"new_password": "   ", "current_password": "old"},
        {"new_password": "x" * 1025, "current_password": "old"},
        {"email": "not-an-email"},
    ],
)
def test_profile_request_rejects_invalid_password_and_email(
    payload: dict[str, str],
) -> None:
    with pytest.raises(ValueError):
        UpdateProfileRequest.model_validate(payload)


@pytest.mark.asyncio
async def test_me_delete_refuses_in_flight_orders(
    service: AccountsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _authenticate(monkeypatch, _person())
    monkeypatch.setattr(
        accounts_module, "account_has_in_flight_orders", AsyncMock(return_value=True)
    )
    close_account = AsyncMock()
    monkeypatch.setattr(accounts_module, "close_person_account", close_account)

    with pytest.raises(ConflictException, match="active orders"):
        await service.me_delete(TOKEN)

    close_account.assert_not_awaited()


@pytest.mark.asyncio
async def test_me_delete_closes_account_when_no_orders_are_in_flight(
    service: AccountsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _authenticate(monkeypatch, _person())
    _mock_transaction(monkeypatch, service)
    monkeypatch.setattr(
        accounts_module, "account_has_in_flight_orders", AsyncMock(return_value=False)
    )
    monkeypatch.setattr(
        accounts_module,
        "close_person_account",
        AsyncMock(return_value=_person(status="Deleted")),
    )

    response = await service.me_delete(TOKEN)

    assert response.message == "Account closed successfully"
    service.main_database.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_me_deactivate_marks_account_inactive_and_commits(
    service: AccountsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _authenticate(monkeypatch, _person())
    _mock_transaction(monkeypatch, service)
    update_status = AsyncMock(return_value=_person(status="Inactive"))
    monkeypatch.setattr(accounts_module, "update_person_status", update_status)

    response = await service.me_deactivate(TOKEN)

    assert response.message == "Account suspended successfully"
    update_status.assert_awaited_once_with(service.main_database, 17, "Inactive")
    service.main_database.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_phone_creation_duplicate_and_primary_selection_rules(
    service: AccountsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _authenticate(monkeypatch, _person())
    _mock_transaction(monkeypatch, service)
    monkeypatch.setattr(
        service.main_database, "scalar", AsyncMock(return_value=9), raising=False
    )

    async def persist_phone(_session: object, phone: object) -> object:
        phone.phone_id = 1
        phone.is_primary = True
        return phone

    create_phone = AsyncMock(side_effect=persist_phone)
    monkeypatch.setattr(accounts_module, "create_phone_number", create_phone)

    with pytest.raises(ConflictException, match="already registered"):
        await service.me_phone_post(
            TOKEN, CreatePhoneRequest(calling_code="90", phone_number="5551234567")
        )
    create_phone.assert_not_awaited()

    monkeypatch.setattr(
        service.main_database, "scalar", AsyncMock(return_value=None), raising=False
    )
    create_phone.side_effect = persist_phone
    result = await service.me_phone_post(
        TOKEN,
        CreatePhoneRequest(
            calling_code="90", phone_number="5551234567", is_primary=True
        ),
    )
    assert result.phone_number.phone_number == "5551234567"
    assert create_phone.await_args.args[1].person_id == PERSON_ID


@pytest.mark.asyncio
async def test_phone_primary_update_and_delete_ownership_errors(
    service: AccountsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _authenticate(monkeypatch, _person())
    _mock_transaction(monkeypatch, service)
    promote = AsyncMock(return_value=None)
    monkeypatch.setattr(accounts_module, "set_primary_phone_number", promote)

    with pytest.raises(ConflictException, match="must select"):
        await service.me_phone_patch(TOKEN, 4, UpdatePhoneRequest(is_primary=False))
    with pytest.raises(NotFoundException, match="Phone number not found"):
        await service.me_phone_patch(TOKEN, 4, UpdatePhoneRequest(is_primary=True))

    monkeypatch.setattr(
        service.main_database, "scalar", AsyncMock(return_value=None), raising=False
    )
    with pytest.raises(NotFoundException, match="Phone number not found"):
        await service.me_phone_delete(TOKEN, 4)


@pytest.mark.asyncio
async def test_primary_phone_cannot_be_deleted_while_another_phone_exists(
    service: AccountsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _authenticate(monkeypatch, _person())
    _mock_transaction(monkeypatch, service)
    monkeypatch.setattr(
        service.main_database,
        "scalar",
        AsyncMock(return_value=SimpleNamespace(phone_id=1)),
        raising=False,
    )
    monkeypatch.setattr(
        accounts_module, "delete_phone_number", AsyncMock(return_value=False)
    )

    with pytest.raises(ConflictException, match="Promote another"):
        await service.me_phone_delete(TOKEN, 1)

    service.main_database.rollback.assert_awaited_once()


@pytest.mark.asyncio
async def test_address_create_update_and_delete_use_account_ownership(
    service: AccountsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _authenticate(monkeypatch, _person())
    _mock_transaction(monkeypatch, service)

    async def create_address(_session: object, address: object) -> object:
        address.address_id = 3
        address.is_default = True
        return address

    create = AsyncMock(side_effect=create_address)
    monkeypatch.setattr(accounts_module, "create_address", create)
    payload = CreateAddressRequest(
        title="Home",
        recipient_name="Avery",
        recipient_phone="5551234567",
        country="Türkiye",
        province="Istanbul",
        district="Kadikoy",
        neighborhood="Moda",
        street="Example",
        building_no="1",
        zip_code="34000",
    )
    created = await service.me_addresses_post(TOKEN, payload)
    assert created.address.person_id == PERSON_ID
    assert created.address.is_default is True

    update = AsyncMock(return_value=None)
    monkeypatch.setattr(accounts_module, "update_address", update)
    with pytest.raises(NotFoundException, match="Address not found"):
        await service.me_addresses_patch(
            TOKEN, 3, UpdateAddressRequest(is_default=None)
        )
    assert update.await_args.args[3] == {}

    monkeypatch.setattr(
        accounts_module, "delete_address", AsyncMock(return_value=False)
    )
    with pytest.raises(NotFoundException, match="Address not found"):
        await service.me_addresses_delete(TOKEN, 3)


@pytest.mark.asyncio
async def test_earchive_upsert_builds_person_owned_record(
    service: AccountsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _authenticate(monkeypatch, _person())
    _mock_transaction(monkeypatch, service)

    async def persist_earchive(_session: object, earchive: object) -> object:
        earchive.earchive_id = 4
        return earchive

    save = AsyncMock(side_effect=persist_earchive)
    monkeypatch.setattr(accounts_module, "upsert_earchive", save)

    result = await service.me_earchive_put(
        TOKEN,
        UpsertEArchiveRequest(
            customer_type="Company",
            company_title="Acme",
            tax_office="Kadikoy",
            tax_number="1234567890",
        ),
    )

    assert result.earchive.person_id == PERSON_ID
    assert result.earchive.company_title == "Acme"
    service.main_database.commit.assert_awaited_once()


@pytest.mark.parametrize(
    "payload",
    [
        {"customer_type": "Individual"},
        {"customer_type": "Individual", "tc_no": "123", "company_title": "Acme"},
        {"customer_type": "Company", "company_title": "Acme", "tax_office": "Office"},
        {
            "customer_type": "Company",
            "company_title": "Acme",
            "tax_office": "Office",
            "tax_number": "12345678901",
        },
    ],
)
def test_earchive_customer_type_fields_are_validated(
    payload: dict[str, object],
) -> None:
    with pytest.raises(ValueError):
        UpsertEArchiveRequest.model_validate(payload)


@pytest.mark.asyncio
async def test_verification_send_persists_before_success_and_never_returns_code(
    service: AccountsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _authenticate(monkeypatch, _person())
    _mock_transaction(monkeypatch, service)

    async def persist(_session: object, verification: Verification) -> Verification:
        verification.verification_id = 21
        return verification

    monkeypatch.setattr(accounts_module, "create_verification", persist)
    provider = SimpleNamespace(send_verification_code=AsyncMock())
    monkeypatch.setattr(accounts_module, "get_email_provider", lambda: provider)

    response = await service.me_verifications_post(
        TOKEN,
        CreateVerificationRequest(type="Email", target_value="customer@example.com"),
    )

    assert response.verification_id == 21
    assert response.target_value == "customer@example.com"
    assert "code" not in response.model_dump()
    request = provider.send_verification_code.await_args.args[0]
    assert request.code == "123456"
    assert request.channel == "Email"
    assert response.expires_at > datetime.now(UTC).replace(tzinfo=None) - timedelta(
        minutes=10
    )
    service.main_database.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_verification_send_provider_failure_rolls_back(
    service: AccountsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _authenticate(monkeypatch, _person())
    _mock_transaction(monkeypatch, service)
    monkeypatch.setattr(accounts_module, "create_verification", AsyncMock())
    provider = SimpleNamespace(
        send_verification_code=AsyncMock(side_effect=RuntimeError("provider"))
    )
    monkeypatch.setattr(accounts_module, "get_sms_provider", lambda: provider)

    with pytest.raises(InternalServerException, match="Failed to send verification"):
        await service.me_verifications_post(
            TOKEN, CreateVerificationRequest(type="Phone", target_value="5551234567")
        )

    service.main_database.rollback.assert_awaited_once()
    service.main_database.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_invalid_verification_code_increments_attempt_count(
    service: AccountsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    verification = SimpleNamespace(
        verification_id=21,
        person_id=PERSON_ID,
        type="Email",
        target_value="customer@example.com",
        code_hash="hash",
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
        attempt_count=1,
        verified_at=None,
    )
    _authenticate(monkeypatch, _person())
    _mock_transaction(monkeypatch, service)
    monkeypatch.setattr(
        service.main_database,
        "scalar",
        AsyncMock(return_value=verification),
        raising=False,
    )
    service.otp.verify_otp.return_value = False
    increment = AsyncMock()
    monkeypatch.setattr(accounts_module, "increment_verification_attempts", increment)

    with pytest.raises(ForbiddenException, match="Invalid verification code"):
        await service.me_verifications_confirm_post(
            TOKEN, ConfirmVerificationRequest(verification_id=21, code="000000")
        )

    increment.assert_awaited_once_with(service.main_database, 21)
    service.main_database.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_confirmation_rejects_expired_and_attempt_exhausted_codes(
    service: AccountsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _authenticate(monkeypatch, _person())
    expired = SimpleNamespace(
        verification_id=1,
        verified_at=None,
        expires_at=datetime.now(UTC) - timedelta(seconds=1),
        attempt_count=0,
    )
    monkeypatch.setattr(
        service.main_database, "scalar", AsyncMock(return_value=expired), raising=False
    )
    request = ConfirmVerificationRequest(verification_id=1, code="123456")
    with pytest.raises(ConflictException, match="expired or maximum"):
        await service.me_verifications_confirm_post(TOKEN, request)

    exhausted = SimpleNamespace(
        verification_id=2,
        verified_at=None,
        expires_at=datetime.now(UTC) + timedelta(minutes=1),
        attempt_count=5,
    )
    monkeypatch.setattr(
        service.main_database,
        "scalar",
        AsyncMock(return_value=exhausted),
        raising=False,
    )
    with pytest.raises(ConflictException, match="expired or maximum"):
        await service.me_verifications_confirm_post(
            TOKEN, ConfirmVerificationRequest(verification_id=2, code="123456")
        )


@pytest.mark.asyncio
async def test_confirmation_is_idempotent_for_already_verified_record(
    service: AccountsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    verified_at = datetime.now(UTC)
    verification = SimpleNamespace(
        verification_id=4,
        person_id=PERSON_ID,
        type="Email",
        target_value="customer@example.com",
        expires_at=datetime.now(UTC) - timedelta(days=1),
        attempt_count=5,
        verified_at=verified_at,
    )
    _authenticate(monkeypatch, _person())
    monkeypatch.setattr(
        service.main_database,
        "scalar",
        AsyncMock(return_value=verification),
        raising=False,
    )
    confirm = AsyncMock()
    monkeypatch.setattr(accounts_module, "confirm_verification", confirm)

    result = await service.me_verifications_confirm_post(
        TOKEN, ConfirmVerificationRequest(verification_id=4, code="123456")
    )

    assert result.verified_at == verified_at
    confirm.assert_not_awaited()


@pytest.mark.asyncio
async def test_admin_listing_passes_filters_and_calculates_pages(
    service: AccountsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _authenticate(monkeypatch, _person(role="Admin"))
    listed = AsyncMock(return_value=([_person(20)], 21))
    monkeypatch.setattr(accounts_module, "list_people", listed)
    query = AccountListQuery(
        role="Customer", status="Active", search="ava", page=2, limit=10
    )

    result = await service.accounts_get(TOKEN, query)

    assert result.pagination.total_items == 21
    assert result.pagination.total_pages == 3
    assert result.pagination.page == 2
    assert listed.await_args.kwargs == {
        "role": "Customer",
        "status": "Active",
        "search": "ava",
        "page": 2,
        "limit": 10,
    }


@pytest.mark.asyncio
async def test_admin_operations_require_admin_role_and_status_not_found_rolls_back(
    service: AccountsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _authenticate(monkeypatch, _person(role="Customer"))
    listing = AsyncMock()
    monkeypatch.setattr(accounts_module, "list_people", listing)
    with pytest.raises(ForbiddenException, match="Admin role required"):
        await service.accounts_get(TOKEN, AccountListQuery())
    listing.assert_not_awaited()

    _authenticate(monkeypatch, _person(role="Admin"))
    _mock_transaction(monkeypatch, service)
    monkeypatch.setattr(
        accounts_module, "update_person_status", AsyncMock(return_value=None)
    )
    with pytest.raises(NotFoundException, match="Account not found"):
        await service.accounts_status_patch(
            TOKEN, 999, UpdateAccountStatusRequest(status="Inactive")
        )
    service.main_database.rollback.assert_awaited_once()


@pytest.mark.asyncio
async def test_profile_view_telemetry_links_only_unowned_sessions_and_is_best_effort(
    service: AccountsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    telemetry_session = SimpleNamespace(session_id=8, person_id=None)
    monkeypatch.setattr(
        accounts_module,
        "get_session_by_token",
        AsyncMock(return_value=telemetry_session),
    )
    link = AsyncMock(return_value=telemetry_session)
    event_write = AsyncMock()
    last_seen = AsyncMock()
    monkeypatch.setattr(accounts_module, "link_session_person", link)
    monkeypatch.setattr(accounts_module, "create_events", event_write)
    monkeypatch.setattr(accounts_module, "update_session_last_seen", last_seen)
    _mock_transaction(monkeypatch, service)
    session_token = UUID("12345678-1234-5678-1234-567812345678")

    await service._record_profile_view(session_token, PERSON_ID)

    link.assert_awaited_once_with(service.telemetry_database, 8, PERSON_ID)
    event = event_write.await_args.args[1][0]
    assert event.event_type == "page_view"
    assert event.page_url == "/accounts/me"
    assert event.person_id == PERSON_ID
    last_seen.assert_awaited_once()


@pytest.mark.asyncio
async def test_profile_view_skips_foreign_session_and_swallows_telemetry_errors(
    service: AccountsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    foreign = SimpleNamespace(session_id=8, person_id=999)
    monkeypatch.setattr(
        accounts_module, "get_session_by_token", AsyncMock(return_value=foreign)
    )
    link = AsyncMock()
    events = AsyncMock()
    monkeypatch.setattr(accounts_module, "link_session_person", link)
    monkeypatch.setattr(accounts_module, "create_events", events)
    _mock_transaction(monkeypatch, service)
    session_token = UUID("12345678-1234-5678-1234-567812345678")

    await service._record_profile_view(session_token, PERSON_ID)

    link.assert_not_awaited()
    events.assert_not_awaited()
    service.telemetry_database.rollback.assert_awaited_once()

    monkeypatch.setattr(
        accounts_module,
        "get_session_by_token",
        AsyncMock(side_effect=RuntimeError("telemetry unavailable")),
    )
    service.telemetry_database.rollback.reset_mock()
    await service._record_profile_view(session_token, PERSON_ID)
    service.telemetry_database.rollback.assert_awaited_once()


@pytest.mark.asyncio
async def test_sqlite_profile_updates_persist_under_concurrent_independent_writes(
    sqlite_engine, sqlite_session_factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with sqlite_engine.begin() as connection:
        await connection.run_sync(
            lambda sync_connection: Base.metadata.create_all(
                sync_connection, tables=[Person.__table__]
            )
        )

    people = [
        Person(
            person_id=101,
            role="Customer",
            username="one",
            password_hash="hash",
            first_name="First",
            last_name="User",
            email="one@example.com",
            status="Active",
            created_at=datetime(2025, 1, 1),
        ),
        Person(
            person_id=102,
            role="Customer",
            username="two",
            password_hash="hash",
            first_name="Second",
            last_name="User",
            email="two@example.com",
            status="Active",
            created_at=datetime(2025, 1, 1),
        ),
    ]
    async with sqlite_session_factory() as seed_session:
        seed_session.add_all(people)
        await seed_session.commit()

    _authenticate(
        monkeypatch,
        {
            "write-one": SimpleNamespace(person_id=101),
            "write-two": SimpleNamespace(person_id=102),
        },
    )

    async def update_name(token: str, first_name: str) -> None:
        async with sqlite_session_factory() as session:
            account_service = _service(session)
            await account_service.me_patch(
                token, UpdateProfileRequest(first_name=first_name)
            )

    await asyncio.gather(
        update_name("write-one", "First Updated"),
        update_name("write-two", "Second Updated"),
    )

    async with sqlite_session_factory() as verify_session:
        rows = list(
            (
                await verify_session.scalars(select(Person).order_by(Person.person_id))
            ).all()
        )
    assert [(row.person_id, row.first_name) for row in rows] == [
        (101, "First Updated"),
        (102, "Second Updated"),
    ]


@pytest.mark.asyncio
async def test_phone_primary_update_and_delete_success(
    service: AccountsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _authenticate(monkeypatch, _person())
    _mock_transaction(monkeypatch, service)
    phone = SimpleNamespace(
        phone_id=6,
        person_id=PERSON_ID,
        calling_code="90",
        phone_number="5551234567",
        is_primary=True,
    )
    promote = AsyncMock(return_value=phone)
    monkeypatch.setattr(accounts_module, "set_primary_phone_number", promote)

    promoted = await service.me_phone_patch(
        TOKEN, 6, UpdatePhoneRequest(is_primary=True)
    )

    assert promoted.phone_number.is_primary is True
    promote.assert_awaited_once_with(service.main_database, PERSON_ID, 6)

    monkeypatch.setattr(
        service.main_database, "scalar", AsyncMock(return_value=phone), raising=False
    )
    delete = AsyncMock(return_value=True)
    monkeypatch.setattr(accounts_module, "delete_phone_number", delete)
    deleted = await service.me_phone_delete(TOKEN, 6)
    assert deleted.message == "Phone number deleted"
    delete.assert_awaited_once_with(service.main_database, PERSON_ID, 6)


@pytest.mark.asyncio
async def test_address_update_and_delete_success(
    service: AccountsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _authenticate(monkeypatch, _person())
    _mock_transaction(monkeypatch, service)
    address = SimpleNamespace(
        address_id=3,
        person_id=PERSON_ID,
        title="Office",
        recipient_name="Avery",
        recipient_phone="5551234567",
        country="Türkiye",
        province="Istanbul",
        district="Kadikoy",
        neighborhood="Moda",
        street="Example",
        building_no="1",
        apartment_no=None,
        zip_code="34000",
        is_default=True,
    )
    update = AsyncMock(return_value=address)
    monkeypatch.setattr(accounts_module, "update_address", update)

    response = await service.me_addresses_patch(
        TOKEN, 3, UpdateAddressRequest(title="Office", is_default=None)
    )

    assert response.address.title == "Office"
    assert update.await_args.args[3] == {"title": "Office"}
    monkeypatch.setattr(accounts_module, "delete_address", AsyncMock(return_value=True))
    deleted = await service.me_addresses_delete(TOKEN, 3)
    assert deleted.message == "Address deleted"


@pytest.mark.asyncio
async def test_earchive_get_returns_optional_billing_profile(
    service: AccountsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _authenticate(monkeypatch, _person())
    earchive = SimpleNamespace(
        earchive_id=2,
        person_id=PERSON_ID,
        customer_type="Individual",
        company_title=None,
        tc_no="12345678901",
        tax_office=None,
        tax_number=None,
    )
    lookup = AsyncMock(return_value=earchive)
    monkeypatch.setattr(accounts_module, "get_earchive", lookup)

    result = await service.me_earchive_get(TOKEN)

    assert result.earchive.earchive_id == 2
    lookup.assert_awaited_once_with(service.main_database, PERSON_ID)


@pytest.mark.asyncio
async def test_verification_confirmation_accepts_valid_code(
    service: AccountsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    verification = SimpleNamespace(
        verification_id=21,
        person_id=PERSON_ID,
        type="Email",
        target_value="customer@example.com",
        code_hash="hashed-otp",
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
        attempt_count=0,
        verified_at=None,
    )
    confirmed = SimpleNamespace(
        verification_id=21,
        type="Email",
        target_value="customer@example.com",
        verified_at=datetime.now(UTC),
    )
    _authenticate(monkeypatch, _person())
    _mock_transaction(monkeypatch, service)
    monkeypatch.setattr(
        service.main_database,
        "scalar",
        AsyncMock(return_value=verification),
        raising=False,
    )
    confirm = AsyncMock(return_value=confirmed)
    monkeypatch.setattr(accounts_module, "confirm_verification", confirm)

    result = await service.me_verifications_confirm_post(
        TOKEN, ConfirmVerificationRequest(verification_id=21, code="123456")
    )

    assert result.verification_id == 21
    assert result.verified_at == confirmed.verified_at
    service.otp.verify_otp.assert_called_once_with("123456", "hashed-otp")
    confirm.assert_awaited_once_with(service.main_database, PERSON_ID, 21)
    service.main_database.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_registration_verification_pair_can_confirm_without_bearer(
    service: AccountsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    email_verification = SimpleNamespace(
        verification_id=31,
        person_id=PERSON_ID,
        type="Email",
        target_value="customer@example.com",
        code_hash="email-hash",
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
        attempt_count=0,
        verified_at=None,
    )
    phone_verification = SimpleNamespace(
        verification_id=32,
        person_id=PERSON_ID,
        type="Phone",
        target_value="+905551234567",
        code_hash="phone-hash",
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
        attempt_count=0,
        verified_at=None,
    )
    rows = SimpleNamespace(
        all=Mock(return_value=[email_verification, phone_verification])
    )
    service.main_database.scalars = AsyncMock(side_effect=[rows, rows])
    service.main_database.get = AsyncMock(return_value=_person())
    service.main_database.scalar = AsyncMock(
        return_value=SimpleNamespace(calling_code="90", phone_number="5551234567")
    )
    _mock_transaction(monkeypatch, service)
    confirmed_at = datetime.now(UTC)
    confirmed = SimpleNamespace(
        verification_id=31,
        type="Email",
        target_value="customer@example.com",
        verified_at=confirmed_at,
    )
    confirm = AsyncMock(return_value=confirmed)
    monkeypatch.setattr(accounts_module, "confirm_verification", confirm)

    result = await service.me_verifications_confirm_post(
        None,
        ConfirmVerificationRequest(
            verification_id=31,
            code="123456",
            registration_email_verification_id=31,
            registration_phone_verification_id=32,
        ),
    )

    assert result.verification_id == 31
    confirm.assert_awaited_once_with(service.main_database, PERSON_ID, 31)
    service.main_database.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_unauthenticated_confirmation_requires_registration_pair(
    service: AccountsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    scalars = AsyncMock()
    monkeypatch.setattr(service.main_database, "scalars", scalars)
    with pytest.raises(UnauthorizedException, match="registration verification IDs"):
        await service.me_verifications_confirm_post(
            None, ConfirmVerificationRequest(verification_id=31, code="123456")
        )

    service.main_database.scalars.assert_not_awaited()


@pytest.mark.asyncio
async def test_unauthenticated_confirmation_rejects_mixed_account_pair(
    service: AccountsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    get_person = AsyncMock()
    monkeypatch.setattr(service.main_database, "get", get_person)
    email_verification = SimpleNamespace(
        verification_id=31,
        person_id=PERSON_ID,
        type="Email",
        target_value="customer@example.com",
    )
    phone_verification = SimpleNamespace(
        verification_id=32,
        person_id=PERSON_ID + 1,
        type="Phone",
        target_value="+905551234567",
    )
    service.main_database.scalars = AsyncMock(
        return_value=SimpleNamespace(
            all=Mock(return_value=[email_verification, phone_verification])
        )
    )

    with pytest.raises(NotFoundException, match="Verification record not found"):
        await service.me_verifications_confirm_post(
            None,
            ConfirmVerificationRequest(
                verification_id=31,
                code="123456",
                registration_email_verification_id=31,
                registration_phone_verification_id=32,
            ),
        )

    service.main_database.get.assert_not_awaited()


@pytest.mark.asyncio
async def test_unauthenticated_confirmation_rejects_noninitial_pair(
    service: AccountsService,
) -> None:
    email_verification = SimpleNamespace(
        verification_id=31,
        person_id=PERSON_ID,
        type="Email",
        target_value="customer@example.com",
        verified_at=None,
    )
    phone_verification = SimpleNamespace(
        verification_id=32,
        person_id=PERSON_ID,
        type="Phone",
        target_value="+905551234567",
        verified_at=None,
    )
    initial_email = SimpleNamespace(
        verification_id=11,
        person_id=PERSON_ID,
        type="Email",
        target_value="customer@example.com",
    )
    initial_phone = SimpleNamespace(
        verification_id=12,
        person_id=PERSON_ID,
        type="Phone",
        target_value="+905551234567",
    )
    service.main_database.scalars = AsyncMock(
        side_effect=[
            SimpleNamespace(
                all=Mock(return_value=[email_verification, phone_verification])
            ),
            SimpleNamespace(all=Mock(return_value=[initial_email, initial_phone])),
        ]
    )
    service.main_database.get = AsyncMock(return_value=_person())
    service.main_database.scalar = AsyncMock(
        return_value=SimpleNamespace(calling_code="90", phone_number="5551234567")
    )

    with pytest.raises(NotFoundException, match="Verification record not found"):
        await service.me_verifications_confirm_post(
            None,
            ConfirmVerificationRequest(
                verification_id=31,
                code="123456",
                registration_email_verification_id=31,
                registration_phone_verification_id=32,
            ),
        )

    service.otp.verify_otp.assert_not_called()


@pytest.mark.asyncio
async def test_authenticated_confirmation_rejects_another_users_record(
    service: AccountsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _authenticate(monkeypatch, _person())
    scalars = AsyncMock()
    monkeypatch.setattr(service.main_database, "scalars", scalars)
    service.main_database.scalar = AsyncMock(return_value=None)

    with pytest.raises(NotFoundException, match="Verification record not found"):
        await service.me_verifications_confirm_post(
            TOKEN, ConfirmVerificationRequest(verification_id=31, code="123456")
        )

    service.main_database.scalars.assert_not_awaited()


@pytest.mark.asyncio
async def test_admin_status_update_returns_timestamp_and_commits(
    service: AccountsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    admin = _person(role="Admin")
    _authenticate(monkeypatch, admin)
    _mock_transaction(monkeypatch, service)
    updated = _person(18, status="Inactive")
    updated.updated_at = NOW
    update_status = AsyncMock(return_value=updated)
    monkeypatch.setattr(accounts_module, "update_person_status", update_status)

    result = await service.accounts_status_patch(
        TOKEN, 18, UpdateAccountStatusRequest(status="Inactive")
    )

    assert result.person_id == 18
    assert result.status == "Inactive"
    assert result.updated_at == NOW
    update_status.assert_awaited_once_with(service.main_database, 18, "Inactive")
    service.main_database.refresh.assert_awaited_once_with(
        updated, attribute_names=["updated_at"]
    )
    service.main_database.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_service_rejects_invalid_access_token(
    service: AccountsService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _authenticate(monkeypatch, None)

    with pytest.raises(UnauthorizedException, match="Invalid token"):
        await service.me_addresses_get("invalid-token")
