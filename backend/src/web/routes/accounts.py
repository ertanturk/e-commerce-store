"""Customer account pages backed by the existing account and order services."""

import json
import logging
from collections.abc import Awaitable
from typing import cast
from urllib.parse import parse_qs, urlencode

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import ValidationError

from ...api.dependencies import (
    AccountsServiceDep,
    OrdersServiceDep,
    PaymentsServiceDep,
)
from ...schemas.account import (
    CreateAddressRequest,
    CreatePhoneRequest,
    UpdateAddressRequest,
    UpdatePhoneRequest,
    UpdateProfileRequest,
    UpsertEArchiveRequest,
)
from ...schemas.order import OrderDetailResponse, OrderListQuery
from ...schemas.payment import RefundPaymentRequest
from ...utils.exceptions.exceptions import (
    AppException,
    UnauthorizedException,
)
from .authentication import (
    ACCESS_COOKIE,
    _cookie_name,
    _csrf_form_token,
    _csrf_is_valid,
    _origin_is_same_site,
)
from .pages import EMPTY_FORM_VALUE, _render

router = APIRouter(tags=["Website accounts"])
logger = logging.getLogger(__name__)


def _snapshot_data(snapshot: str) -> dict[str, object]:
    """Decode an order snapshot while preserving legacy plain-text values."""
    try:
        value = json.loads(snapshot)
    except TypeError, json.JSONDecodeError:
        return {"raw": snapshot}
    return value if isinstance(value, dict) else {"raw": snapshot}


STATUS_LABELS = {
    "Pending": "Beklemede",
    "Paid": "Ödendi",
    "Preparing": "Hazırlanıyor",
    "Shipped": "Kargoya verildi",
    "Delivered": "Teslim edildi",
    "Cancelled": "İptal edildi",
    "Returned": "İade edildi",
    "Refunded": "İade edildi",
    "In Transit": "Yolda",
    "Succeeded": "Başarılı",
    "Failed": "Başarısız",
}


async def _form_values(request: Request) -> dict[str, str]:
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip()
    if content_type.casefold() != "application/x-www-form-urlencoded":
        return {}
    try:
        body = await request.body()
        if len(body) > 32768:
            return {}
        values = parse_qs(
            body.decode("utf-8"), keep_blank_values=True, max_num_fields=40
        )
    except UnicodeDecodeError, ValueError:
        return {}
    return {key: entries[0] for key, entries in values.items() if entries}


def _local_path(request: Request) -> str:
    path = request.url.path
    if not path.startswith("/") or path.startswith("//") or "\\" in path:
        return "/account"
    return f"{path}?{request.url.query}" if request.url.query else path


def _cookie_token(request: Request) -> str | None:
    return request.cookies.get(_cookie_name(ACCESS_COOKIE))


def _login_redirect(request: Request) -> RedirectResponse:
    location = "/web/auth/login?" + urlencode({"next": _local_path(request)})
    response = RedirectResponse(location, status_code=303)
    for name in (ACCESS_COOKIE, "__Host-access_token"):
        response.delete_cookie(
            key=name,
            path="/",
            secure=name.startswith("__Host-"),
            httponly=True,
            samesite="lax",
        )
    return response


def _csrf_cookie(request: Request) -> str | None:
    return request.cookies.get(_cookie_name("csrf_token"))


def _submitted_csrf(request: Request, form: dict[str, str]) -> str:
    return request.headers.get("x-csrf-token") or form.get("csrf_token", "")


def _csrf_context(request: Request) -> str:
    return _csrf_form_token(request)


def _error_message(exc: AppException) -> str:
    if exc.status_code == 403:
        return "Bu işlem için mevcut şifrenizi veya hesap bilgilerinizi kontrol edin."
    if exc.status_code == 404:
        return "İstenen hesap bilgisi bulunamadı."
    if exc.status_code == 409:
        return "Bu değişiklik mevcut bilgilerinizle çakışıyor. Alanları kontrol edip yeniden deneyin."
    return "İşlem şu anda tamamlanamadı. Lütfen daha sonra yeniden deneyin."


