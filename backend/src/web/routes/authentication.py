"""Same-origin browser authentication using HttpOnly bearer-token cookies."""

import base64
import hashlib
import hmac
import json
import logging
import secrets
from datetime import UTC, datetime
from typing import Literal, TypedDict, cast
from urllib.parse import parse_qs, urlsplit

from fastapi import APIRouter, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import ValidationError

from ...api.dependencies import AccountsServiceDep, AuthenticationServiceDep
from ...config.settings import get_token_settings, get_website_settings
from ...schemas.account import ConfirmVerificationRequest
from ...schemas.auth import LoginRequest, RegisterRequest
from ...utils.exceptions.exceptions import AppException, UnauthorizedException
from .pages import EMPTY_FORM_VALUE, _render

router = APIRouter(prefix="/web/auth", tags=["Website authentication"])
logger = logging.getLogger(__name__)

ACCESS_COOKIE = "access_token"
CSRF_COOKIE = "csrf_token"
REGISTRATION_COOKIE = "registration_context"
RegistrationChannel = Literal["Email", "Phone"]


class RegistrationContext(TypedDict):
    email_id: int
    phone_id: int
    expires_at: int
    confirmed: list[RegistrationChannel]


def _is_production() -> bool:
    return get_website_settings().APP_ENV.casefold() == "production"


def _cookie_name(name: str) -> str:
    return f"__Host-{name}" if _is_production() else name


def _csrf_signature(token: str) -> str:
    secret = get_token_settings().JWT_SECRET_KEY.get_secret_value().encode()
    return hmac.new(secret, token.encode(), hashlib.sha256).hexdigest()


def _new_csrf_pair() -> tuple[str, str]:
    token = secrets.token_urlsafe(32)
    return token, f"{token}.{_csrf_signature(token)}"


def _csrf_is_valid(cookie_value: str | None, submitted: str) -> bool:
    if not cookie_value or not submitted:
        return False
    token, separator, signature = cookie_value.partition(".")
    if not separator or not hmac.compare_digest(token, submitted):
        return False
    return hmac.compare_digest(signature, _csrf_signature(token))


def _origin_is_same_site(request: Request) -> bool:
    origin = request.headers.get("origin")
    if origin is None:
        return True
    configured_site = get_website_settings().PUBLIC_SITE_URL
    expected = (
        urlsplit(str(configured_site))
        if configured_site
        else urlsplit(str(request.base_url))
    )
    received = urlsplit(origin)
    return (
        received.scheme.casefold() == expected.scheme.casefold()
        and received.netloc.casefold() == expected.netloc.casefold()
        and bool(received.netloc)
    )


def _set_csrf_cookie(response: HTMLResponse | RedirectResponse, *, secure: bool) -> str:
    token, cookie_value = _new_csrf_pair()
    response.set_cookie(
        key=_cookie_name(CSRF_COOKIE),
        value=cookie_value,
        httponly=True,
        secure=secure,
        samesite="lax",
        path="/",
    )
    return token


def _set_access_cookie(
    response: RedirectResponse, access_token: str, expires_at: datetime, *, secure: bool
) -> None:
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    max_age = max(0, int((expires_at - datetime.now(UTC)).total_seconds()))
    response.set_cookie(
        key=_cookie_name(ACCESS_COOKIE),
        value=access_token,
        max_age=max_age,
        httponly=True,
        secure=secure,
        samesite="lax",
        path="/",
    )


def _clear_browser_cookies(response: RedirectResponse, *, secure: bool) -> None:
    for name in (ACCESS_COOKIE, CSRF_COOKIE):
        response.delete_cookie(
            key=_cookie_name(name),
            path="/",
            secure=secure,
            httponly=True,
            samesite="lax",
        )


