from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest
from fastapi import status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from src.api.dependencies import get_authentication_service
from src.api.services import authentication as auth_module
from src.api.services.authentication import AuthenticationService
from src.database.models.main.main_model import Base as MainBase
from src.database.models.main.main_model import Person, Token
from src.database.repositories.main.person_repository import revoke_token
from src.main import app
from src.providers.notification.base import VerificationRequest
from src.schemas.account import PersonResponse, PhoneNumberResponse
from src.schemas.auth import (
    LoginRequest,
    LoginResponse,
    LogoutResponse,
    RegisterRequest,
    RegisterResponse,
)
from src.utils.exceptions.exceptions import (
    ConflictException,
    ForbiddenException,
    InternalServerException,
    UnauthorizedException,
)

NOW = datetime.now(UTC).replace(tzinfo=None)
SESSION_TOKEN = UUID("7356577a-7b4c-4f93-8ce8-299dc9924e11")


@pytest.fixture
def auth_service(db_session: AsyncMock) -> AuthenticationService:
    """Create a service with mocked providers and transaction sessions."""
    return AuthenticationService(
        db_session,
        AsyncMock(),
        SimpleNamespace(
            hash_password=Mock(return_value="password-hash"),
            verify_password=Mock(return_value=True),
        ),
        SimpleNamespace(
            generate_otp=Mock(side_effect=["123456", "654321"]),
            hash_otp=Mock(side_effect=lambda code: f"hashed:{code}"),
        ),
        SimpleNamespace(
            create_token=Mock(
                return_value=("raw-token", "token-hash", NOW + timedelta(hours=1))
            ),
            hash_token=Mock(side_effect=lambda token: f"hashed:{token}"),
        ),
    )


@pytest.fixture
def db_session() -> AsyncMock:
    """A lightweight AsyncSession-shaped mock for isolated service tests."""
    session = AsyncMock()
    session.commit = AsyncMock()
    session.rollback = AsyncMock()
    return session


@pytest.fixture
def register_payload() -> RegisterRequest:
    return RegisterRequest(
        username="alice",
        password="correct horse battery staple",
        first_name="Alice",
        middle_name=None,
        last_name="Example",
        email="alice@example.com",
        calling_code="1",
        phone_number="5551234567",
    )


@pytest.fixture
def person() -> Person:
    return Person(
        person_id=17,
        role="Customer",
        username="alice",
        password_hash="password-hash",
        first_name="Alice",
        middle_name=None,
        last_name="Example",
        email="alice@example.com",
        status="Active",
        created_at=NOW,
        updated_at=None,
    )


@pytest.fixture
def auth_service_override():
    """Override only the router's service dependency, restoring app state."""
    previous = app.dependency_overrides.get(get_authentication_service)

    def override(service):
        app.dependency_overrides[get_authentication_service] = lambda: service

    yield override

    if previous is None:
        app.dependency_overrides.pop(get_authentication_service, None)
    else:
        app.dependency_overrides[get_authentication_service] = previous


def _person_response(person_id: int = 17) -> PersonResponse:
    return PersonResponse(
        person_id=person_id,
        role="Customer",
        username="alice",
        first_name="Alice",
        middle_name=None,
        last_name="Example",
        email="alice@example.com",
        status="Active",
        created_at=NOW,
        updated_at=None,
    )


def _register_response() -> RegisterResponse:
    return RegisterResponse(
        person=_person_response(),
        phone_number=PhoneNumberResponse(
            phone_id=31,
            person_id=17,
            calling_code="1",
            phone_number="5551234567",
            is_primary=True,
        ),
        email_verification_id=41,
        phone_verification_id=42,
        verification_expires_at=NOW + timedelta(minutes=10),
    )


def _login_response() -> LoginResponse:
    return LoginResponse(
        person=_person_response(),
        access_token="issued-token",
        expires_at=NOW + timedelta(hours=1),
    )


def _register_body() -> dict[str, object]:
    return {
        "username": "alice",
        "password": "correct horse battery staple",
        "first_name": "Alice",
        "middle_name": None,
        "last_name": "Example",
        "email": "alice@example.com",
        "calling_code": "1",
        "phone_number": "5551234567",
    }


def _login_body() -> dict[str, str]:
    return {"username": "alice", "password": "correct horse battery staple"}