def _validation_errors(exc: ValidationError) -> dict[str, str]:
    current_field_message = "Mevcut şifrenizi girin."
    new_field_message = "Yeni şifrenizi kontrol edin."
    messages = {
        "email": "Geçerli bir e-posta adresi girin.",
        "current_password": current_field_message,
        "new_password": new_field_message,
        "customer_type": "Fatura türünü seçin.",
        "tc_no": "T.C. kimlik numarası 11 haneli olmalıdır.",
        "tax_number": "Vergi numarasını kontrol edin.",
    }
    result: dict[str, str] = {}
    for error in exc.errors():
        field = str(error["loc"][0]) if error.get("loc") else "form"
        result[field] = messages.get(field, "Bu alanı kontrol edin.")
    return result


def _render_account(
    request: Request,
    page: str,
    *,
    status_code: int = 200,
    **context: object,
) -> HTMLResponse:
    context.setdefault("error", None)
    context.setdefault("field_errors", {})
    context.setdefault("form_values", {})
    context.setdefault("suspend_form_values", {})
    context.setdefault("status_labels", STATUS_LABELS)
    response = _render(
        request,
        f"pages/account/{page}.html",
        status_code=status_code,
        csrf_token=_csrf_context(request),
        account_path=request.url.path,
        **context,
    )
    response.headers["Cache-Control"] = "no-store"
    return response


async def _mutation_error(
    request: Request,
    form: dict[str, str],
    page: str,
    *,
    values: dict[str, str] | None = None,
    errors: dict[str, str] | None = None,
    exc: AppException | None = None,
    status_code: int = 422,
    **context: object,
) -> HTMLResponse | RedirectResponse:
    if exc is not None and isinstance(exc, UnauthorizedException):
        return _login_redirect(request)
    return _render_account(
        request,
        page,
        status_code=exc.status_code if exc is not None else status_code,
        form_values=values if values is not None else form,
        field_errors=errors or {},
        error=_error_message(exc) if exc is not None else None,
        **context,
    )


async def _load_addresses(
    request: Request, accounts: AccountsServiceDep, token: str
) -> list[object] | HTMLResponse | RedirectResponse:
    result = await _service_response(
        request, accounts.me_addresses_get(token), page="addresses"
    )
    if isinstance(result, (HTMLResponse, RedirectResponse)):
        return result
    return getattr(result, "addresses", [])


async def _check_mutation(
    request: Request, form: dict[str, str]
) -> HTMLResponse | None:
    submitted = _submitted_csrf(request, form)
    if not _origin_is_same_site(request) or not _csrf_is_valid(
        _csrf_cookie(request), submitted
    ):
        return _render_account(
            request,
            "error",
            status_code=403,
            error="İstek doğrulanamadı. Sayfayı yenileyip yeniden deneyin.",
        )
    return None


def _require_token(request: Request) -> str | RedirectResponse:
    return _cookie_token(request) or _login_redirect(request)


def _clear_browser_cookies(response: Response) -> None:
    for name in (
        ACCESS_COOKIE,
        "__Host-access_token",
        "csrf_token",
        "__Host-csrf_token",
    ):
        response.delete_cookie(
            key=name,
            path="/",
            secure=name.startswith("__Host-"),
            httponly=True,
            samesite="lax",
        )


async def _service_response(
    request: Request,
    call: Awaitable[object],
    *,
    page: str,
    values: dict[str, str] | None = None,
    **context: object,
) -> object | HTMLResponse | RedirectResponse:
    try:
        return await call
    except UnauthorizedException:
        return _login_redirect(request)
    except AppException as exc:
        if exc.status_code >= 500:
            logger.exception("Customer account service returned a server error")
        error_context = {
            "status_code": exc.status_code,
            "error": _error_message(exc),
        }
        if values is None and not context:
            return _render_account(request, "error", **error_context)
        return _render_account(
            request,
            page,
            form_values=values or {},
            field_errors={},
            **error_context,
            **context,
        )
    except Exception:
        logger.exception("Customer account request failed")
        error_context = {
            "status_code": 503,
            "error": "Hesap bilgileri şu anda yüklenemiyor. Lütfen yeniden deneyin.",
        }
        if values is None and not context:
            return _render_account(request, "error", **error_context)
        return _render_account(
            request,
            page,
            form_values=values or {},
            field_errors={},
            **error_context,
            **context,
        )