async def _form_values(request: Request) -> dict[str, str]:
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip()
    if content_type.casefold() != "application/x-www-form-urlencoded":
        return {}
    if (
        request.headers.get("content-length", "0").isdigit()
        and int(request.headers.get("content-length", "0")) > 16384
    ):
        return {}
    try:
        body = await request.body()
        if len(body) > 16384:
            return {}
        values = parse_qs(
            body.decode("utf-8"), keep_blank_values=True, max_num_fields=16
        )
    except UnicodeDecodeError, ValueError:
        return {}
    return {name: entries[0] for name, entries in values.items() if entries}


def _safe_return_path(value: str | None) -> str:
    if (
        value
        and value.startswith("/")
        and not value.startswith("//")
        and "\\" not in value
    ):
        return value
    return "/"


@router.get("/login", response_class=HTMLResponse, name="website-login")
async def login_page(
    request: Request,
    next_path: str = Query(default="/"),
    legacy_next: str | None = Query(default=None, alias="next"),
    verified: bool = False,
    suspended: bool = False,
) -> HTMLResponse:
    token, cookie_value = _new_csrf_pair()
    response = _render(
        request,
        "pages/login.html",
        csrf_token=token,
        username="",
        error=None,
        next_path=_safe_return_path(
            legacy_next if legacy_next is not None else next_path
        ),
        verified=verified,
        suspended=suspended,
    )
    response.set_cookie(
        key=_cookie_name(CSRF_COOKIE),
        value=cookie_value,
        httponly=True,
        secure=_is_production(),
        samesite="lax",
        path="/",
    )
    return response


@router.post(
    "/login",
    response_class=HTMLResponse,
    response_model=None,
    name="website-login-submit",
)
async def login_submit(
    request: Request,
    authentication_service: AuthenticationServiceDep,
) -> HTMLResponse | RedirectResponse:
    form = await _form_values(request)
    username = form.get("username", "")
    password = form.get("password", "")
    csrf_token = form.get("csrf_token", "")
    next_path = form.get("next_path", "/")
    secure = _is_production()
    csrf_cookie = request.cookies.get(_cookie_name(CSRF_COOKIE))
    if not _origin_is_same_site(request) or not _csrf_is_valid(csrf_cookie, csrf_token):
        return _render(
            request,
            "pages/login.html",
            status_code=403,
            csrf_token=EMPTY_FORM_VALUE,
            username=username,
            next_path=_safe_return_path(next_path),
            error="İstek doğrulanamadı. Sayfayı yenileyip yeniden deneyin.",
        )

    if not username.strip() or not password or len(username) > 20:
        return _render(
            request,
            "pages/login.html",
            status_code=422,
            csrf_token=csrf_token,
            username=username,
            next_path=_safe_return_path(next_path),
            error="Kullanıcı adı ve şifre alanlarını kontrol edin.",
        )

    try:
        result = await authentication_service.login(
            LoginRequest(username=username.strip(), password=password),
            request.client.host if request.client else None,
        )
    except AppException as exc:
        if exc.status_code >= 500:
            logger.exception("Website authentication service returned a server error")
        message = (
            "Kullanıcı adı veya şifre hatalı."
            if exc.status_code == 401
            else "Girişten önce e-posta ve telefon doğrulamasını tamamlayın."
            if exc.status_code == 403
            else "Giriş şu anda tamamlanamadı. Lütfen yeniden deneyin."
        )
        return _render(
            request,
            "pages/login.html",
            status_code=exc.status_code,
            csrf_token=csrf_token,
            username=username,
            next_path=_safe_return_path(next_path),
            error=message,
        )
    except Exception:
        logger.exception("Website login failed")
        return _render(
            request,
            "pages/login.html",
            status_code=503,
            csrf_token=csrf_token,
            username=username,
            next_path=_safe_return_path(next_path),
            error="Giriş şu anda tamamlanamadı. Lütfen yeniden deneyin.",
        )

    response = RedirectResponse(_safe_return_path(next_path), status_code=303)
    _set_access_cookie(response, result.access_token, result.expires_at, secure=secure)
    _set_csrf_cookie(response, secure=secure)
    return response


