"""Same-origin, server-rendered cart and wishlist pages."""

import logging
from urllib.parse import parse_qs, quote

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import ValidationError

from ...api.dependencies import CatalogServiceDep, ReviewsServiceDep, ShoppingServiceDep
from ...schemas.comment import CreateCommentRequest
from ...schemas.shopping import (
    AddCartItemRequest,
    AddWishlistItemRequest,
    UpdateCartItemRequest,
)
from ...utils.exceptions.exceptions import AppException, UnauthorizedException
from .authentication import (
    ACCESS_COOKIE,
    _cookie_name,
    _csrf_is_valid,
    _origin_is_same_site,
)
from .pages import EMPTY_FORM_VALUE, _render

router = APIRouter(tags=["Website shopping"])
logger = logging.getLogger(__name__)
_FORM_LIMIT = 16_384
_SHOPPING_ERROR_MESSAGES = {
    "Cart not found": "Sepetiniz bulunamadı. Sayfayı yenileyip yeniden deneyin.",
    "Product variant not found": "Seçtiğiniz ürün seçeneği artık mevcut değil. Ürün sayfasından yeniden seçin.",
    "Product variant is inactive": "Bu ürün seçeneği artık satışta değil.",
    "Requested quantity exceeds available stock": "İstenen miktar mevcut stoktan fazla. Lütfen ürün miktarını azaltın.",
    "Cart item not found": "Sepetinizde bu ürün bulunamadı. Sayfayı yenileyip yeniden deneyin.",
    "Cart item could not be added": "Ürün sepete eklenemedi. Lütfen yeniden deneyin.",
    "Wishlist not found": "İstek listeniz bulunamadı. Sayfayı yenileyip yeniden deneyin.",
    "Wishlist or product variant not found": "İstek listenize eklemek istediğiniz ürün bulunamadı.",
    "Variant is already in the wishlist": "Bu kreasyon zaten istek listenizde.",
    "Wishlist item not found": "Bu kreasyon istek listenizde bulunamadı.",
}


def _shopping_error_message(exc: AppException) -> str:
    message = _SHOPPING_ERROR_MESSAGES.get(exc.detail)
    if message is not None:
        return message
    if exc.status_code == 404:
        return "İşlem yapmak istediğiniz kayıt bulunamadı. Sayfayı yenileyip yeniden deneyin."
    if exc.status_code == 409:
        return "İşlem stok veya alışveriş listesi kuralları nedeniyle tamamlanamadı. Bilgileri kontrol edip yeniden deneyin."
    if exc.status_code >= 500:
        return "İşlem şu anda tamamlanamadı. Lütfen daha sonra yeniden deneyin."
    return "İstek tamamlanamadı. Bilgileri kontrol edip yeniden deneyin."


def _private_render(
    request: Request, name: str, *, status_code: int = 200, **context: object
) -> HTMLResponse:
    response = _render(request, name, status_code=status_code, **context)
    response.headers["Cache-Control"] = "no-store"
    return response


def _login_redirect(return_path: str) -> RedirectResponse:
    safe_path = (
        return_path
        if return_path.startswith("/") and not return_path.startswith("//")
        else "/"
    )
    response = RedirectResponse(
        f"/web/auth/login?next_path={quote(safe_path, safe='/')}",
        status_code=303,
    )
    cookie_name = _cookie_name(ACCESS_COOKIE)
    response.delete_cookie(
        key=cookie_name,
        path="/",
        secure=cookie_name.startswith("__Host-"),
        httponly=True,
        samesite="lax",
    )
    response.headers["Cache-Control"] = "no-store"
    return response


async def _form_values(request: Request) -> dict[str, str]:
    if (
        request.headers.get("content-type", "").split(";", 1)[0].strip().casefold()
        != "application/x-www-form-urlencoded"
    ):
        return {}
    length = request.headers.get("content-length", "0")
    if length.isdigit() and int(length) > _FORM_LIMIT:
        return {}
    try:
        body = await request.body()
        if len(body) > _FORM_LIMIT:
            return {}
        values = parse_qs(
            body.decode("utf-8"), keep_blank_values=True, max_num_fields=8
        )
    except UnicodeDecodeError, ValueError:
        return {}
    return {name: entries[0] for name, entries in values.items() if entries}


def _csrf_token(request: Request, form: dict[str, str]) -> str:
    return form.get("csrf_token") or request.headers.get("x-csrf-token", "")