@router.get("/account", response_class=HTMLResponse, name="account-overview")
async def account_overview(
    request: Request,
    accounts: AccountsServiceDep,
    orders: OrdersServiceDep,
) -> Response:
    token = _require_token(request)
    if isinstance(token, RedirectResponse):
        return token
    profile = await _service_response(request, accounts.me_get(token), page="overview")
    if isinstance(profile, (HTMLResponse, RedirectResponse)):
        return profile
    recent_orders = await _service_response(
        request,
        orders.list(token, OrderListQuery(page=1, limit=5)),
        page="overview",
    )
    if isinstance(recent_orders, (HTMLResponse, RedirectResponse)):
        return recent_orders
    return _render_account(
        request,
        "overview",
        profile=profile,
        orders=recent_orders,
    )


@router.get("/account/profile", response_class=HTMLResponse, name="account-profile")
async def account_profile(request: Request, accounts: AccountsServiceDep) -> Response:
    token = _require_token(request)
    if isinstance(token, RedirectResponse):
        return token
    profile = await _service_response(request, accounts.me_get(token), page="profile")
    if isinstance(profile, (HTMLResponse, RedirectResponse)):
        return profile
    return _render_account(request, "profile", profile=profile, form_values={})


@router.post(
    "/account/profile", response_class=HTMLResponse, name="account-profile-save"
)
async def account_profile_save(
    request: Request, accounts: AccountsServiceDep
) -> Response:
    token = _require_token(request)
    if isinstance(token, RedirectResponse):
        return token
    form = await _form_values(request)
    csrf_error = await _check_mutation(request, form)
    if csrf_error is not None:
        return csrf_error
    profile = await _service_response(request, accounts.me_get(token), page="profile")
    if isinstance(profile, (HTMLResponse, RedirectResponse)):
        return profile
    values = {
        key: form.get(key, "")
        for key in ("first_name", "middle_name", "last_name", "email")
    }
    values.update(
        {"current_password": EMPTY_FORM_VALUE, "new_password": EMPTY_FORM_VALUE}
    )
    payload_values = {
        key: (None if key == "middle_name" and value == "" else value)
        for key, value in values.items()
        if value != "" or key in {"first_name", "last_name", "middle_name"}
    }
    for key in ("current_password", "new_password"):
        if form.get(key):
            payload_values[key] = form[key]
    try:
        payload = UpdateProfileRequest.model_validate(payload_values)
    except ValidationError as exc:
        return await _mutation_error(
            request,
            form,
            "profile",
            values=values,
            errors=_validation_errors(exc),
            profile=profile,
        )
    result = await _service_response(
        request,
        accounts.me_patch(token, payload),
        page="profile",
        values=values,
        profile=profile,
    )
    if isinstance(result, (HTMLResponse, RedirectResponse)):
        return result
    return RedirectResponse("/account/profile?saved=1", status_code=303)


@router.get("/account/phones", response_class=HTMLResponse, name="account-phones")
async def account_phones(request: Request, accounts: AccountsServiceDep) -> Response:
    token = _require_token(request)
    if isinstance(token, RedirectResponse):
        return token
    profile = await _service_response(request, accounts.me_get(token), page="phones")
    if isinstance(profile, (HTMLResponse, RedirectResponse)):
        return profile
    return _render_account(
        request,
        "phones",
        phones=getattr(profile, "phones", []),
        form_values={},
        profile=profile,
    )