@router.post("/logout", response_model=None, name="website-logout")
async def logout_submit(
    request: Request,
    authentication_service: AuthenticationServiceDep,
) -> RedirectResponse | HTMLResponse:
    csrf_token = (await _form_values(request)).get("csrf_token", "")
    secure = _is_production()
    token = request.cookies.get(_cookie_name(ACCESS_COOKIE))
    csrf_cookie = request.cookies.get(_cookie_name(CSRF_COOKIE))
    if not _origin_is_same_site(request) or not _csrf_is_valid(csrf_cookie, csrf_token):
        return _render(
            request,
            "pages/login.html",
            status_code=403,
            csrf_token=EMPTY_FORM_VALUE,
            username="",
            next_path="/",
            error="İstek doğrulanamadı. Sayfayı yenileyip yeniden deneyin.",
        )

    if token:
        try:
            await authentication_service.logout(token)
        except UnauthorizedException:
            pass
        except Exception:
            logger.exception("Website logout failed")

    response = RedirectResponse("/web/auth/login", status_code=303)
    _clear_browser_cookies(response, secure=secure)
    return response


def _registration_signature(encoded_payload: str) -> str:
    secret = get_token_settings().JWT_SECRET_KEY.get_secret_value().encode()
    return hmac.new(
        secret, f"registration:{encoded_payload}".encode(), hashlib.sha256
    ).hexdigest()


def _encode_registration_context(context: RegistrationContext) -> str:
    payload = json.dumps(context, separators=(",", ":"), sort_keys=True).encode()
    encoded = base64.urlsafe_b64encode(payload).decode().rstrip("=")
    return f"{encoded}.{_registration_signature(encoded)}"


def _decode_registration_context(value: str | None) -> RegistrationContext | None:
    if not value:
        return None
    encoded, separator, supplied_signature = value.partition(".")
    expected_signature = _registration_signature(encoded) if separator else ""
    if not separator or not hmac.compare_digest(supplied_signature, expected_signature):
        return None
    try:
        padded = encoded + "=" * (-len(encoded) % 4)
        context = json.loads(base64.urlsafe_b64decode(padded))
        if (
            not isinstance(context, dict)
            or not isinstance(context.get("email_id"), int)
            or not isinstance(context.get("phone_id"), int)
            or not isinstance(context.get("expires_at"), int)
            or not isinstance(context.get("confirmed"), list)
            or context["expires_at"] <= int(datetime.now(UTC).timestamp())
        ):
            return None
        confirmed = context["confirmed"]
        if not all(isinstance(channel, str) for channel in confirmed):
            return None
        if not set(confirmed).issubset({"Email", "Phone"}):
            return None
        return cast(RegistrationContext, context)
    except ValueError, TypeError, json.JSONDecodeError:
        return None


def _set_registration_cookie(
    response: HTMLResponse | RedirectResponse,
    context: RegistrationContext,
    *,
    max_age: int,
) -> None:
    response.set_cookie(
        key=_cookie_name(REGISTRATION_COOKIE),
        value=_encode_registration_context(context),
        max_age=max(0, max_age),
        httponly=True,
        secure=_is_production(),
        samesite="lax",
        path="/",
    )


def _registration_context(request: Request) -> RegistrationContext | None:
    return _decode_registration_context(
        request.cookies.get(_cookie_name(REGISTRATION_COOKIE))
    )


def _csrf_form_token(request: Request) -> str:
    cookie_value = request.cookies.get(_cookie_name(CSRF_COOKIE), "")
    token, separator, signature = cookie_value.partition(".")
    return (
        token
        if separator and hmac.compare_digest(signature, _csrf_signature(token))
        else ""
    )


def _registration_redirect(
    email_id: int, phone_id: int, expires_at: datetime
) -> RedirectResponse:
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    context: RegistrationContext = {
        "email_id": email_id,
        "phone_id": phone_id,
        "expires_at": int(expires_at.timestamp()),
        "confirmed": [],
    }
    response = RedirectResponse("/web/auth/verify", status_code=303)
    max_age = int((expires_at - datetime.now(UTC)).total_seconds())
    _set_registration_cookie(response, context, max_age=max_age)
    response.headers["Cache-Control"] = "no-store"
    return response