def _csrf_rejected(request: Request, page: str) -> HTMLResponse:
    return _private_render(
        request,
        f"pages/{page}.html",
        status_code=403,
        csrf_token=EMPTY_FORM_VALUE,
        cart=None,
        wishlist=None,
        notice=None,
        error="İstek doğrulanamadı. Sayfayı yenileyip yeniden deneyin.",
    )


async def _cart_page(
    request: Request,
    service: ShoppingServiceDep,
    token: str,
    *,
    notice: str | None = None,
    error: str | None = None,
    status_code: int = 200,
) -> HTMLResponse | RedirectResponse:
    try:
        cart = await service.cart_get(token)
    except UnauthorizedException:
        return _login_redirect("/cart")
    except Exception:
        logger.exception("Unable to load website cart")
        return _private_render(
            request,
            "pages/cart.html",
            status_code=503,
            cart=None,
            notice=notice,
            error=error or "Sepet şu anda yüklenemedi. Lütfen yeniden deneyin.",
        )
    return _private_render(
        request,
        "pages/cart.html",
        status_code=status_code,
        cart=cart,
        notice=notice,
        error=error,
    )


async def _wishlist_page(
    request: Request,
    service: ShoppingServiceDep,
    token: str,
    *,
    notice: str | None = None,
    error: str | None = None,
    status_code: int = 200,
) -> HTMLResponse | RedirectResponse:
    try:
        wishlist = await service.wishlist_get(token)
    except UnauthorizedException:
        return _login_redirect("/wishlist")
    except Exception:
        logger.exception("Unable to load website wishlist")
        return _private_render(
            request,
            "pages/wishlist.html",
            status_code=503,
            wishlist=None,
            notice=notice,
            error=error
            or "İstek listeniz şu anda yüklenemedi. Lütfen yeniden deneyin.",
        )
    return _private_render(
        request,
        "pages/wishlist.html",
        status_code=status_code,
        wishlist=wishlist,
        notice=notice,
        error=error,
    )


@router.get(
    "/cart", response_class=HTMLResponse, response_model=None, name="website-cart"
)
async def cart_page(
    request: Request, service: ShoppingServiceDep, added: bool = False
) -> HTMLResponse | RedirectResponse:
    token = request.cookies.get(_cookie_name(ACCESS_COOKIE))
    if not token:
        return _login_redirect("/cart")
    return await _cart_page(
        request,
        service,
        token,
        notice="Kreasyon sepete eklendi." if added else None,
    )


@router.post(
    "/cart/items",
    response_class=HTMLResponse,
    response_model=None,
    name="website-cart-add",
)
async def cart_item_add(
    request: Request, service: ShoppingServiceDep
) -> HTMLResponse | RedirectResponse:
    token = request.cookies.get(_cookie_name(ACCESS_COOKIE))
    if not token:
        return _login_redirect("/cart")
    form = await _form_values(request)
    if not _origin_is_same_site(request) or not _csrf_is_valid(
        request.cookies.get(_cookie_name("csrf_token")), _csrf_token(request, form)
    ):
        return _csrf_rejected(request, "cart")
    try:
        payload = AddCartItemRequest.model_validate(
            {
                "variant_id": form.get("variant_id", ""),
                "quantity": form.get("quantity", "1"),
            }
        )
        await service.cart_item_post(token, payload)
    except ValidationError:
        return await _cart_page(
            request,
            service,
            token,
            error="Varyant seçimini kontrol edin.",
            status_code=422,
        )
    except UnauthorizedException:
        return _login_redirect("/cart")
    except AppException as exc:
        if exc.status_code >= 500:
            logger.exception("Website cart service returned a server error")
        return await _cart_page(
            request,
            service,
            token,
            error=_shopping_error_message(exc),
            status_code=exc.status_code,
        )
    except Exception:
        logger.exception("Unable to add website cart item")
        return await _cart_page(
            request,
            service,
            token,
            error="Kreasyon sepete eklenemedi.",
            status_code=503,
        )
    return RedirectResponse("/cart?added=1", status_code=303)