@router.post("/account/phones", response_class=HTMLResponse, name="account-phone-add")
async def account_phone_add(request: Request, accounts: AccountsServiceDep) -> Response:
    token = _require_token(request)
    if isinstance(token, RedirectResponse):
        return token
    form = await _form_values(request)
    csrf_error = await _check_mutation(request, form)
    if csrf_error is not None:
        return csrf_error
    profile = await _service_response(request, accounts.me_get(token), page="phones")
    if isinstance(profile, (HTMLResponse, RedirectResponse)):
        return profile
    values = {
        "calling_code": form.get("calling_code", ""),
        "phone_number": form.get("phone_number", ""),
    }
    is_primary = form.get("is_primary", "") in {"on", "true", "1"}
    try:
        payload = CreatePhoneRequest.model_validate(
            {**values, "is_primary": is_primary}
        )
    except ValidationError as exc:
        return await _mutation_error(
            request,
            form,
            "phones",
            values={**values, "is_primary": form.get("is_primary", "")},
            errors=_validation_errors(exc),
            phones=getattr(profile, "phones", []),
            profile=profile,
        )
    result = await _service_response(
        request,
        accounts.me_phone_post(token, payload),
        page="phones",
        values={},
        phones=getattr(profile, "phones", []),
        profile=profile,
    )
    if isinstance(result, (HTMLResponse, RedirectResponse)):
        return result
    return RedirectResponse("/account/phones?saved=1", status_code=303)


@router.post(
    "/account/phones/{phone_id}/primary",
    response_class=HTMLResponse,
    name="account-phone-primary",
)
async def account_phone_primary(
    phone_id: int, request: Request, accounts: AccountsServiceDep
) -> Response:
    token = _require_token(request)
    if isinstance(token, RedirectResponse):
        return token
    form = await _form_values(request)
    csrf_error = await _check_mutation(request, form)
    if csrf_error is not None:
        return csrf_error
    result = await _service_response(
        request,
        accounts.me_phone_patch(token, phone_id, UpdatePhoneRequest(is_primary=True)),
        page="phones",
    )
    if isinstance(result, (HTMLResponse, RedirectResponse)):
        return result
    return RedirectResponse("/account/phones?saved=1", status_code=303)


@router.post(
    "/account/phones/{phone_id}/delete",
    response_class=HTMLResponse,
    name="account-phone-delete",
)
async def account_phone_delete(
    phone_id: int, request: Request, accounts: AccountsServiceDep
) -> Response:
    token = _require_token(request)
    if isinstance(token, RedirectResponse):
        return token
    form = await _form_values(request)
    csrf_error = await _check_mutation(request, form)
    if csrf_error is not None:
        return csrf_error
    result = await _service_response(
        request, accounts.me_phone_delete(token, phone_id), page="phones"
    )
    if isinstance(result, (HTMLResponse, RedirectResponse)):
        return result
    return RedirectResponse("/account/phones?deleted=1", status_code=303)


@router.get("/account/addresses", response_class=HTMLResponse, name="account-addresses")
async def account_addresses(request: Request, accounts: AccountsServiceDep) -> Response:
    token = _require_token(request)
    if isinstance(token, RedirectResponse):
        return token
    result = await _service_response(
        request, accounts.me_addresses_get(token), page="addresses"
    )
    if isinstance(result, (HTMLResponse, RedirectResponse)):
        return result
    return _render_account(
        request, "addresses", addresses=getattr(result, "addresses", []), form_values={}
    )


@router.post(
    "/account/addresses", response_class=HTMLResponse, name="account-address-create"
)
async def account_address_create(
    request: Request, accounts: AccountsServiceDep
) -> Response:
    token = _require_token(request)
    if isinstance(token, RedirectResponse):
        return token
    form = await _form_values(request)
    csrf_error = await _check_mutation(request, form)
    if csrf_error is not None:
        return csrf_error
    addresses = await _load_addresses(request, accounts, token)
    if isinstance(addresses, (HTMLResponse, RedirectResponse)):
        return addresses
    keys = (
        "title",
        "recipient_name",
        "recipient_phone",
        "country",
        "province",
        "district",
        "neighborhood",
        "street",
        "building_no",
        "apartment_no",
        "zip_code",
    )
    values = {key: form.get(key, "") for key in keys}
    values["is_default"] = form.get("is_default", "")
    payload_values: dict[str, object] = {key: values[key] for key in keys}
    payload_values["apartment_no"] = values["apartment_no"] or None
    payload_values["is_default"] = values["is_default"] in {"on", "true", "1"}
    try:
        payload = CreateAddressRequest.model_validate(payload_values)
    except ValidationError as exc:
        return await _mutation_error(
            request,
            form,
            "addresses",
            values=values,
            errors=_validation_errors(exc),
            addresses=addresses,
        )
    result = await _service_response(
        request,
        accounts.me_addresses_post(token, payload),
        page="addresses",
        values=values,
        addresses=addresses,
    )
    if isinstance(result, (HTMLResponse, RedirectResponse)):
        return result
    return RedirectResponse("/account/addresses?saved=1", status_code=303)