def _registration_values(form: dict[str, str]) -> dict[str, str]:
    return {
        key: form.get(key, "")
        for key in (
            "username",
            "first_name",
            "middle_name",
            "last_name",
            "email",
            "calling_code",
            "phone_number",
        )
    }


@router.get("/register", response_class=HTMLResponse, name="website-register")
async def register_page(request: Request) -> HTMLResponse:
    csrf_token, cookie_value = _new_csrf_pair()
    response = _render(
        request,
        "pages/register.html",
        csrf_token=csrf_token,
        values={},
        error=None,
    )
    response.set_cookie(
        key=_cookie_name(CSRF_COOKIE),
        value=cookie_value,
        httponly=True,
        secure=_is_production(),
        samesite="lax",
        path="/",
    )
    return response


@router.post("/register", response_class=HTMLResponse, response_model=None)
async def register_submit(
    request: Request,
    authentication_service: AuthenticationServiceDep,
) -> HTMLResponse | RedirectResponse:
    form = await _form_values(request)
    values = _registration_values(form)
    csrf = request.cookies.get(_cookie_name(CSRF_COOKIE))
    if not _origin_is_same_site(request) or not _csrf_is_valid(
        csrf, form.get("csrf_token", "")
    ):
        return _render(
            request,
            "pages/register.html",
            status_code=403,
            csrf_token=EMPTY_FORM_VALUE,
            values=values,
            error="İstek doğrulanamadı. Sayfayı yenileyip yeniden deneyin.",
        )

    try:
        payload = RegisterRequest.model_validate(
            {**values, "password": form.get("password", "")}
        )
    except ValidationError:
        return _render(
            request,
            "pages/register.html",
            status_code=422,
            csrf_token=form.get("csrf_token", ""),
            values=values,
            error="Bilgileri kontrol edin. Şifre en az bir karakter içermelidir.",
        )

    try:
        result = await authentication_service.register(payload)
    except AppException as exc:
        if exc.status_code >= 500:
            logger.exception("Website registration service returned a server error")
        is_identifier_conflict = exc.status_code in {401, 409}
        is_notification_error = exc.status_code in {429, 502, 503}
        message = (
            "Bu bilgilerle kayıt tamamlanamadı. Bilgileri kontrol edin veya hesabınız varsa giriş yapın."
            if is_identifier_conflict
            else "Doğrulama bildirimleri şu anda gönderilemedi. Kayıt tamamlanmadı; lütfen daha sonra yeniden deneyin."
            if is_notification_error
            else "Kayıt şu anda tamamlanamadı. Lütfen daha sonra yeniden deneyin."
        )
        return _render(
            request,
            "pages/register.html",
            status_code=422 if is_identifier_conflict else exc.status_code,
            csrf_token=form.get("csrf_token", ""),
            values=values,
            error=message,
        )
    except Exception as exc:
        logger.exception("Website registration failed")
        notification_error = getattr(exc, "status_code", None) in {429, 502, 503}
        error_message = (
            "Doğrulama bildirimleri şu anda gönderilemedi. Kayıt tamamlanmadı; lütfen daha sonra yeniden deneyin."
            if notification_error
            else "Kayıt şu anda tamamlanamadı. Lütfen daha sonra yeniden deneyin."
        )
        return _render(
            request,
            "pages/register.html",
            status_code=503,
            csrf_token=form.get("csrf_token", ""),
            values=values,
            error=error_message,
        )

    expires_at = result.verification_expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    return _registration_redirect(
        result.email_verification_id,
        result.phone_verification_id,
        expires_at,
    )


@router.get("/verify", response_class=HTMLResponse, name="website-verify")
async def verify_page(request: Request) -> HTMLResponse:
    context = _registration_context(request)
    remaining = [
        channel
        for channel in ("Email", "Phone")
        if context is not None and channel not in context["confirmed"]
    ]
    return _render(
        request,
        "pages/verify.html",
        csrf_token=_csrf_form_token(request),
        remaining=remaining,
        error=None
        if context
        else "Kayıt doğrulama oturumunun süresi dolmuş veya geçersiz.",
        complete=context is not None and not remaining,
    )