# Registration service


@pytest.mark.asyncio
async def test_register_persists_user_and_sends_both_verification_codes(
    auth_service: AuthenticationService,
    register_payload: RegisterRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(auth_service, "_check_registration_conflicts", AsyncMock())
    monkeypatch.setattr(auth_service, "_record_auth_event", AsyncMock())
    email_provider = SimpleNamespace(send_verification_code=AsyncMock())
    sms_provider = SimpleNamespace(send_verification_code=AsyncMock())
    monkeypatch.setattr(auth_module, "get_email_provider", lambda: email_provider)
    monkeypatch.setattr(auth_module, "get_sms_provider", lambda: sms_provider)

    async def save_person(
        _session, new_person, phone, email_verification, phone_verification
    ):
        new_person.person_id = 17
        new_person.role = "Customer"
        new_person.status = "Active"
        new_person.created_at = NOW
        new_person.updated_at = None
        phone.phone_id = 31
        phone.person_id = 17
        phone.is_primary = True
        email_verification.person_id = 17
        email_verification.verification_id = 41
        phone_verification.person_id = 17
        phone_verification.verification_id = 42

    create_person = AsyncMock(side_effect=save_person)
    monkeypatch.setattr(auth_module, "create_person", create_person)

    registration_started_at = datetime.now(UTC)
    response = await auth_service.register(register_payload, SESSION_TOKEN)

    assert response.person.person_id == 17
    assert response.email_verification_id == 41
    assert response.phone_verification_id == 42
    expires_at = response.verification_expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    assert registration_started_at + timedelta(minutes=10) <= expires_at
    assert expires_at <= datetime.now(UTC) + timedelta(minutes=10)
    assert auth_service.argon2.hash_password.call_args.args == (
        register_payload.password,
    )
    create_person.assert_awaited_once()
    auth_service.main_database.commit.assert_awaited_once()
    auth_service._record_auth_event.assert_awaited_once_with(
        SESSION_TOKEN, 17, event_type="register"
    )
    email_provider.send_verification_code.assert_awaited_once_with(
        VerificationRequest(channel="Email", target="alice@example.com", code="123456")
    )
    sms_provider.send_verification_code.assert_awaited_once_with(
        VerificationRequest(channel="Phone", target="+15551234567", code="654321")
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("conflict", "exception_type"),
    [
        ("email", UnauthorizedException),
        ("username", ConflictException),
        ("phone", ConflictException),
    ],
)
async def test_register_rejects_conflicts_before_hashing(
    auth_service: AuthenticationService,
    register_payload: RegisterRequest,
    monkeypatch: pytest.MonkeyPatch,
    conflict: str,
    exception_type: type[Exception],
) -> None:
    error = exception_type("already in use")
    check = AsyncMock(side_effect=error)
    monkeypatch.setattr(auth_service, "_check_registration_conflicts", check)

    with pytest.raises(exception_type, match="already in use"):
        await auth_service.register(register_payload)

    auth_service.argon2.hash_password.assert_not_called()
    auth_service.main_database.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_register_rolls_back_and_propagates_provider_failure(
    auth_service: AuthenticationService,
    register_payload: RegisterRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(auth_service, "_check_registration_conflicts", AsyncMock())
    monkeypatch.setattr(auth_module, "create_person", AsyncMock())
    monkeypatch.setattr(
        auth_module,
        "get_email_provider",
        lambda: SimpleNamespace(
            send_verification_code=AsyncMock(
                side_effect=RuntimeError("mail unavailable")
            )
        ),
    )
    monkeypatch.setattr(
        auth_module,
        "get_sms_provider",
        lambda: SimpleNamespace(send_verification_code=AsyncMock()),
    )

    with pytest.raises(RuntimeError, match="mail unavailable"):
        await auth_service.register(register_payload)

    auth_service.main_database.rollback.assert_awaited_once()
    auth_service.main_database.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_register_rolls_back_on_integrity_error_and_maps_duplicate(
    auth_service: AuthenticationService,
    register_payload: RegisterRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        auth_service,
        "_check_registration_conflicts",
        AsyncMock(side_effect=[None, ConflictException("duplicate username")]),
    )
    monkeypatch.setattr(
        auth_module,
        "create_person",
        AsyncMock(side_effect=IntegrityError("insert", {}, Exception("duplicate"))),
    )

    with pytest.raises(ConflictException, match="duplicate username"):
        await auth_service.register(register_payload)

    auth_service.main_database.rollback.assert_awaited_once()
    auth_service.main_database.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_register_otp_generation_failure_does_not_write(
    auth_service: AuthenticationService,
    register_payload: RegisterRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(auth_service, "_check_registration_conflicts", AsyncMock())
    auth_service.otp.generate_otp.side_effect = RuntimeError("OTP unavailable")

    with pytest.raises(RuntimeError, match="OTP unavailable"):
        await auth_service.register(register_payload)

    auth_service.main_database.commit.assert_not_awaited()
    auth_service.main_database.rollback.assert_not_awaited()


# Login service


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("found", "person_status", "password_valid"),
    [(False, "Active", False), (True, "Deleted", True), (True, "Active", False)],
    ids=["unknown-user", "deleted-account", "wrong-password"],
)
async def test_login_uses_uniform_invalid_credential_error(
    auth_service: AuthenticationService,
    person: Person,
    monkeypatch: pytest.MonkeyPatch,
    found: bool,
    person_status: str,
    password_valid: bool,
) -> None:
    person.status = person_status
    monkeypatch.setattr(
        auth_module,
        "get_person_by_username",
        AsyncMock(return_value=person if found else None),
    )
    auth_service.argon2.verify_password.return_value = password_valid

    with pytest.raises(UnauthorizedException) as error:
        await auth_service.login(LoginRequest(username="alice", password="wrong"), None)

    assert error.value.status_code == status.HTTP_401_UNAUTHORIZED
    assert error.value.detail == "Invalid username or password"
    auth_service.jwt.create_token.assert_not_called()
    auth_service.main_database.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_login_rejects_unverified_contacts(
    auth_service: AuthenticationService,
    person: Person,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        auth_module, "get_person_by_username", AsyncMock(return_value=person)
    )
    monkeypatch.setattr(
        auth_service, "_get_pending_verification", AsyncMock(return_value=True)
    )
    auth_service.argon2.verify_password.return_value = True

    with pytest.raises(ForbiddenException, match="Verification needs to be completed"):
        await auth_service.login(
            LoginRequest(username="alice", password="secret"), None
        )

    auth_service.jwt.create_token.assert_not_called()
    auth_service.main_database.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_login_success_creates_token_and_records_ip_and_telemetry(
    auth_service: AuthenticationService,
    person: Person,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        auth_module, "get_person_by_username", AsyncMock(return_value=person)
    )
    monkeypatch.setattr(
        auth_service, "_get_pending_verification", AsyncMock(return_value=False)
    )
    monkeypatch.setattr(auth_module, "create_token", AsyncMock())
    record_event = AsyncMock()
    monkeypatch.setattr(auth_service, "_record_auth_event", record_event)
    auth_service.argon2.verify_password.return_value = True

    response = await auth_service.login(
        LoginRequest(username="alice", password="secret"), "203.0.113.9", SESSION_TOKEN
    )

    assert response.access_token == "raw-token"
    assert response.person.person_id == person.person_id
    auth_module.create_token.assert_awaited_once()
    saved_token = auth_module.create_token.await_args.args[1]
    assert saved_token.token_hash == "token-hash"
    assert saved_token.ip_address == "203.0.113.9"
    assert saved_token.person_id == person.person_id
    auth_service.main_database.commit.assert_awaited_once()
    record_event.assert_awaited_once_with(
        SESSION_TOKEN, person.person_id, event_type="login"
    )


@pytest.mark.asyncio
async def test_login_reactivates_inactive_account(
    auth_service: AuthenticationService,
    person: Person,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    person.status = "Inactive"
    monkeypatch.setattr(
        auth_module, "get_person_by_username", AsyncMock(return_value=person)
    )
    monkeypatch.setattr(
        auth_service, "_get_pending_verification", AsyncMock(return_value=False)
    )
    monkeypatch.setattr(auth_module, "update_person_status", AsyncMock())
    monkeypatch.setattr(auth_module, "create_token", AsyncMock())
    monkeypatch.setattr(auth_service, "_record_auth_event", AsyncMock())
    auth_service.argon2.verify_password.return_value = True

    response = await auth_service.login(
        LoginRequest(username="alice", password="secret"), None
    )

    assert response.person.status == "Active"
    auth_module.update_person_status.assert_awaited_once_with(
        auth_service.main_database, person.person_id, "Active"
    )


@pytest.mark.asyncio
async def test_login_maps_reactivation_failure_to_internal_error(
    auth_service: AuthenticationService,
    person: Person,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    person.status = "Inactive"
    monkeypatch.setattr(
        auth_module, "get_person_by_username", AsyncMock(return_value=person)
    )
    monkeypatch.setattr(
        auth_service, "_get_pending_verification", AsyncMock(return_value=False)
    )
    monkeypatch.setattr(
        auth_module,
        "update_person_status",
        AsyncMock(side_effect=RuntimeError("db down")),
    )
    auth_service.argon2.verify_password.return_value = True

    with pytest.raises(InternalServerException, match="Failed to reactivate account"):
        await auth_service.login(
            LoginRequest(username="alice", password="secret"), None
        )

    auth_service.jwt.create_token.assert_not_called()
    auth_service.main_database.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_login_maps_token_persistence_failure(
    auth_service: AuthenticationService,
    person: Person,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        auth_module, "get_person_by_username", AsyncMock(return_value=person)
    )
    monkeypatch.setattr(
        auth_service, "_get_pending_verification", AsyncMock(return_value=False)
    )
    monkeypatch.setattr(
        auth_module, "create_token", AsyncMock(side_effect=RuntimeError("write failed"))
    )
    auth_service.argon2.verify_password.return_value = True

    with pytest.raises(InternalServerException, match="Failed to create token"):
        await auth_service.login(
            LoginRequest(username="alice", password="secret"), None
        )

    auth_service.main_database.commit.assert_not_awaited()


# Logout service


@pytest.mark.asyncio
async def test_logout_rejects_invalid_or_expired_token(
    auth_service: AuthenticationService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        auth_module, "get_valid_token_by_hash", AsyncMock(return_value=None)
    )

    with pytest.raises(UnauthorizedException, match="Invalid token"):
        await auth_service.logout("bad-token")

    auth_module.get_valid_token_by_hash.assert_awaited_once_with(
        auth_service.main_database, "hashed:bad-token"
    )
    auth_service.main_database.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_logout_rolls_back_if_conditional_revoke_loses_race(
    auth_service: AuthenticationService,
    person: Person,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        auth_module,
        "get_valid_token_by_hash",
        AsyncMock(return_value=(Token(), person)),
    )
    monkeypatch.setattr(auth_module, "revoke_token", AsyncMock(return_value=False))

    with pytest.raises(UnauthorizedException, match="Invalid token"):
        await auth_service.logout("raw-token")

    auth_service.main_database.rollback.assert_awaited_once()
    auth_service.main_database.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_logout_maps_revoke_failure_and_rolls_back(
    auth_service: AuthenticationService,
    person: Person,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        auth_module,
        "get_valid_token_by_hash",
        AsyncMock(return_value=(Token(), person)),
    )
    monkeypatch.setattr(
        auth_module, "revoke_token", AsyncMock(side_effect=RuntimeError("write failed"))
    )

    with pytest.raises(InternalServerException, match="Failed to revoke token"):
        await auth_service.logout("raw-token")

    auth_service.main_database.rollback.assert_awaited_once()
    auth_service.main_database.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_logout_success_revokes_token_then_records_telemetry(
    auth_service: AuthenticationService,
    person: Person,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        auth_module,
        "get_valid_token_by_hash",
        AsyncMock(return_value=(Token(), person)),
    )
    monkeypatch.setattr(auth_module, "revoke_token", AsyncMock(return_value=True))
    record_event = AsyncMock()
    monkeypatch.setattr(auth_service, "_record_auth_event", record_event)

    response = await auth_service.logout("raw-token", SESSION_TOKEN)

    assert response == LogoutResponse()
    auth_service.main_database.commit.assert_awaited_once()
    record_event.assert_awaited_once_with(
        SESSION_TOKEN, person.person_id, event_type="logout"
    )


# Best-effort telemetry behavior


@pytest.mark.asyncio
async def test_auth_telemetry_skips_missing_session_and_rolls_back(
    auth_service: AuthenticationService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        auth_module, "get_session_by_token", AsyncMock(return_value=None)
    )

    await auth_service._record_auth_event(SESSION_TOKEN, 17, event_type="login")

    auth_service.telemetry_database.rollback.assert_awaited_once()
    auth_service.telemetry_database.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_auth_telemetry_does_not_write_to_another_persons_session(
    auth_service: AuthenticationService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = SimpleNamespace(session_id=8, person_id=99)
    monkeypatch.setattr(
        auth_module, "get_session_by_token", AsyncMock(return_value=session)
    )
    create_events = AsyncMock()
    monkeypatch.setattr(auth_module, "create_events", create_events)

    await auth_service._record_auth_event(SESSION_TOKEN, 17, event_type="login")

    create_events.assert_not_awaited()
    auth_service.telemetry_database.rollback.assert_awaited_once()
    auth_service.telemetry_database.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_auth_telemetry_links_anonymous_session_and_records_event(
    auth_service: AuthenticationService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = SimpleNamespace(session_id=8, person_id=None)
    monkeypatch.setattr(
        auth_module, "get_session_by_token", AsyncMock(return_value=session)
    )
    monkeypatch.setattr(
        auth_module, "link_session_person", AsyncMock(return_value=session)
    )
    create_events = AsyncMock()
    monkeypatch.setattr(auth_module, "create_events", create_events)
    update_last_seen = AsyncMock()
    monkeypatch.setattr(auth_module, "update_session_last_seen", update_last_seen)

    await auth_service._record_auth_event(SESSION_TOKEN, 17, event_type="login")

    auth_module.link_session_person.assert_awaited_once_with(
        auth_service.telemetry_database, 8, 17
    )
    event = create_events.await_args.args[1][0]
    assert (event.session_id, event.person_id, event.event_type) == (8, 17, "login")
    assert event.page_url == "/auth/login"
    update_last_seen.assert_awaited_once()
    auth_service.telemetry_database.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_auth_telemetry_logout_ends_owned_session(
    auth_service: AuthenticationService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = SimpleNamespace(session_id=8, person_id=17)
    monkeypatch.setattr(
        auth_module, "get_session_by_token", AsyncMock(return_value=session)
    )
    create_events = AsyncMock()
    monkeypatch.setattr(auth_module, "create_events", create_events)
    end_session = AsyncMock()
    monkeypatch.setattr(auth_module, "end_session", end_session)

    await auth_service._record_auth_event(SESSION_TOKEN, 17, event_type="logout")

    assert create_events.await_args.args[1][0].event_type == "logout"
    end_session.assert_awaited_once_with(
        auth_service.telemetry_database, SESSION_TOKEN, person_id=17
    )
    auth_service.telemetry_database.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_auth_telemetry_does_not_link_anonymous_session_on_logout(
    auth_service: AuthenticationService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = SimpleNamespace(session_id=8, person_id=None)
    monkeypatch.setattr(
        auth_module, "get_session_by_token", AsyncMock(return_value=session)
    )
    create_events = AsyncMock()
    monkeypatch.setattr(auth_module, "create_events", create_events)

    await auth_service._record_auth_event(SESSION_TOKEN, 17, event_type="logout")

    create_events.assert_not_awaited()
    auth_service.telemetry_database.rollback.assert_awaited_once()


@pytest.mark.asyncio
async def test_auth_telemetry_failure_is_best_effort(
    auth_service: AuthenticationService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = SimpleNamespace(session_id=8, person_id=17)
    monkeypatch.setattr(
        auth_module, "get_session_by_token", AsyncMock(return_value=session)
    )
    monkeypatch.setattr(
        auth_module,
        "create_events",
        AsyncMock(side_effect=RuntimeError("telemetry down")),
    )

    await auth_service._record_auth_event(SESSION_TOKEN, 17, event_type="login")

    auth_service.telemetry_database.rollback.assert_awaited_once()
    auth_service.telemetry_database.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_auth_telemetry_without_session_token_is_noop(
    auth_service: AuthenticationService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    get_session = AsyncMock()
    monkeypatch.setattr(auth_module, "get_session_by_token", get_session)

    await auth_service._record_auth_event(None, 17, event_type="register")

    get_session.assert_not_awaited()
    auth_service.telemetry_database.commit.assert_not_awaited()
    auth_service.telemetry_database.rollback.assert_not_awaited()


# Router contract: HTTP status, validation, headers, and dependency wiring


@pytest.mark.asyncio
async def test_register_router_success_and_session_header(
    client, auth_service_override
) -> None:
    service = SimpleNamespace(register=AsyncMock(return_value=_register_response()))
    auth_service_override(service)

    response = await client.post(
        "/api/v1/auth/register",
        json=_register_body(),
        headers={"X-Session-Token": str(SESSION_TOKEN)},
    )

    assert response.status_code == status.HTTP_201_CREATED
    assert response.json()["person"]["person_id"] == 17
    service.register.assert_awaited_once()
    assert service.register.await_args.args[1] == SESSION_TOKEN


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        {**_register_body(), "email": "not-an-email"},
        {**_register_body(), "calling_code": "+1"},
        {**_register_body(), "username": ""},
        {**_register_body(), "password": "   "},
    ],
    ids=["invalid-email", "invalid-calling-code", "empty-username", "blank-password"],
)
async def test_register_router_rejects_invalid_body(
    client, auth_service_override, payload
):
    service = SimpleNamespace(register=AsyncMock())
    auth_service_override(service)

    response = await client.post("/api/v1/auth/register", json=payload)

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
    service.register.assert_not_awaited()


@pytest.mark.asyncio
async def test_register_router_rejects_malformed_session_header(
    client, auth_service_override
):
    service = SimpleNamespace(register=AsyncMock())
    auth_service_override(service)

    response = await client.post(
        "/api/v1/auth/register",
        json=_register_body(),
        headers={"X-Session-Token": "bad"},
    )

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
    service.register.assert_not_awaited()


@pytest.mark.asyncio
async def test_login_router_success_passes_ip_and_session_header(
    client, auth_service_override
) -> None:
    service = SimpleNamespace(login=AsyncMock(return_value=_login_response()))
    auth_service_override(service)

    response = await client.post(
        "/api/v1/auth/login",
        json=_login_body(),
        headers={"X-Session-Token": str(SESSION_TOKEN)},
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["access_token"] == "issued-token"
    service.login.assert_awaited_once()
    assert service.login.await_args.args[1] == "127.0.0.1"
    assert service.login.await_args.args[2] == SESSION_TOKEN


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [{"username": "alice"}, {"username": "", "password": "secret"}],
    ids=["missing-password", "empty-username"],
)
async def test_login_router_rejects_invalid_body(
    client, auth_service_override, payload
):
    service = SimpleNamespace(login=AsyncMock())
    auth_service_override(service)

    response = await client.post("/api/v1/auth/login", json=payload)

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
    service.login.assert_not_awaited()


@pytest.mark.asyncio
async def test_login_router_rejects_malformed_session_header(
    client, auth_service_override
):
    service = SimpleNamespace(login=AsyncMock())
    auth_service_override(service)

    response = await client.post(
        "/api/v1/auth/login", json=_login_body(), headers={"X-Session-Token": "bad"}
    )

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
    service.login.assert_not_awaited()


@pytest.mark.asyncio
async def test_logout_router_requires_bearer_token(client, auth_service_override):
    service = SimpleNamespace(logout=AsyncMock())
    auth_service_override(service)

    response = await client.post("/api/v1/auth/logout")

    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    assert response.json()["detail"] == "Missing bearer token"
    service.logout.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "authorization", ["Basic abc", "Bearer   "], ids=["basic", "blank"]
)
async def test_logout_router_rejects_missing_or_non_bearer_credentials(
    client, auth_service_override, authorization
):
    service = SimpleNamespace(logout=AsyncMock())
    auth_service_override(service)

    response = await client.post(
        "/api/v1/auth/logout", headers={"Authorization": authorization}
    )

    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    service.logout.assert_not_awaited()


@pytest.mark.asyncio
async def test_logout_router_success_passes_bearer_and_session_token(
    client, auth_service_override
) -> None:
    service = SimpleNamespace(logout=AsyncMock(return_value=LogoutResponse()))
    auth_service_override(service)

    response = await client.post(
        "/api/v1/auth/logout",
        headers={
            "Authorization": "Bearer access-token",
            "X-Session-Token": str(SESSION_TOKEN),
        },
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.json() == {"message": "Logged out successfully"}
    service.logout.assert_awaited_once_with("access-token", SESSION_TOKEN)


@pytest.mark.asyncio
async def test_logout_router_rejects_malformed_session_header(
    client, auth_service_override
):
    service = SimpleNamespace(logout=AsyncMock())
    auth_service_override(service)

    response = await client.post(
        "/api/v1/auth/logout",
        headers={"Authorization": "Bearer access-token", "X-Session-Token": "bad"},
    )

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
    service.logout.assert_not_awaited()


# SQLite-backed token persistence and conditional write behavior


async def _create_sqlite_auth_tables(sqlite_engine) -> None:
    """Create the ORM person table and SQLite-compatible token table."""
    async with sqlite_engine.begin() as connection:
        await connection.run_sync(
            lambda sync_connection: MainBase.metadata.create_all(
                sync_connection, tables=[Person.__table__]
            )
        )
        await connection.exec_driver_sql(
            """
            CREATE TABLE Token (
                token_id INTEGER PRIMARY KEY AUTOINCREMENT,
                person_id BIGINT NOT NULL,
                token_hash VARCHAR(255) NOT NULL UNIQUE,
                created_at DATETIME NOT NULL DEFAULT (SYSUTCDATETIME()),
                expires_at DATETIME NOT NULL,
                revoked_at DATETIME NULL,
                ip_address VARCHAR(45) NULL
            )
            """
        )


@pytest.mark.asyncio
async def test_login_logout_persist_token_and_revoke_it(
    sqlite_engine, sqlite_session_factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise persistence on SQLite; this does not model SQL Server locking."""
    await _create_sqlite_auth_tables(sqlite_engine)

    async with sqlite_session_factory() as session:
        session.add(
            Person(
                person_id=17,
                role="Customer",
                username="alice",
                password_hash="password-hash",
                first_name="Alice",
                middle_name=None,
                last_name="Example",
                email="alice@example.com",
                status="Active",
                created_at=NOW,
            )
        )
        await session.commit()

        service = AuthenticationService(
            session,
            AsyncMock(),
            SimpleNamespace(verify_password=Mock(return_value=True)),
            SimpleNamespace(),
            SimpleNamespace(
                create_token=Mock(
                    return_value=(
                        "raw-token",
                        "persisted-hash",
                        NOW + timedelta(hours=1),
                    )
                ),
                hash_token=Mock(return_value="persisted-hash"),
            ),
        )
        monkeypatch.setattr(
            service, "_get_pending_verification", AsyncMock(return_value=False)
        )
        monkeypatch.setattr(service, "_record_auth_event", AsyncMock())

        result = await service.login(
            LoginRequest(username="alice", password="secret"), "192.0.2.4"
        )
        assert result.access_token == "raw-token"
        persisted = await session.scalar(
            select(Token).where(Token.token_hash == "persisted-hash")
        )
        assert persisted is not None
        assert persisted.ip_address == "192.0.2.4"
        assert persisted.revoked_at is None

        await service.logout("raw-token")
        await session.refresh(persisted)
        assert persisted.revoked_at is not None
        with pytest.raises(UnauthorizedException, match="Invalid token"):
            await service.logout("raw-token")


@pytest.mark.asyncio
async def test_concurrent_conditional_token_revocation_only_succeeds_once(
    sqlite_engine, sqlite_session_factory
) -> None:
    """SQLite checks the conditional UPDATE outcome, not SQL Server lock behavior."""
    await _create_sqlite_auth_tables(sqlite_engine)

    async with sqlite_session_factory() as setup_session:
        setup_session.add(
            Person(
                person_id=23,
                role="Customer",
                username="bob",
                password_hash="hash",
                first_name="Bob",
                middle_name=None,
                last_name="Example",
                email="bob@example.com",
                status="Active",
                created_at=NOW,
            )
        )
        setup_session.add(
            Token(
                person_id=23,
                token_hash="shared-token-hash",
                expires_at=NOW + timedelta(hours=1),
                ip_address=None,
            )
        )
        await setup_session.commit()

    async def revoke_in_own_session() -> bool:
        async with sqlite_session_factory() as session:
            result = await revoke_token(session, "shared-token-hash")
            await session.commit()
            return result

    results = await asyncio.gather(revoke_in_own_session(), revoke_in_own_session())

    assert sorted(results) == [False, True]
