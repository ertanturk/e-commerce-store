import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.api.dependencies import get_accounts_service, get_authentication_service
from src.config.settings import get_website_settings
from src.main import app


@pytest.fixture(autouse=True)
def clear_website_settings_cache():
    get_website_settings.cache_clear()
    yield
    get_website_settings.cache_clear()


@pytest.fixture
def registration_services():
    authentication = SimpleNamespace(register=AsyncMock())
    accounts = SimpleNamespace(me_verifications_confirm_post=AsyncMock())
    previous_auth = app.dependency_overrides.get(get_authentication_service)
    previous_accounts = app.dependency_overrides.get(get_accounts_service)
    app.dependency_overrides[get_authentication_service] = lambda: authentication
    app.dependency_overrides[get_accounts_service] = lambda: accounts
    try:
        yield authentication, accounts
    finally:
        if previous_auth is None:
            app.dependency_overrides.pop(get_authentication_service, None)
        else:
            app.dependency_overrides[get_authentication_service] = previous_auth
        if previous_accounts is None:
            app.dependency_overrides.pop(get_accounts_service, None)
        else:
            app.dependency_overrides[get_accounts_service] = previous_accounts


def _csrf(html: str) -> str:
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match is not None
    return match.group(1)


@pytest.mark.asyncio
async def test_login_page_preserves_only_local_return_paths(client):
    local = await client.get("/web/auth/login?next_path=%2Faccount%2Forders")
    external = await client.get(
        "/web/auth/login?next_path=https%3A%2F%2Fattacker.example"
    )

    assert 'value="/account/orders"' in local.text
    assert 'value="/"' in external.text