@router.post(
    "/account/addresses/{address_id}/edit",
    response_class=HTMLResponse,
    name="account-address-edit",
)
async def account_address_edit(
    address_id: int, request: Request, accounts: AccountsServiceDep
) -> Response:
    token = _require_token(request)
    if isinstance(token, RedirectResponse):
        return token
    form = await _form_values(request)
    csrf_error = await _check_mutation(request, form)
    if csrf_error is not None:
        return csrf_error
    addresses = await _load_addresses(request, accounts, token)
    if isinstance(addresses, (HTMLResponse, RedirectResponse)):
        return addresses
    keys = (
        "title",
        "recipient_name",
        "recipient_phone",
        "country",
        "province",
        "district",
        "neighborhood",
        "street",
        "building_no",
        "apartment_no",
        "zip_code",
    )
    values = {key: form.get(key, "") for key in keys}
    values["is_default"] = form.get("is_default", "")
    payload_values: dict[str, object] = {
        key: values[key] for key in keys if values[key] != ""
    }
    payload_values["apartment_no"] = values["apartment_no"] or None
    if "is_default" in form:
        payload_values["is_default"] = values["is_default"] in {"on", "true", "1"}
    try:
        payload = UpdateAddressRequest.model_validate(payload_values)
    except ValidationError as exc:
        return await _mutation_error(
            request,
            form,
            "addresses",
            values=values,
            errors=_validation_errors(exc),
            addresses=addresses,
            editing_address_id=address_id,
        )
    result = await _service_response(
        request,
        accounts.me_addresses_patch(token, address_id, payload),
        page="addresses",
        values=values,
        addresses=addresses,
        editing_address_id=address_id,
    )
    if isinstance(result, (HTMLResponse, RedirectResponse)):
        return result
    return RedirectResponse("/account/addresses?saved=1", status_code=303)


@router.post(
    "/account/addresses/{address_id}/default",
    response_class=HTMLResponse,
    name="account-address-default",
)
async def account_address_default(
    address_id: int, request: Request, accounts: AccountsServiceDep
) -> Response:
    token = _require_token(request)
    if isinstance(token, RedirectResponse):
        return token
    form = await _form_values(request)
    csrf_error = await _check_mutation(request, form)
    if csrf_error is not None:
        return csrf_error
    result = await _service_response(
        request,
        accounts.me_addresses_patch(
            token, address_id, UpdateAddressRequest(is_default=True)
        ),
        page="addresses",
    )
    if isinstance(result, (HTMLResponse, RedirectResponse)):
        return result
    return RedirectResponse("/account/addresses?saved=1", status_code=303)


@router.post(
    "/account/addresses/{address_id}/delete",
    response_class=HTMLResponse,
    name="account-address-delete",
)
async def account_address_delete(
    address_id: int, request: Request, accounts: AccountsServiceDep
) -> Response:
    token = _require_token(request)
    if isinstance(token, RedirectResponse):
        return token
    form = await _form_values(request)
    csrf_error = await _check_mutation(request, form)
    if csrf_error is not None:
        return csrf_error
    result = await _service_response(
        request, accounts.me_addresses_delete(token, address_id), page="addresses"
    )
    if isinstance(result, (HTMLResponse, RedirectResponse)):
        return result
    return RedirectResponse("/account/addresses?deleted=1", status_code=303)


@router.get("/account/billing", response_class=HTMLResponse, name="account-billing")
async def account_billing(request: Request, accounts: AccountsServiceDep) -> Response:
    token = _require_token(request)
    if isinstance(token, RedirectResponse):
        return token
    result = await _service_response(
        request, accounts.me_earchive_get(token), page="billing"
    )
    if isinstance(result, (HTMLResponse, RedirectResponse)):
        return result
    earchive = getattr(result, "earchive", None)
    values = {
        "customer_type": earchive.customer_type if earchive else "Individual",
        "tc_no": earchive.tc_no or "" if earchive else "",
        "company_title": earchive.company_title or "" if earchive else "",
        "tax_office": earchive.tax_office or "" if earchive else "",
        "tax_number": earchive.tax_number or "" if earchive else "",
    }
    return _render_account(request, "billing", earchive=earchive, form_values=values)