@router.post(
    "/creations/{product_id}/reviews",
    response_class=HTMLResponse,
    response_model=None,
    name="website-review-create",
)
async def product_review_create(
    product_id: int,
    request: Request,
    catalog_service: CatalogServiceDep,
    reviews_service: ReviewsServiceDep,
) -> HTMLResponse | RedirectResponse:
    """Accept a same-origin customer review for a variant of this product."""
    return_path = f"/creations/{product_id}#reviews"
    token = request.cookies.get(_cookie_name(ACCESS_COOKIE))
    if not token:
        return _login_redirect(return_path)

    form = await _form_values(request)
    if not _origin_is_same_site(request) or not _csrf_is_valid(
        request.cookies.get(_cookie_name("csrf_token")), _csrf_token(request, form)
    ):
        return HTMLResponse(
            "İstek doğrulanamadı. Sayfayı yenileyip yeniden deneyin.",
            status_code=403,
        )

    try:
        detail = await catalog_service.products_detail_get(product_id)
    except AppException as exc:
        logger.info("Product review submitted for unavailable product")
        error = "failed" if exc.status_code >= 500 else "invalid"
        return RedirectResponse(
            f"/creations/{product_id}?review_error={error}#reviews", status_code=303
        )
    except Exception:
        logger.exception("Unable to verify product for review submission")
        return RedirectResponse(
            f"/creations/{product_id}?review_error=failed#reviews", status_code=303
        )

    try:
        variant_id = int(form.get("variant_id", ""))
        rating = int(form.get("rating", ""))
        text = form.get("text", "").strip()
        if len(text) > 2000 or not text:
            raise ValueError(
                "Review text is required and must be at most 2000 characters"
            )
        if not any(variant.variant_id == variant_id for variant in detail.variants):
            raise ValueError("Review variant does not belong to this product")
        payload = CreateCommentRequest(
            variant_id=variant_id,
            rating=rating,
            text=text,
        )
    except ValueError, ValidationError:
        return RedirectResponse(
            f"/creations/{product_id}?review_error=invalid#reviews", status_code=303
        )

    try:
        await reviews_service.create(token, payload)
    except UnauthorizedException:
        return _login_redirect(return_path)
    except AppException as exc:
        if exc.status_code >= 500:
            logger.exception("Review service returned a server error")
        error = (
            "purchase_required"
            if exc.detail == "A delivered purchase is required to review this product."
            else "duplicate"
            if exc.status_code == 409
            else "failed"
            if exc.status_code >= 500
            else "invalid"
        )
        return RedirectResponse(
            f"/creations/{product_id}?review_error={error}#reviews", status_code=303
        )
    except Exception:
        logger.exception("Unable to submit website review")
        return RedirectResponse(
            f"/creations/{product_id}?review_error=failed#reviews", status_code=303
        )

    return RedirectResponse(
        f"/creations/{product_id}?review_submitted=1#reviews", status_code=303
    )


@router.post(
    "/cart/items/{cart_item_id}/quantity",
    response_class=HTMLResponse,
    response_model=None,
    name="website-cart-quantity",
)
async def cart_quantity_update(
    cart_item_id: int, request: Request, service: ShoppingServiceDep
) -> HTMLResponse | RedirectResponse:
    token = request.cookies.get(_cookie_name(ACCESS_COOKIE))
    if not token:
        return _login_redirect("/cart")
    form = await _form_values(request)
    if not _origin_is_same_site(request) or not _csrf_is_valid(
        request.cookies.get(_cookie_name("csrf_token")), _csrf_token(request, form)
    ):
        return _csrf_rejected(request, "cart")
    try:
        payload = UpdateCartItemRequest.model_validate(
            {"quantity": form.get("quantity", "")}
        )
    except ValidationError:
        return await _cart_page(
            request, service, token, error="Miktar en az 1 olmalıdır.", status_code=422
        )
    try:
        result = await service.cart_item_patch(token, cart_item_id, payload)
    except UnauthorizedException:
        return _login_redirect("/cart")
    except AppException as exc:
        if exc.status_code >= 500:
            logger.exception("Website cart service returned a server error")
        return await _cart_page(
            request,
            service,
            token,
            error=_shopping_error_message(exc),
            status_code=exc.status_code,
        )
    except Exception:
        logger.exception("Unable to update website cart item")
        return await _cart_page(
            request,
            service,
            token,
            error="Miktar güncellenemedi. Lütfen yeniden deneyin.",
            status_code=503,
        )
    return await _cart_page(
        request,
        service,
        token,
        notice=f"Ürün miktarı {result.cart_item.quantity} olarak güncellendi.",
    )