@pytest.mark.asyncio
async def test_registration_stores_signed_ids_and_never_exposes_codes(
    client, registration_services, monkeypatch
):
    authentication, _ = registration_services
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.delenv("PUBLIC_SITE_URL", raising=False)
    authentication.register.return_value = SimpleNamespace(
        email_verification_id=101,
        phone_verification_id=202,
        verification_expires_at=datetime.now(UTC) + timedelta(minutes=10),
        message="Verification codes sent",
    )
    page = await client.get("/web/auth/register")
    csrf = _csrf(page.text)

    response = await client.post(
        "/web/auth/register",
        data={
            "csrf_token": csrf,
            "username": "maker",
            "password": "correct-horse",
            "first_name": "Aylin",
            "middle_name": "",
            "last_name": "Yılmaz",
            "email": "aylin@example.com",
            "calling_code": "90",
            "phone_number": "5551234567",
        },
        headers={"Origin": "http://testserver"},
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/web/auth/verify"
    signed_context = client.cookies.get("registration_context")
    assert signed_context is not None
    assert "101" not in response.headers["location"]
    assert "202" not in response.headers["location"]
    assert "correct-horse" not in response.text
    cookie_header = next(
        value
        for value in response.headers.get_list("set-cookie")
        if value.startswith("registration_context=")
    )
    assert "HttpOnly" in cookie_header
    assert "SameSite=lax" in cookie_header
    payload = authentication.register.await_args.args[0]
    assert payload.username == "maker"
    assert payload.calling_code == "90"


@pytest.mark.asyncio
async def test_duplicate_registration_does_not_start_verification(
    client, registration_services, monkeypatch
):
    from src.utils.exceptions.exceptions import ConflictException

    authentication, _ = registration_services
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("PUBLIC_SITE_URL", "None")
    page = await client.get("/web/auth/register")
    csrf = _csrf(page.text)
    authentication.register.side_effect = ConflictException("duplicate identifier")

    response = await client.post(
        "/web/auth/register",
        data={
            "csrf_token": csrf,
            "username": "maker",
            "password": "correct-horse",
            "first_name": "Aylin",
            "last_name": "Yılmaz",
            "email": "aylin@example.com",
            "calling_code": "90",
            "phone_number": "5551234567",
        },
        headers={"Origin": "http://testserver"},
    )

    assert response.status_code == 422
    assert "kayıt tamamlanamadı" in response.text
    assert "/web/auth/verify" not in response.headers.get("location", "")
    assert client.cookies.get("registration_context") is None


@pytest.mark.asyncio
async def test_notification_provider_failure_does_not_start_verification(
    client, registration_services, monkeypatch
):
    from fastapi import HTTPException

    authentication, _ = registration_services
    monkeypatch.setenv("APP_ENV", "development")
    csrf = _csrf((await client.get("/web/auth/register")).text)
    authentication.register.side_effect = HTTPException(
        status_code=502, detail="private provider response"
    )

    response = await client.post(
        "/web/auth/register",
        data={
            "csrf_token": csrf,
            "username": "maker",
            "password": "correct-horse",
            "first_name": "Aylin",
            "last_name": "Yılmaz",
            "email": "aylin@example.com",
            "calling_code": "90",
            "phone_number": "5551234567",
        },
        headers={"Origin": "http://testserver"},
    )

    assert response.status_code == 503
    assert "bildirimleri şu anda gönderilemedi" in response.text
    assert "private provider response" not in response.text
    assert "correct-horse" not in response.text
    assert client.cookies.get("registration_context") is None


@pytest.mark.asyncio
async def test_duplicate_and_invalid_code_responses_do_not_disclose_account_state(
    client, registration_services, monkeypatch
):
    from src.utils.exceptions.exceptions import (
        ConflictException,
        ForbiddenException,
        NotFoundException,
    )

    authentication, accounts = registration_services
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("PUBLIC_SITE_URL", "None")
    csrf = _csrf((await client.get("/web/auth/register")).text)
    authentication.register.side_effect = ConflictException("duplicate")
    await client.post(
        "/web/auth/register",
        data={
            "csrf_token": csrf,
            "username": "maker",
            "password": "correct-horse",
            "first_name": "Aylin",
            "last_name": "Yılmaz",
            "email": "aylin@example.com",
            "calling_code": "90",
            "phone_number": "5551234567",
        },
        headers={"Origin": "http://testserver"},
    )
    accounts.me_verifications_confirm_post.side_effect = NotFoundException("missing")
    duplicate_code = await client.post(
        "/web/auth/verify",
        data={"csrf_token": csrf, "channel": "Email", "code": "123456"},
        headers={"Origin": "http://testserver"},
    )

    authentication.register.side_effect = None
    authentication.register.return_value = SimpleNamespace(
        email_verification_id=11,
        phone_verification_id=22,
        verification_expires_at=datetime.now(UTC) + timedelta(minutes=10),
    )
    csrf = _csrf((await client.get("/web/auth/register")).text)
    await client.post(
        "/web/auth/register",
        data={
            "csrf_token": csrf,
            "username": "maker2",
            "password": "correct-horse",
            "first_name": "Aylin",
            "last_name": "Yılmaz",
            "email": "new@example.com",
            "calling_code": "90",
            "phone_number": "5557654321",
        },
        headers={"Origin": "http://testserver"},
    )
    accounts.me_verifications_confirm_post.side_effect = ForbiddenException("wrong")
    invalid_code = await client.post(
        "/web/auth/verify",
        data={"csrf_token": csrf, "channel": "Email", "code": "123456"},
        headers={"Origin": "http://testserver"},
    )

    expected_message = (
        "Kod doğrulanamadı veya doğrulama oturumunun süresi dolmuş olabilir."
    )
    assert duplicate_code.status_code == invalid_code.status_code == 400
    assert "Doğrulama oturumu geçersiz veya tamamlanmış" in duplicate_code.text
    assert expected_message in invalid_code.text
    accounts.me_verifications_confirm_post.assert_awaited_once()


@pytest.mark.asyncio
async def test_registration_verification_confirms_both_channels_without_url_codes(
    client, registration_services, monkeypatch
):
    authentication, accounts = registration_services
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.delenv("PUBLIC_SITE_URL", raising=False)
    authentication.register.return_value = SimpleNamespace(
        email_verification_id=11,
        phone_verification_id=22,
        verification_expires_at=datetime.now(UTC) + timedelta(minutes=10),
    )
    register_page = await client.get("/web/auth/register")
    csrf = _csrf(register_page.text)
    await client.post(
        "/web/auth/register",
        data={
            "csrf_token": csrf,
            "username": "maker",
            "password": "correct-horse",
            "first_name": "Aylin",
            "last_name": "Yılmaz",
            "email": "aylin@example.com",
            "calling_code": "90",
            "phone_number": "5551234567",
        },
        headers={"Origin": "http://testserver"},
    )

    email_response = await client.post(
        "/web/auth/verify",
        data={"csrf_token": csrf, "channel": "Email", "code": "123456"},
        headers={"Origin": "http://testserver"},
    )
    assert email_response.status_code == 303
    assert email_response.headers["location"] == "/web/auth/verify"
    first_payload = accounts.me_verifications_confirm_post.await_args.args[1]
    assert first_payload.verification_id == 11
    assert first_payload.registration_email_verification_id == 11
    assert first_payload.registration_phone_verification_id == 22
    assert "123456" not in email_response.headers["location"]

    phone_response = await client.post(
        "/web/auth/verify",
        data={"csrf_token": csrf, "channel": "Phone", "code": "654321"},
        headers={"Origin": "http://testserver"},
    )
    assert phone_response.status_code == 303
    assert phone_response.headers["location"] == "/web/auth/login?verified=true"
    assert client.cookies.get("registration_context") is None
    second_payload = accounts.me_verifications_confirm_post.await_args.args[1]
    assert second_payload.verification_id == 22
    assert second_payload.registration_email_verification_id == 11
    assert second_payload.registration_phone_verification_id == 22
    assert accounts.me_verifications_confirm_post.await_count == 2


@pytest.mark.asyncio
async def test_registration_rejects_bad_csrf_and_preserves_safe_values(
    client, registration_services, monkeypatch
):
    authentication, _ = registration_services
    monkeypatch.delenv("PUBLIC_SITE_URL", raising=False)
    await client.get("/web/auth/register")

    response = await client.post(
        "/web/auth/register",
        data={
            "csrf_token": "invalid",
            "username": "maker",
            "first_name": "Aylin",
            "email": "aylin@example.test",
        },
        headers={"Origin": "http://testserver"},
    )

    assert response.status_code == 403
    assert "aylin@example.test" in response.text
    assert 'value="invalid"' not in response.text
    authentication.register.assert_not_awaited()
