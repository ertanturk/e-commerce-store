"""Storefront checkout and mock-provider payment initiation."""

import logging

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import ValidationError

from ...api.dependencies import (
    AccountsServiceDep,
    OrdersServiceDep,
    PaymentsServiceDep,
    ShoppingServiceDep,
)
from ...schemas.account import AddressResponse, EArchiveResponse
from ...schemas.order import CheckoutRequest
from ...schemas.payment import CreatePaymentRequest
from ...schemas.shopping import CartResponse
from ...utils.exceptions.exceptions import AppException, UnauthorizedException
from .authentication import (
    ACCESS_COOKIE,
    _cookie_name,
    _csrf_is_valid,
    _origin_is_same_site,
)
from .pages import _render
from .shopping import _form_values, _login_redirect

router = APIRouter(tags=["Website checkout"])
logger = logging.getLogger(__name__)

_INSTALLMENT_OPTIONS = {1, 2, 3, 6, 9}
_CHECKOUT_ERROR_MESSAGES = {
    "Shipping address not found": "Seçtiğiniz teslimat adresi bulunamadı. Adresinizi kontrol edip yeniden deneyin.",
    "Cart is empty or checkout requirements are not satisfied": "Sepetiniz boş veya sipariş için gerekli bilgiler eksik. Sepetinizi ve teslimat bilgilerinizi kontrol edin.",
    "Order could not be placed": "Siparişiniz oluşturulamadı. Sepetinizi ve teslimat bilgilerinizi kontrol edip yeniden deneyin.",
    "Failed to place order": "Siparişiniz şu anda oluşturulamadı. Lütfen daha sonra yeniden deneyin.",
}


def _checkout_error_message(exc: AppException) -> str:
    message = _CHECKOUT_ERROR_MESSAGES.get(exc.detail)
    if message is not None:
        return message
    if exc.status_code == 404:
        return "Teslimat adresi veya sipariş için gerekli bir kayıt bulunamadı."
    if exc.status_code == 409:
        return "Siparişiniz mevcut sepet veya stok bilgileriyle oluşturulamadı. Bilgileri güncelleyip yeniden deneyin."
    if exc.status_code >= 500:
        return "Siparişiniz şu anda oluşturulamadı. Lütfen daha sonra yeniden deneyin."
    return "Sipariş isteğiniz tamamlanamadı. Bilgileri kontrol edip yeniden deneyin."


def _render_checkout(
    request: Request,
    *,
    status_code: int = 200,
    **context: object,
) -> HTMLResponse:
    response = _render(
        request,
        "pages/checkout.html",
        status_code=status_code,
        **context,
    )
    response.headers["Cache-Control"] = "no-store"
    return response


async def _checkout_data(
    request: Request,
    token: str,
    shopping: ShoppingServiceDep,
    accounts: AccountsServiceDep,
) -> (
    tuple[CartResponse, list[AddressResponse], EArchiveResponse | None, bool]
    | HTMLResponse
    | RedirectResponse
):
    try:
        cart = await shopping.cart_get(token)
        addresses = (await accounts.me_addresses_get(token)).addresses
    except UnauthorizedException:
        return _login_redirect("/checkout")
    except Exception:
        logger.exception("Unable to load storefront checkout data")
        return _render_checkout(
            request,
            status_code=503,
            cart=None,
            addresses=[],
            billing_profile=None,
            billing_profile_error=False,
            error="Sepet ve adres bilgileriniz şu anda yüklenemedi. Lütfen yeniden deneyin.",
        )

    try:
        billing_profile = (await accounts.me_earchive_get(token)).earchive
        billing_profile_error = False
    except UnauthorizedException:
        return _login_redirect("/checkout")
    except Exception:
        logger.exception("Unable to load optional checkout billing profile")
        billing_profile = None
        billing_profile_error = True
    return cart, addresses, billing_profile, billing_profile_error


@router.get(
    "/checkout",
    response_class=HTMLResponse,
    response_model=None,
    name="website-checkout",
)
async def checkout_page(
    request: Request,
    shopping: ShoppingServiceDep,
    accounts: AccountsServiceDep,
    coupon_code: str | None = Query(default=None, max_length=50),
) -> HTMLResponse | RedirectResponse:
    token = request.cookies.get(_cookie_name(ACCESS_COOKIE))
    if not token:
        return _login_redirect("/checkout")
    data = await _checkout_data(request, token, shopping, accounts)
    if isinstance(data, (HTMLResponse, RedirectResponse)):
        return data
    cart, addresses, billing_profile, billing_profile_error = data
    return _render_checkout(
        request,
        cart=cart,
        addresses=addresses,
        billing_profile=billing_profile,
        billing_profile_error=billing_profile_error,
        use_billing_profile=False,
        can_checkout=bool(cart.items) and all(item.is_available for item in cart.items),
        coupon_code=coupon_code or "",
        error=None,
    )