@router.post(
    "/account/billing", response_class=HTMLResponse, name="account-billing-save"
)
async def account_billing_save(
    request: Request, accounts: AccountsServiceDep
) -> Response:
    token = _require_token(request)
    if isinstance(token, RedirectResponse):
        return token
    form = await _form_values(request)
    csrf_error = await _check_mutation(request, form)
    if csrf_error is not None:
        return csrf_error
    keys = ("customer_type", "tc_no", "company_title", "tax_office", "tax_number")
    values = {key: form.get(key, "") for key in keys}
    payload_values = {key: value or None for key, value in values.items()}
    try:
        payload = UpsertEArchiveRequest.model_validate(payload_values)
    except ValidationError as exc:
        return await _mutation_error(
            request,
            form,
            "billing",
            values=values,
            errors=_validation_errors(exc),
            earchive=None,
        )
    result = await _service_response(
        request,
        accounts.me_earchive_put(token, payload),
        page="billing",
        values=values,
        earchive=None,
    )
    if isinstance(result, (HTMLResponse, RedirectResponse)):
        return result
    return RedirectResponse("/account/billing?saved=1", status_code=303)


@router.get("/account/orders", response_class=HTMLResponse, name="account-orders")
async def account_orders(
    request: Request,
    orders: OrdersServiceDep,
    page: int = 1,
) -> Response:
    token = _require_token(request)
    if isinstance(token, RedirectResponse):
        return token
    if page < 1:
        return _render_account(
            request,
            "orders",
            status_code=422,
            order_list=None,
            error="Sayfa numarası geçersiz.",
        )
    result = await _service_response(
        request, orders.list(token, OrderListQuery(page=page, limit=10)), page="orders"
    )
    if isinstance(result, (HTMLResponse, RedirectResponse)):
        return result
    return _render_account(request, "orders", order_list=result)


@router.get(
    "/account/orders/{order_id}",
    response_class=HTMLResponse,
    name="account-order-detail",
)
async def account_order_detail(
    order_id: int, request: Request, orders: OrdersServiceDep
) -> Response:
    token = _require_token(request)
    if isinstance(token, RedirectResponse):
        return token
    result = await _service_response(
        request, orders.get(token, order_id), page="order_detail"
    )
    if isinstance(result, (HTMLResponse, RedirectResponse)):
        return result
    detail = cast(OrderDetailResponse, result)
    refund_status = request.query_params.get("refund")
    if refund_status not in {"success", "unavailable", "failed"}:
        refund_status = None
    return _render_account(
        request,
        "order_detail",
        detail=detail,
        shipping_snapshot=_snapshot_data(detail.order.shipping_address_snapshot),
        billing_snapshot=_snapshot_data(detail.order.billing_snapshot),
        refund_status=refund_status,
    )


@router.post(
    "/account/orders/{order_id}/refunds/{payment_id}",
    response_class=HTMLResponse,
    name="account-order-refund",
)
async def account_order_refund(
    order_id: int,
    payment_id: int,
    request: Request,
    orders: OrdersServiceDep,
    payments: PaymentsServiceDep,
) -> Response:
    token = _require_token(request)
    if isinstance(token, RedirectResponse):
        return token
    form = await _form_values(request)
    csrf_error = await _check_mutation(request, form)
    if csrf_error is not None:
        return csrf_error

    result = "unavailable"
    try:
        detail = await orders.get(token, order_id)
        charge = next(
            (
                payment
                for payment in detail.payments
                if payment.payment_id == payment_id
                and payment.type == "Charge"
                and payment.status == "Succeeded"
            ),
            None,
        )
        already_refunded = any(
            payment.type == "Refund" and payment.parent_payment_id == payment_id
            for payment in detail.payments
        )
        if charge is not None and not already_refunded:
            await payments.refund_payment(
                token,
                payment_id,
                RefundPaymentRequest(amount=charge.amount),
            )
            result = "success"
    except UnauthorizedException:
        return _login_redirect(request)
    except AppException as exc:
        if exc.status_code >= 500:
            logger.exception("Customer order refund was rejected by a server error")
        result = "unavailable" if exc.status_code == 409 else "failed"
    except HTTPException:
        logger.exception("Mock payment provider could not complete customer refund")
        result = "failed"
    except Exception:
        logger.exception("Customer order refund failed")
        result = "failed"

    return RedirectResponse(
        f"/account/orders/{order_id}?refund={result}", status_code=303
    )


