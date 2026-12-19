import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.api.dependencies import get_authentication_service
from src.config.settings import get_website_settings
from src.main import app


@pytest.fixture(autouse=True)
def clear_website_settings_cache():
    get_website_settings.cache_clear()
    yield
    get_website_settings.cache_clear()


@pytest.fixture
def authentication_service():
    service = SimpleNamespace(
        login=AsyncMock(), logout=AsyncMock(), register=AsyncMock()
    )
    previous = app.dependency_overrides.get(get_authentication_service)
    app.dependency_overrides[get_authentication_service] = lambda: service
    try:
        yield service
    finally:
        if previous is None:
            app.dependency_overrides.pop(get_authentication_service, None)
        else:
            app.dependency_overrides[get_authentication_service] = previous


def _csrf_from_form(html: str) -> str:
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match is not None
    return match.group(1)


def _csrf_cookie_from_headers(headers: list[str], name: str) -> str:
    match = next(
        re.search(rf"{re.escape(name)}=([^;]+)", header)
        for header in headers
        if re.search(rf"{re.escape(name)}=([^;]+)", header)
    )
    assert match is not None
    return match.group(1)


@pytest.mark.asyncio
async def test_login_confirms_account_suspension_and_reactivation_behavior(client):
    response = await client.get("/web/auth/login?suspended=1")

    assert response.status_code == 200
    rendered = " ".join(response.text.split())
    assert "Hesabınız geçici olarak askıya alındı" in rendered
    assert "Yeniden giriş yaptığınızda hesabınız tekrar etkinleşir" in rendered


@pytest.mark.asyncio
async def test_website_login_sets_http_only_cookie_without_exposing_token(
    client, authentication_service, monkeypatch
):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.delenv("PUBLIC_SITE_URL", raising=False)
    authentication_service.login.return_value = SimpleNamespace(
        access_token="browser-secret-token",
        expires_at=datetime.now(UTC) + timedelta(minutes=12),
    )
    login_page = await client.get("/web/auth/login")
    csrf_token = _csrf_from_form(login_page.text)

    response = await client.post(
        "/web/auth/login",
        data={
            "username": "maker",
            "password": "correct-horse",
            "csrf_token": csrf_token,
            "next_path": "/creations",
        },
        headers={"Origin": "http://testserver"},
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/creations"
    assert "browser-secret-token" not in response.text
    cookies = response.headers.get_list("set-cookie")
    access_cookie = next(
        cookie for cookie in cookies if cookie.startswith("access_token=")
    )
    assert "HttpOnly" in access_cookie
    assert "SameSite=lax" in access_cookie
    assert "Path=/" in access_cookie
    assert "Domain=" not in access_cookie
    assert "Max-Age=" in access_cookie
    authentication_service.login.assert_awaited_once()


@pytest.mark.asyncio
async def test_website_login_rejects_invalid_csrf_and_cross_origin(
    client, authentication_service, monkeypatch
):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.delenv("PUBLIC_SITE_URL", raising=False)
    login_page = await client.get("/web/auth/login")
    csrf_token = _csrf_from_form(login_page.text)

    bad_token = await client.post(
        "/web/auth/login",
        data={"username": "maker", "password": "secret", "csrf_token": "bad"},
        headers={"Origin": "http://testserver"},
    )
    bad_origin = await client.post(
        "/web/auth/login",
        data={"username": "maker", "password": "secret", "csrf_token": csrf_token},
        headers={"Origin": "https://attacker.example"},
    )

    assert bad_token.status_code == 403
    assert bad_origin.status_code == 403
    authentication_service.login.assert_not_awaited()


@pytest.mark.asyncio
async def test_production_login_uses_host_cookie_and_rejects_external_return_path(
    client, authentication_service, monkeypatch
):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("PUBLIC_SITE_URL", "https://shop.example")
    authentication_service.login.return_value = SimpleNamespace(
        access_token="production-secret-token",
        expires_at=datetime.now(UTC) + timedelta(minutes=10),
    )
    login_page = await client.get("/web/auth/login")
    csrf_token = _csrf_from_form(login_page.text)
    csrf_cookie = _csrf_cookie_from_headers(
        login_page.headers.get_list("set-cookie"), "__Host-csrf_token"
    )

    response = await client.post(
        "/web/auth/login",
        data={
            "username": "maker",
            "password": "secret",
            "csrf_token": csrf_token,
            "next_path": "https://attacker.example",
        },
        headers={
            "Origin": "https://shop.example",
            "Cookie": f"__Host-csrf_token={csrf_cookie}",
        },
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/"
    access_cookie = next(
        cookie
        for cookie in response.headers.get_list("set-cookie")
        if cookie.startswith("__Host-access_token=")
    )
    assert "Secure" in access_cookie
    assert "HttpOnly" in access_cookie
    assert "SameSite=lax" in access_cookie
    assert "Path=/" in access_cookie
    assert "Domain=" not in access_cookie
    assert "production-secret-token" not in response.text


@pytest.mark.asyncio
async def test_website_logout_revokes_cookie_token_and_clears_cookies(
    client, authentication_service, monkeypatch
):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.delenv("PUBLIC_SITE_URL", raising=False)
    authentication_service.login.return_value = SimpleNamespace(
        access_token="revoked-token",
        expires_at=datetime.now(UTC) + timedelta(minutes=10),
    )
    login_page = await client.get("/web/auth/login")
    csrf_token = _csrf_from_form(login_page.text)
    await client.post(
        "/web/auth/login",
        data={
            "username": "maker",
            "password": "secret",
            "csrf_token": csrf_token,
        },
        headers={"Origin": "http://testserver"},
    )
    signed_csrf_cookie = client.cookies.get("csrf_token")
    assert signed_csrf_cookie is not None
    public_page = await client.get("/contact")
    logout_token = _csrf_from_form(public_page.text)
    assert logout_token == signed_csrf_cookie.split(".", 1)[0]

    response = await client.post(
        "/web/auth/logout",
        data={"csrf_token": logout_token},
        headers={"Origin": "http://testserver"},
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/web/auth/login"
    authentication_service.logout.assert_awaited_once_with("revoked-token")
    cleared = response.headers.get_list("set-cookie")
    assert any(
        cookie.startswith("access_token=") and "Max-Age=0" in cookie
        for cookie in cleared
    )
    assert any(
        cookie.startswith("csrf_token=") and "Max-Age=0" in cookie for cookie in cleared
    )