@router.post(
    "/cart/items/{cart_item_id}/remove",
    response_class=HTMLResponse,
    response_model=None,
    name="website-cart-remove",
)
async def cart_item_remove(
    cart_item_id: int, request: Request, service: ShoppingServiceDep
) -> HTMLResponse | RedirectResponse:
    token = request.cookies.get(_cookie_name(ACCESS_COOKIE))
    if not token:
        return _login_redirect("/cart")
    form = await _form_values(request)
    if not _origin_is_same_site(request) or not _csrf_is_valid(
        request.cookies.get(_cookie_name("csrf_token")), _csrf_token(request, form)
    ):
        return _csrf_rejected(request, "cart")
    try:
        await service.cart_item_delete(token, cart_item_id)
    except UnauthorizedException:
        return _login_redirect("/cart")
    except AppException as exc:
        if exc.status_code >= 500:
            logger.exception("Website cart service returned a server error")
        return await _cart_page(
            request,
            service,
            token,
            error=_shopping_error_message(exc),
            status_code=exc.status_code,
        )
    except Exception:
        logger.exception("Unable to remove website cart item")
        return await _cart_page(
            request,
            service,
            token,
            error="Ürün sepetten çıkarılamadı. Lütfen yeniden deneyin.",
            status_code=503,
        )
    return await _cart_page(
        request, service, token, notice="Ürün sepetinizden kaldırıldı."
    )


@router.get(
    "/wishlist",
    response_class=HTMLResponse,
    response_model=None,
    name="website-wishlist",
)
async def wishlist_page(
    request: Request, service: ShoppingServiceDep, added: bool = False
) -> HTMLResponse | RedirectResponse:
    token = request.cookies.get(_cookie_name(ACCESS_COOKIE))
    if not token:
        return _login_redirect("/wishlist")
    return await _wishlist_page(
        request,
        service,
        token,
        notice="Kreasyon istek listenize eklendi." if added else None,
    )


@router.post(
    "/wishlist/items",
    response_class=HTMLResponse,
    response_model=None,
    name="website-wishlist-add",
)
async def wishlist_item_add(
    request: Request, service: ShoppingServiceDep
) -> HTMLResponse | RedirectResponse:
    token = request.cookies.get(_cookie_name(ACCESS_COOKIE))
    if not token:
        return _login_redirect("/wishlist")
    form = await _form_values(request)
    if not _origin_is_same_site(request) or not _csrf_is_valid(
        request.cookies.get(_cookie_name("csrf_token")), _csrf_token(request, form)
    ):
        return _csrf_rejected(request, "wishlist")
    try:
        payload = AddWishlistItemRequest.model_validate(
            {"variant_id": form.get("variant_id", "")}
        )
        await service.wishlist_item_post(token, payload)
    except ValidationError:
        return await _wishlist_page(
            request,
            service,
            token,
            error="Varyant seçimini kontrol edin.",
            status_code=422,
        )
    except UnauthorizedException:
        return _login_redirect("/wishlist")
    except AppException as exc:
        if exc.status_code >= 500:
            logger.exception("Website wishlist service returned a server error")
        return await _wishlist_page(
            request,
            service,
            token,
            error=_shopping_error_message(exc),
            status_code=exc.status_code,
        )
    except Exception:
        logger.exception("Unable to add website wishlist item")
        return await _wishlist_page(
            request,
            service,
            token,
            error="Kreasyon istek listesine eklenemedi.",
            status_code=503,
        )
    return RedirectResponse("/wishlist?added=1", status_code=303)


@router.post(
    "/wishlist/items/{wishlist_item_id}/remove",
    response_class=HTMLResponse,
    response_model=None,
    name="website-wishlist-remove",
)
async def wishlist_item_remove(
    wishlist_item_id: int, request: Request, service: ShoppingServiceDep
) -> HTMLResponse | RedirectResponse:
    token = request.cookies.get(_cookie_name(ACCESS_COOKIE))
    if not token:
        return _login_redirect("/wishlist")
    form = await _form_values(request)
    if not _origin_is_same_site(request) or not _csrf_is_valid(
        request.cookies.get(_cookie_name("csrf_token")), _csrf_token(request, form)
    ):
        return _csrf_rejected(request, "wishlist")
    try:
        await service.wishlist_item_delete(token, wishlist_item_id)
    except UnauthorizedException:
        return _login_redirect("/wishlist")
    except AppException as exc:
        if exc.status_code >= 500:
            logger.exception("Website wishlist service returned a server error")
        return await _wishlist_page(
            request,
            service,
            token,
            error=_shopping_error_message(exc),
            status_code=exc.status_code,
        )
    except Exception:
        logger.exception("Unable to remove website wishlist item")
        return await _wishlist_page(
            request,
            service,
            token,
            error="Ürün istek listesinden çıkarılamadı. Lütfen yeniden deneyin.",
            status_code=503,
        )
    return await _wishlist_page(
        request, service, token, notice="Kreasyon istek listenizden kaldırıldı."
    )