@router.post("/verify", response_class=HTMLResponse, response_model=None)
async def verify_submit(
    request: Request,
    accounts_service: AccountsServiceDep,
) -> HTMLResponse | RedirectResponse:
    form = await _form_values(request)
    csrf = request.cookies.get(_cookie_name(CSRF_COOKIE))
    context = _registration_context(request)
    channel = form.get("channel", "")
    if not _origin_is_same_site(request) or not _csrf_is_valid(
        csrf, form.get("csrf_token", "")
    ):
        return _render(
            request,
            "pages/verify.html",
            status_code=403,
            csrf_token=EMPTY_FORM_VALUE,
            remaining=[channel] if channel in {"Email", "Phone"} else [],
            error="İstek doğrulanamadı. Sayfayı yenileyip yeniden deneyin.",
            complete=False,
        )
    if (
        context is None
        or channel not in {"Email", "Phone"}
        or channel in context["confirmed"]
    ):
        return _render(
            request,
            "pages/verify.html",
            status_code=400,
            csrf_token=form.get("csrf_token", ""),
            remaining=[],
            error="Doğrulama oturumu geçersiz veya tamamlanmış. Kayıt akışını yeniden başlatın.",
            complete=False,
        )

    code = form.get("code", "")
    if not code.isdigit() or len(code) > 12:
        return _render(
            request,
            "pages/verify.html",
            status_code=422,
            csrf_token=form.get("csrf_token", ""),
            remaining=[channel],
            error="Doğrulama kodunu kontrol edin.",
            complete=False,
        )

    verification_channel = channel
    verification_id = (
        context["email_id"] if verification_channel == "Email" else context["phone_id"]
    )
    payload = ConfirmVerificationRequest(
        verification_id=verification_id,
        code=code,
        registration_email_verification_id=context["email_id"],
        registration_phone_verification_id=context["phone_id"],
    )
    try:
        await accounts_service.me_verifications_confirm_post(None, payload)
    except AppException as exc:
        remaining = [
            item for item in ("Email", "Phone") if item not in context["confirmed"]
        ]
        if exc.status_code >= 500:
            logger.exception("Website verification service returned a server error")
            return _render(
                request,
                "pages/verify.html",
                status_code=503,
                csrf_token=form.get("csrf_token", ""),
                remaining=remaining,
                error="Doğrulama şu anda tamamlanamadı. Lütfen yeniden deneyin.",
                complete=False,
            )
        return _render(
            request,
            "pages/verify.html",
            status_code=400,
            csrf_token=form.get("csrf_token", ""),
            remaining=remaining,
            error="Kod doğrulanamadı veya doğrulama oturumunun süresi dolmuş olabilir.",
            complete=False,
        )
    except Exception:
        logger.exception("Website verification failed")
        return _render(
            request,
            "pages/verify.html",
            status_code=503,
            csrf_token=form.get("csrf_token", ""),
            remaining=[channel],
            error="Doğrulama şu anda tamamlanamadı. Lütfen yeniden deneyin.",
            complete=False,
        )

    confirmed: list[RegistrationChannel] = [
        *context["confirmed"],
        verification_channel,
    ]
    context["confirmed"] = confirmed
    remaining = [item for item in ("Email", "Phone") if item not in confirmed]
    if not remaining:
        response = RedirectResponse("/web/auth/login?verified=true", status_code=303)
        response.delete_cookie(
            key=_cookie_name(REGISTRATION_COOKIE), path="/", secure=_is_production()
        )
        return response

    response = RedirectResponse("/web/auth/verify", status_code=303)
    max_age = int(context["expires_at"]) - int(datetime.now(UTC).timestamp())
    _set_registration_cookie(response, context, max_age=max_age)
    return response