@router.post(
    "/checkout",
    response_class=HTMLResponse,
    response_model=None,
    name="website-checkout-submit",
)
async def checkout_submit(
    request: Request,
    shopping: ShoppingServiceDep,
    accounts: AccountsServiceDep,
    orders: OrdersServiceDep,
    payments: PaymentsServiceDep,
) -> HTMLResponse | RedirectResponse:
    token = request.cookies.get(_cookie_name(ACCESS_COOKIE))
    if not token:
        return _login_redirect("/checkout")

    form = await _form_values(request)
    if not _origin_is_same_site(request) or not _csrf_is_valid(
        request.cookies.get(_cookie_name("csrf_token")),
        form.get("csrf_token") or request.headers.get("x-csrf-token", ""),
    ):
        return _render_checkout(
            request,
            status_code=403,
            cart=None,
            addresses=[],
            error="İstek doğrulanamadı. Sayfayı yenileyip yeniden deneyin.",
        )

    data = await _checkout_data(request, token, shopping, accounts)
    if isinstance(data, (HTMLResponse, RedirectResponse)):
        return data
    cart, addresses, billing_profile, billing_profile_error = data
    use_billing_profile = form.get("use_billing_profile") in {"on", "true", "1"}
    values: dict[str, object] = {
        "cart": cart,
        "addresses": addresses,
        "billing_profile": billing_profile,
        "billing_profile_error": billing_profile_error,
        "use_billing_profile": use_billing_profile,
        "can_checkout": bool(cart.items)
        and all(item.is_available for item in cart.items),
        "selected_address_id": form.get("shipping_address_id"),
        "selected_method": form.get("method", "Credit Card"),
        "selected_installment": form.get("installment_count", "1"),
        "coupon_code": form.get("coupon_code", ""),
    }

    if use_billing_profile and billing_profile is None:
        return _render_checkout(
            request,
            status_code=409,
            **values,
            error="Kayıtlı fatura profiliniz kullanılamıyor. Fatura bilgilerinizi kontrol edin veya profil seçimini kaldırın.",
        )
    if not cart.items:
        return _render_checkout(
            request,
            status_code=409,
            **values,
            error="Sepetiniz boş. Ödeme için önce koleksiyondan ürün ekleyin.",
        )
    if not all(item.is_available for item in cart.items):
        return _render_checkout(
            request,
            status_code=409,
            **values,
            error="Sepetinizde mevcut stokla karşılanamayan ürünler var. Miktarları güncelleyin.",
        )

    try:
        address_id = int(form.get("shipping_address_id", ""))
        if address_id < 1 or not any(
            address.address_id == address_id for address in addresses
        ):
            raise ValueError("Select one of your saved shipping addresses")
        method = form.get("method", "")
        if method not in ("Credit Card", "Debit Card", "Bank Transfer"):
            raise ValueError("Select a supported payment method")
        installment_count = int(form.get("installment_count", "1"))
        if installment_count not in _INSTALLMENT_OPTIONS:
            raise ValueError("Select a supported installment count")
        if method != "Credit Card" and installment_count != 1:
            raise ValueError("Installments are only available for credit cards")
        checkout_request = CheckoutRequest.model_validate(
            {
                "shipping_address_id": address_id,
                "coupon_code": form.get("coupon_code") or None,
                "use_billing_profile": use_billing_profile,
            }
        )
    except ValueError, ValidationError:
        return _render_checkout(
            request,
            status_code=422,
            **values,
            error="Teslimat adresi, ödeme yöntemi veya taksit seçimini kontrol edin.",
        )

    try:
        order_result = await orders.checkout(token, checkout_request)
    except UnauthorizedException:
        return _login_redirect("/checkout")
    except AppException as exc:
        return _render_checkout(
            request,
            status_code=exc.status_code,
            **values,
            error=_checkout_error_message(exc),
        )
    except Exception:
        logger.exception("Unable to create storefront order")
        return _render_checkout(
            request,
            status_code=503,
            **values,
            error="Siparişiniz oluşturulamadı. Sepetiniz değişmedi; lütfen yeniden deneyin.",
        )

    try:
        payment_request = CreatePaymentRequest(
            order_id=order_result.order.order_id,
            method=method,
            installment_count=installment_count,
        )
        payment_result = await payments.create_payment(
            token,
            payment_request,
            return_url=(
                f"{str(request.base_url).rstrip('/')}/account/orders/"
                f"{order_result.order.order_id}"
            ),
        )
    except AppException, HTTPException:
        logger.exception(
            "Order was created but the mock payment service could not start checkout",
            extra={"order_id": order_result.order.order_id},
        )
        return _render_checkout(
            request,
            status_code=502,
            cart=None,
            addresses=[],
            payment_error_order=order_result.order,
            error=(
                "Siparişiniz oluşturuldu ancak ödeme simülasyonu başlatılamadı. "
                "Siparişiniz beklemede; sipariş durumunu hesabınızdan kontrol edin."
            ),
        )
    except Exception:
        logger.exception(
            "Unexpected error while starting mock payment",
            extra={"order_id": order_result.order.order_id},
        )
        return _render_checkout(
            request,
            status_code=502,
            cart=None,
            addresses=[],
            payment_error_order=order_result.order,
            error=(
                "Siparişiniz oluşturuldu ancak ödeme simülasyonu başlatılamadı. "
                "Siparişiniz beklemede; sipariş durumunu hesabınızdan kontrol edin."
            ),
        )

    response = RedirectResponse(payment_result.gateway_redirect_url, status_code=303)
    response.headers["Cache-Control"] = "no-store"
    return response