@router.get("/account/close", response_class=HTMLResponse, name="account-close")
async def account_close_page(
    request: Request, accounts: AccountsServiceDep
) -> Response:
    token = _require_token(request)
    if isinstance(token, RedirectResponse):
        return token
    profile = await _service_response(request, accounts.me_get(token), page="close")
    if isinstance(profile, (HTMLResponse, RedirectResponse)):
        return profile
    return _render_account(request, "close", error=None)


@router.post(
    "/account/suspend", response_class=HTMLResponse, name="account-suspend-submit"
)
async def account_suspend_submit(
    request: Request, accounts: AccountsServiceDep
) -> Response:
    token = _require_token(request)
    if isinstance(token, RedirectResponse):
        return token
    form = await _form_values(request)
    csrf_error = await _check_mutation(request, form)
    if csrf_error is not None:
        return csrf_error
    confirmation = form.get("confirmation", "")
    if confirmation.strip() != "ASKIYA AL":
        return _render_account(
            request,
            "close",
            status_code=422,
            error='Hesabı askıya almak için onay alanına "ASKIYA AL" yazın.',
            suspend_form_values={"confirmation": confirmation},
        )
    try:
        await accounts.me_deactivate(token)
    except UnauthorizedException:
        return _login_redirect(request)
    except AppException as exc:
        if exc.status_code >= 500:
            logger.exception("Customer account suspension returned a server error")
        return _render_account(
            request,
            "close",
            status_code=exc.status_code,
            error=_error_message(exc),
            suspend_form_values={"confirmation": confirmation},
        )
    except Exception:
        logger.exception("Customer account suspension failed")
        return _render_account(
            request,
            "close",
            status_code=503,
            error="Hesabınız şu anda askıya alınamıyor. Lütfen yeniden deneyin.",
            suspend_form_values={"confirmation": confirmation},
        )
    response = RedirectResponse("/web/auth/login?suspended=1", status_code=303)
    _clear_browser_cookies(response)
    return response


@router.post("/account/close", response_class=HTMLResponse, name="account-close-submit")
async def account_close_submit(
    request: Request, accounts: AccountsServiceDep
) -> Response:
    token = _require_token(request)
    if isinstance(token, RedirectResponse):
        return token
    form = await _form_values(request)
    csrf_error = await _check_mutation(request, form)
    if csrf_error is not None:
        return csrf_error
    if form.get("confirmation", "").strip() != "KAPAT":
        return _render_account(
            request,
            "close",
            status_code=422,
            error='Hesabı kapatmak için onay alanına "KAPAT" yazın.',
            form_values={"confirmation": form.get("confirmation", "")},
        )
    try:
        await accounts.me_delete(token)
    except UnauthorizedException:
        return _login_redirect(request)
    except AppException as exc:
        if exc.status_code >= 500:
            logger.exception("Customer account closure returned a server error")
        return _render_account(
            request,
            "close",
            status_code=exc.status_code,
            error=_error_message(exc),
            form_values={"confirmation": form.get("confirmation", "")},
        )
    except Exception:
        logger.exception("Customer account closure failed")
        return _render_account(
            request,
            "close",
            status_code=503,
            error="Hesabınız şu anda kapatılamıyor. Lütfen yeniden deneyin.",
            form_values={"confirmation": form.get("confirmation", "")},
        )
    response = RedirectResponse("/web/auth/login?closed=1", status_code=303)
    _clear_browser_cookies(response)
    return response
