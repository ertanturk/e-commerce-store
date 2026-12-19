"""Authenticated server-rendered administration workflows."""

import json
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal, cast, overload
from urllib.parse import urlencode

from fastapi import APIRouter, Query, Request
from fastapi import Path as PathParameter
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError

from ...api.dependencies import (
    AccountsServiceDep,
    CatalogServiceDep,
    OrdersServiceDep,
    PromotionsServiceDep,
    ReviewsServiceDep,
)
from ...schemas.catalog import (
    CategoryListQuery,
    CategoryTreeResponse,
    CreateCategoryRequest,
    CreateImageRequest,
    CreateProductRequest,
    CreateVariantRequest,
    ProductListQuery,
    UpdateCategoryRequest,
    UpdateProductRequest,
    UpdateVariantRequest,
)
from ...schemas.comment import CommentListQuery, UpdateCommentRequest
from ...schemas.common import CommentStatus, DiscountType, OrderStatus
from ...schemas.coupon import (
    CouponListItemResponse,
    CouponListQuery,
    CreateCouponRequest,
    UpdateCouponRequest,
)
from ...schemas.order import OrderListQuery, UpdateOrderStatusRequest
from ...utils.exceptions.exceptions import (
    AppException,
    NotFoundException,
    UnauthorizedException,
)
from .authentication import (
    ACCESS_COOKIE,
    CSRF_COOKIE,
    _cookie_name,
    _csrf_form_token,
    _csrf_is_valid,
    _form_values,
    _origin_is_same_site,
)

router = APIRouter(prefix="/admin", tags=["Website administration"])
logger = logging.getLogger(__name__)
BASE_DIR = Path(__file__).resolve().parents[1]
STATUS_LABELS = {
    "Pending": "Beklemede",
    "Approved": "Onaylandı",
    "Rejected": "Reddedildi",
    "Paid": "Ödendi",
    "Preparing": "Hazırlanıyor",
    "Shipped": "Kargoya verildi",
    "Delivered": "Teslim edildi",
    "Cancelled": "İptal edildi",
    "Returned": "İade edildi",
    "Refunded": "Geri ödendi",
    "Active": "Aktif",
    "Inactive": "Pasif",
    "Enabled": "Etkin",
    "Paused": "Duraklatıldı",
    "Succeeded": "Başarılı",
    "Failed": "Başarısız",
    "Percentage": "Yüzde",
    "Fixed Amount": "Sabit tutar",
    "Credit Card": "Kredi kartı",
    "Card": "Kart",
    "Charge": "Ödeme",
    "Refund": "İade",
    "Individual": "Bireysel",
    "Corporate": "Kurumsal",
}
ADMIN_ACTION_ERRORS = {
    "Category slug is already in use": "Bu URL kısa adı başka bir kategori tarafından kullanılıyor.",
    "Category parent would create a cycle": "Bir kategori kendisinin alt kategorisi olamaz.",
    "Category has subcategories or products attached": "Alt kategorileri veya ürünleri bulunan kategori silinemez.",
    "Category has dependent catalog records": "Katalog kayıtlarına bağlı kategori silinemez.",
    "Category update conflicts with existing data": "Kategori, mevcut kayıtlarla çakıştığı için güncellenemedi.",
    "Parent category not found": "Seçilen üst kategori bulunamadı. Sayfayı yenileyip tekrar deneyin.",
    "Category not found": "Kategori bulunamadı. Sayfayı yenileyip tekrar deneyin.",
    "Product slug is already in use": "Bu URL kısa adı başka bir ürün tarafından kullanılıyor.",
    "Product slug, SKU, or variant already exists": "Ürün bilgileri veya varyantı mevcut bir kayıtla çakışıyor.",
    "Product has historical orders and cannot be deleted": "Sipariş geçmişi bulunan ürün silinemez.",
    "Product not found": "Ürün bulunamadı. Sayfayı yenileyip tekrar deneyin.",
    "Variant SKU or product options already exist": "Bu stok kodu veya varyant seçenekleri zaten kullanılıyor.",
    "Cannot delete the last variant or a variant with existing orders": "Son varyant veya sipariş geçmişi bulunan bir varyant silinemez.",
    "Variant has existing orders": "Sipariş geçmişi bulunan varyant silinemez.",
    "Variant not found": "Varyant bulunamadı. Sayfayı yenileyip tekrar deneyin.",
    "discount_price must be less than base_price": "İndirimli fiyat, liste fiyatından düşük olmalıdır.",
    "Image variant does not belong to the product": "Seçilen varyant bu ürüne ait değil.",
    "Image conflicts with a product constraint": "Görsel bilgileri ürün kurallarıyla çakışıyor.",
    "Image not found": "Görsel bulunamadı. Sayfayı yenileyip tekrar deneyin.",
    "Coupon code is already in use": "Bu kupon kodu zaten kullanılıyor.",
    "Coupon code or constraints are invalid": "Kupon kodunu ve kampanya koşullarını kontrol edin.",
    "Coupon code cannot change after redemption": "Kullanılmış bir kuponun kodu değiştirilemez.",
    "Percentage discount cannot exceed 100": "Yüzde indirimi %100'ü aşamaz.",
    "valid_until must be later than valid_from": "Bitiş tarihi başlangıç tarihinden sonra olmalıdır.",
    "Coupon update conflicts with usage or coupon rules": "Kupon, kullanım durumu veya kampanya kurallarıyla çakışıyor.",
    "Coupon not found": "Kupon bulunamadı. Sayfayı yenileyip tekrar deneyin.",
    "Order cannot be cancelled in its current status": "Bu durumdaki sipariş iptal edilemez.",
    "Invalid order status transition": "Bu sipariş için seçilen durum geçişine izin verilmiyor.",
    "Order not found": "Sipariş bulunamadı. Sayfayı yenileyip tekrar deneyin.",
    "Review not found": "Yorum bulunamadı. Sayfayı yenileyip tekrar deneyin.",
    "Review could not be updated": "Yorum durumu güncellenemedi.",
    "Review update conflicts with existing data": "Yorum durumu mevcut verilerle çakıştığı için güncellenemedi.",
}
ADMIN_ACTION_ERROR_FALLBACKS = {
    401: "Oturumunuzun süresi dolmuş. Yeniden giriş yapıp tekrar deneyin.",
    403: "Bu işlem için yetkiniz bulunmuyor.",
    404: "İstenen kayıt bulunamadı. Sayfayı yenileyip tekrar deneyin.",
    409: "Bu işlem mevcut kayıtlar veya sipariş geçmişi nedeniyle tamamlanamıyor.",
}
COMMENT_STATUSES: tuple[CommentStatus, ...] = ("Pending", "Approved", "Rejected")
ORDER_STATUSES: tuple[OrderStatus, ...] = (
    "Pending",
    "Paid",
    "Preparing",
    "Shipped",
    "Delivered",
    "Cancelled",
    "Returned",
    "Refunded",
)
templates = Jinja2Templates(directory=BASE_DIR / "templates")


def _log_admin_service_error(exc: AppException) -> None:
    if exc.status_code >= 500:
        logger.error(
            "Admin service returned a server error",
            exc_info=(type(exc), exc, exc.__traceback__),
            extra={
                "event": "admin.service_error",
                "context": {"status_code": exc.status_code},
            },
        )


async def _admin_token(
    request: Request, accounts_service: AccountsServiceDep
) -> tuple[str | None, HTMLResponse | RedirectResponse | None]:
    """Validate the browser bearer token and enforce the Admin role."""
    token = request.cookies.get(_cookie_name(ACCESS_COOKIE))
    if not token:
        return None, _login_redirect(request)

    try:
        profile = await accounts_service.me_get(token)
    except UnauthorizedException:
        return None, _login_redirect(request)
    except AppException as exc:
        _log_admin_service_error(exc)
        return None, _render(request, "admin/error.html", status_code=503)

    if profile.person.role != "Admin":
        return None, _render(request, "admin/forbidden.html", status_code=403)
    return token, None


def _login_redirect(request: Request) -> RedirectResponse:
    next_path = request.url.path
    if not next_path.startswith("/") or next_path.startswith("//") or "\\" in next_path:
        next_path = "/admin"
    response = RedirectResponse(
        f"/web/auth/login?{urlencode({'next_path': next_path})}", status_code=303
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


def _render(
    request: Request,
    name: str,
    *,
    status_code: int = 200,
    **context: object,
) -> HTMLResponse:
    response = templates.TemplateResponse(
        request=request,
        name=name,
        context={
            "request": request,
            "csrf_token": _csrf_form_token(request),
            "status_labels": STATUS_LABELS,
            "field_labels": {
                "first_name": "Ad",
                "last_name": "Soyad",
                "full_name": "Ad soyad",
                "title": "Adres başlığı",
                "recipient_name": "Alıcı adı",
                "recipient_phone": "Alıcı telefonu",
                "customer_type": "Müşteri türü",
                "billing_address": "Fatura adresi",
                "address": "Adres",
                "address_line": "Adres satırı",
                "address_line_1": "Adres satırı 1",
                "address_line_2": "Adres satırı 2",
                "apartment": "Daire",
                "door_number": "Kapı numarası",
                "city": "İl",
                "province": "İl",
                "district": "İlçe",
                "neighborhood": "Mahalle",
                "street": "Sokak",
                "building_no": "Bina numarası",
                "apartment_no": "Daire numarası",
                "state": "Bölge",
                "country": "Ülke",
                "postal_code": "Posta kodu",
                "zip_code": "Posta kodu",
                "phone": "Telefon",
                "email": "E-posta",
                "company": "Şirket",
                "tax_office": "Vergi dairesi",
                "tax_number": "Vergi numarası",
                "tc_no": "T.C. kimlik numarası",
            },
            "weekday_labels": {
                "Mon": "Pzt",
                "Tue": "Sal",
                "Wed": "Çar",
                "Thu": "Per",
                "Fri": "Cum",
                "Sat": "Cmt",
                "Sun": "Paz",
            },
            "notice": request.query_params.get("notice"),
            "error": request.query_params.get("error"),
            **context,
        },
        status_code=status_code,
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    return response


def _flatten_categories(
    categories: list[CategoryTreeResponse],
) -> list[tuple[int, str]]:
    flattened: list[tuple[int, str]] = []

    def visit(items: list[CategoryTreeResponse], depth: int = 0) -> None:
        for category in items:
            flattened.append((category.category_id, f"{'— ' * depth}{category.name}"))
            visit(category.children, depth + 1)

    visit(categories)
    return flattened


@overload
def _form_int(form: dict[str, str], name: str) -> int: ...


@overload
def _form_int(
    form: dict[str, str], name: str, *, optional: Literal[True]
) -> int | None: ...


def _form_int(form: dict[str, str], name: str, *, optional: bool = False) -> int | None:
    value = form.get(name, "").strip()
    return int(value) if value else None if optional else 0


@overload
def _form_decimal(form: dict[str, str], name: str) -> Decimal: ...


@overload
def _form_decimal(
    form: dict[str, str], name: str, *, optional: Literal[True]
) -> Decimal | None: ...


def _form_decimal(
    form: dict[str, str], name: str, *, optional: bool = False
) -> Decimal | None:
    value = form.get(name, "").strip()
    return Decimal(value) if value else None if optional else Decimal(0)


def _form_discount_type(form: dict[str, str]) -> DiscountType:
    return cast(DiscountType, form.get("discount_type", "Percentage"))


def _form_datetime(form: dict[str, str], name: str) -> datetime:
    value = form.get(name, "").strip()
    if not value:
        raise ValueError("Required date is missing")
    parsed = datetime.fromisoformat(value)
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed


def _admin_redirect(
    path: str, *, notice: str | None = None, error: str | None = None
) -> RedirectResponse:
    values = {
        key: value for key, value in (("notice", notice), ("error", error)) if value
    }
    suffix = f"?{urlencode(values)}" if values else ""
    return RedirectResponse(f"{path}{suffix}", status_code=303)


async def _run_admin_action(
    request: Request,
    accounts_service: AccountsServiceDep,
    path: str,
    action: Callable[[str, dict[str, str]], Awaitable[object]],
    success_message: str,
) -> HTMLResponse | RedirectResponse:
    token, denied = await _admin_token(request, accounts_service)
    if denied is not None:
        return denied
    if token is None:
        return _login_redirect(request)
    form = await _form_values(request)
    cookie = request.cookies.get(_cookie_name(CSRF_COOKIE))
    submitted = request.headers.get("x-csrf-token") or form.get("csrf_token", "")
    if not _origin_is_same_site(request) or not _csrf_is_valid(cookie, submitted):
        return _render(
            request,
            "admin/error.html",
            status_code=403,
            error="Formun süresi doldu veya güvenlik doğrulaması başarısız oldu. Sayfayı yenileyip tekrar deneyin.",
        )
    try:
        await action(token, form)
    except ValidationError, ValueError:
        return _admin_redirect(
            path, error="Zorunlu alanları ve girdiğiniz değerleri kontrol edin."
        )
    except AppException as exc:
        _log_admin_service_error(exc)
        message = ADMIN_ACTION_ERRORS.get(exc.detail)
        if message is None:
            message = ADMIN_ACTION_ERROR_FALLBACKS.get(
                exc.status_code,
                "Değişiklik kaydedilemedi. Girdiğiniz bilgileri kontrol edip tekrar deneyin."
                if exc.status_code < 500
                else "Değişiklik kaydedilemedi. Lütfen tekrar deneyin.",
            )
        return _admin_redirect(path, error=message)
    except Exception:
        logger.exception("Admin form action failed")
        return _admin_redirect(path, error="Değişiklik kaydedilemedi.")
    return _admin_redirect(path, notice=success_message)


def _coupon_is_current(coupon: CouponListItemResponse, now: datetime) -> bool:
    starts = coupon.valid_from
    ends = coupon.valid_until
    if starts.tzinfo is None:
        starts = starts.replace(tzinfo=UTC)
    if ends.tzinfo is None:
        ends = ends.replace(tzinfo=UTC)
    return coupon.is_active and starts <= now < ends


@router.get("", response_class=HTMLResponse, response_model=None, name="admin-overview")
@router.get(
    "/", response_class=HTMLResponse, response_model=None, include_in_schema=False
)
async def overview(
    request: Request,
    accounts_service: AccountsServiceDep,
    catalog_service: CatalogServiceDep,
    orders_service: OrdersServiceDep,
    promotions_service: PromotionsServiceDep,
) -> HTMLResponse | RedirectResponse:
    token, denied = await _admin_token(request, accounts_service)
    if denied is not None:
        return denied
    if token is None:
        return _login_redirect(request)
    try:
        orders = await orders_service.list(token, OrderListQuery(page=1, limit=5))
        sales = await orders_service.admin_sales_summary(token)
        categories = await catalog_service.categories_get(
            CategoryListQuery(include_inactive=True), raw_token=token
        )
        coupons = await promotions_service.coupons_get(
            token, CouponListQuery(is_active=True, page=1, limit=100)
        )
        coupon_items = list(coupons.items)
        for coupon_page in range(2, coupons.pagination.total_pages + 1):
            next_page = await promotions_service.coupons_get(
                token,
                CouponListQuery(is_active=True, page=coupon_page, limit=100),
            )
            coupon_items.extend(next_page.items)
    except AppException as exc:
        _log_admin_service_error(exc)
        return _render(request, "admin/error.html", status_code=503)
    now = datetime.now(UTC)
    active_coupons = [
        coupon for coupon in coupon_items if _coupon_is_current(coupon, now)
    ]
    max_daily_revenue = max(
        (Decimal(str(day.revenue)) for day in sales.daily_sales),
        default=Decimal(0),
    )
    return _render(
        request,
        "admin/overview.html",
        orders=orders.items,
        sales=sales,
        max_daily_revenue=max_daily_revenue or Decimal(1),
        active_coupons=active_coupons[:5],
        active_coupon_count=len(active_coupons),
        categories=categories.categories,
        category_count=len(_flatten_categories(categories.categories)),
    )


@router.get(
    "/orders", response_class=HTMLResponse, response_model=None, name="admin-orders"
)
async def order_list(
    request: Request,
    accounts_service: AccountsServiceDep,
    orders_service: OrdersServiceDep,
    page: Annotated[int, Query(ge=1, le=10_000)] = 1,
    status: str | None = None,
) -> HTMLResponse | RedirectResponse:
    token, denied = await _admin_token(request, accounts_service)
    if denied is not None:
        return denied
    if token is None:
        return _login_redirect(request)
    status_filter = status if status in ORDER_STATUSES else None
    try:
        result = await orders_service.list(
            token, OrderListQuery(page=page, limit=25, status=status_filter)
        )
    except AppException as exc:
        _log_admin_service_error(exc)
        return _render(request, "admin/error.html", status_code=503)
    return _render(
        request,
        "admin/orders.html",
        orders=result.items,
        pagination=result.pagination,
        selected_status=status_filter or "",
    )


@router.get(
    "/orders/{order_id}",
    response_class=HTMLResponse,
    response_model=None,
    name="admin-order",
)
async def order_detail(
    order_id: Annotated[int, PathParameter(ge=1)],
    request: Request,
    accounts_service: AccountsServiceDep,
    orders_service: OrdersServiceDep,
) -> HTMLResponse | RedirectResponse:
    token, denied = await _admin_token(request, accounts_service)
    if denied is not None:
        return denied
    if token is None:
        return _login_redirect(request)
    try:
        result = await orders_service.get(token, order_id)
    except NotFoundException:
        return _render(request, "admin/not_found.html", status_code=404)
    except AppException as exc:
        _log_admin_service_error(exc)
        return _render(request, "admin/error.html", status_code=503)
    try:
        shipping_snapshot = json.loads(result.order.shipping_address_snapshot)
    except TypeError, json.JSONDecodeError:
        shipping_snapshot = {}
    try:
        billing_snapshot = json.loads(result.order.billing_snapshot)
    except TypeError, json.JSONDecodeError:
        billing_snapshot = {}
    return _render(
        request,
        "admin/order_detail.html",
        detail=result,
        shipping_snapshot=shipping_snapshot,
        billing_snapshot=billing_snapshot,
    )


@router.post("/orders/{order_id}/status", response_model=None)
async def order_status_update(
    order_id: Annotated[int, PathParameter(ge=1)],
    request: Request,
    accounts_service: AccountsServiceDep,
    orders_service: OrdersServiceDep,
) -> HTMLResponse | RedirectResponse:
    path = f"/admin/orders/{order_id}"

    async def action(token: str, form: dict[str, str]) -> object:
        status = form.get("status", "")
        if status not in ORDER_STATUSES:
            raise ValueError("Invalid order status")
        return await orders_service.update_status(
            token,
            order_id,
            UpdateOrderStatusRequest(status=status),
        )

    return await _run_admin_action(
        request, accounts_service, path, action, "Sipariş durumu güncellendi."
    )


@router.get(
    "/comments",
    response_class=HTMLResponse,
    response_model=None,
    name="admin-comments",
)
async def comment_list(
    request: Request,
    accounts_service: AccountsServiceDep,
    reviews_service: ReviewsServiceDep,
    page: Annotated[int, Query(ge=1, le=10_000)] = 1,
    status: str = "Pending",
) -> HTMLResponse | RedirectResponse:
    token, denied = await _admin_token(request, accounts_service)
    if denied is not None:
        return denied
    if token is None:
        return _login_redirect(request)

    selected_status: CommentStatus = status if status in COMMENT_STATUSES else "Pending"
    try:
        result = await reviews_service.list(
            CommentListQuery(status=selected_status, page=page, limit=25),
            raw_token=token,
        )
    except AppException as exc:
        _log_admin_service_error(exc)
        return _render(request, "admin/error.html", status_code=503)
    return _render(
        request,
        "admin/comments.html",
        comments=result.items,
        pagination=result.pagination,
        selected_status=selected_status,
    )


@router.post("/comments/{comment_id}/status", response_model=None)
async def comment_status_update(
    comment_id: Annotated[int, PathParameter(ge=1)],
    request: Request,
    accounts_service: AccountsServiceDep,
    reviews_service: ReviewsServiceDep,
) -> HTMLResponse | RedirectResponse:
    async def action(token: str, form: dict[str, str]) -> object:
        status = form.get("status", "")
        if status not in ("Approved", "Rejected"):
            raise ValueError("Invalid review status")
        return await reviews_service.update(
            token,
            comment_id,
            UpdateCommentRequest(status=status),
        )

    return await _run_admin_action(
        request,
        accounts_service,
        "/admin/comments",
        action,
        "Yorum durumu güncellendi.",
    )


@router.get(
    "/products", response_class=HTMLResponse, response_model=None, name="admin-products"
)
async def product_list(
    request: Request,
    accounts_service: AccountsServiceDep,
    catalog_service: CatalogServiceDep,
    page: Annotated[int, Query(ge=1, le=10_000)] = 1,
    search: Annotated[str | None, Query(max_length=100)] = None,
    include_inactive: bool = True,
) -> HTMLResponse | RedirectResponse:
    token, denied = await _admin_token(request, accounts_service)
    if denied is not None:
        return denied
    if token is None:
        return _login_redirect(request)
    try:
        result = await catalog_service.products_get(
            ProductListQuery(
                page=page,
                limit=25,
                search=search,
                include_inactive=include_inactive,
            ),
            raw_token=token,
        )
        categories = await catalog_service.categories_get(
            CategoryListQuery(include_inactive=True), raw_token=token
        )
    except AppException as exc:
        _log_admin_service_error(exc)
        return _render(request, "admin/error.html", status_code=503)
    return _render(
        request,
        "admin/products.html",
        products=result.items,
        pagination=result.pagination,
        category_choices=_flatten_categories(categories.categories),
        search=search or "",
        include_inactive=include_inactive,
    )


@router.get(
    "/products/{product_id}",
    response_class=HTMLResponse,
    response_model=None,
    name="admin-product",
)
async def product_detail(
    product_id: Annotated[int, PathParameter(ge=1)],
    request: Request,
    accounts_service: AccountsServiceDep,
    catalog_service: CatalogServiceDep,
) -> HTMLResponse | RedirectResponse:
    token, denied = await _admin_token(request, accounts_service)
    if denied is not None:
        return denied
    if token is None:
        return _login_redirect(request)
    try:
        result = await catalog_service.products_detail_get(product_id, raw_token=token)
        categories = await catalog_service.categories_get(
            CategoryListQuery(include_inactive=True), raw_token=token
        )
    except NotFoundException:
        return _render(request, "admin/not_found.html", status_code=404)
    except AppException as exc:
        _log_admin_service_error(exc)
        return _render(request, "admin/error.html", status_code=503)
    return _render(
        request,
        "admin/product_detail.html",
        detail=result,
        category_choices=_flatten_categories(categories.categories),
    )


@router.get(
    "/categories",
    response_class=HTMLResponse,
    response_model=None,
    name="admin-categories",
)
async def category_list(
    request: Request,
    accounts_service: AccountsServiceDep,
    catalog_service: CatalogServiceDep,
) -> HTMLResponse | RedirectResponse:
    token, denied = await _admin_token(request, accounts_service)
    if denied is not None:
        return denied
    if token is None:
        return _login_redirect(request)
    try:
        result = await catalog_service.categories_get(
            CategoryListQuery(include_inactive=True), raw_token=token
        )
    except AppException as exc:
        _log_admin_service_error(exc)
        return _render(request, "admin/error.html", status_code=503)
    return _render(
        request,
        "admin/categories.html",
        categories=result.categories,
        category_choices=_flatten_categories(result.categories),
    )


@router.post("/categories", response_model=None)
async def category_create(
    request: Request,
    accounts_service: AccountsServiceDep,
    catalog_service: CatalogServiceDep,
) -> HTMLResponse | RedirectResponse:
    async def action(token: str, form: dict[str, str]) -> object:
        return await catalog_service.categories_post(
            token,
            CreateCategoryRequest(
                parent_id=_form_int(form, "parent_id", optional=True),
                name=form.get("name", "").strip(),
                slug=form.get("slug", "").strip(),
                description=form.get("description", "").strip() or None,
                is_active=form.get("is_active", "true") == "true",
            ),
        )

    return await _run_admin_action(
        request, accounts_service, "/admin/categories", action, "Kategori oluşturuldu."
    )


@router.post("/categories/{category_id}", response_model=None)
async def category_update(
    category_id: Annotated[int, PathParameter(ge=1)],
    request: Request,
    accounts_service: AccountsServiceDep,
    catalog_service: CatalogServiceDep,
) -> HTMLResponse | RedirectResponse:
    async def action(token: str, form: dict[str, str]) -> object:
        return await catalog_service.categories_patch(
            token,
            category_id,
            UpdateCategoryRequest(
                parent_id=_form_int(form, "parent_id", optional=True),
                name=form.get("name", "").strip(),
                slug=form.get("slug", "").strip(),
                description=form.get("description", "").strip() or None,
                is_active=form.get("is_active", "false") == "true",
            ),
        )

    return await _run_admin_action(
        request,
        accounts_service,
        "/admin/categories",
        action,
        "Kategori güncellendi.",
    )


@router.post("/categories/{category_id}/delete", response_model=None)
async def category_delete(
    category_id: Annotated[int, PathParameter(ge=1)],
    request: Request,
    accounts_service: AccountsServiceDep,
    catalog_service: CatalogServiceDep,
) -> HTMLResponse | RedirectResponse:
    async def action(token: str, _form: dict[str, str]) -> object:
        return await catalog_service.categories_delete(token, category_id)

    return await _run_admin_action(
        request,
        accounts_service,
        "/admin/categories",
        action,
        "Kategori silindi.",
    )


@router.post("/products", response_model=None)
async def product_create(
    request: Request,
    accounts_service: AccountsServiceDep,
    catalog_service: CatalogServiceDep,
) -> HTMLResponse | RedirectResponse:
    async def action(token: str, form: dict[str, str]) -> object:
        variant = CreateVariantRequest(
            color=form.get("color", "").strip() or None,
            size=form.get("size", "").strip() or None,
            base_price=_form_decimal(form, "base_price"),
            discount_price=_form_decimal(form, "discount_price", optional=True),
            kdv_rate=_form_decimal(form, "kdv_rate"),
            sku=form.get("sku", "").strip(),
            stock=_form_int(form, "stock"),
        )
        return await catalog_service.products_post(
            token,
            CreateProductRequest(
                category_id=_form_int(form, "category_id"),
                name=form.get("name", "").strip(),
                slug=form.get("slug", "").strip(),
                description=form.get("description", "").strip() or None,
                is_active=form.get("is_active", "true") == "true",
                variants=[variant],
            ),
        )

    return await _run_admin_action(
        request, accounts_service, "/admin/products", action, "Ürün oluşturuldu."
    )


@router.post("/products/{product_id}", response_model=None)
async def product_update(
    product_id: Annotated[int, PathParameter(ge=1)],
    request: Request,
    accounts_service: AccountsServiceDep,
    catalog_service: CatalogServiceDep,
) -> HTMLResponse | RedirectResponse:
    path = f"/admin/products/{product_id}"

    async def action(token: str, form: dict[str, str]) -> object:
        return await catalog_service.products_patch(
            token,
            product_id,
            UpdateProductRequest(
                category_id=_form_int(form, "category_id"),
                name=form.get("name", "").strip(),
                slug=form.get("slug", "").strip(),
                description=form.get("description", "").strip() or None,
                is_active=form.get("is_active", "false") == "true",
            ),
        )

    return await _run_admin_action(
        request, accounts_service, path, action, "Ürün güncellendi."
    )


@router.post("/products/{product_id}/delete", response_model=None)
async def product_delete(
    product_id: Annotated[int, PathParameter(ge=1)],
    request: Request,
    accounts_service: AccountsServiceDep,
    catalog_service: CatalogServiceDep,
) -> HTMLResponse | RedirectResponse:
    async def action(token: str, _form: dict[str, str]) -> object:
        return await catalog_service.products_delete(token, product_id)

    return await _run_admin_action(
        request, accounts_service, "/admin/products", action, "Ürün silindi."
    )


@router.post("/products/{product_id}/variants", response_model=None)
async def variant_create(
    product_id: Annotated[int, PathParameter(ge=1)],
    request: Request,
    accounts_service: AccountsServiceDep,
    catalog_service: CatalogServiceDep,
) -> HTMLResponse | RedirectResponse:
    path = f"/admin/products/{product_id}"

    async def action(token: str, form: dict[str, str]) -> object:
        return await catalog_service.variants_post(
            token,
            product_id,
            CreateVariantRequest(
                color=form.get("color", "").strip() or None,
                size=form.get("size", "").strip() or None,
                base_price=_form_decimal(form, "base_price"),
                discount_price=_form_decimal(form, "discount_price", optional=True),
                kdv_rate=_form_decimal(form, "kdv_rate"),
                sku=form.get("sku", "").strip(),
                stock=_form_int(form, "stock"),
            ),
        )

    return await _run_admin_action(
        request, accounts_service, path, action, "Varyant eklendi."
    )


@router.post("/products/{product_id}/variants/{variant_id}", response_model=None)
async def variant_update(
    product_id: Annotated[int, PathParameter(ge=1)],
    variant_id: Annotated[int, PathParameter(ge=1)],
    request: Request,
    accounts_service: AccountsServiceDep,
    catalog_service: CatalogServiceDep,
) -> HTMLResponse | RedirectResponse:
    path = f"/admin/products/{product_id}"

    async def action(token: str, form: dict[str, str]) -> object:
        return await catalog_service.variants_patch(
            token,
            product_id,
            variant_id,
            UpdateVariantRequest(
                color=form.get("color", "").strip() or None,
                size=form.get("size", "").strip() or None,
                base_price=_form_decimal(form, "base_price"),
                discount_price=_form_decimal(form, "discount_price", optional=True),
                kdv_rate=_form_decimal(form, "kdv_rate"),
                sku=form.get("sku", "").strip(),
                stock=_form_int(form, "stock"),
                is_active=form.get("is_active", "false") == "true",
            ),
        )

    return await _run_admin_action(
        request, accounts_service, path, action, "Varyant güncellendi."
    )


@router.post("/products/{product_id}/variants/{variant_id}/delete", response_model=None)
async def variant_delete(
    product_id: Annotated[int, PathParameter(ge=1)],
    variant_id: Annotated[int, PathParameter(ge=1)],
    request: Request,
    accounts_service: AccountsServiceDep,
    catalog_service: CatalogServiceDep,
) -> HTMLResponse | RedirectResponse:
    path = f"/admin/products/{product_id}"

    async def action(token: str, _form: dict[str, str]) -> object:
        return await catalog_service.variants_delete(token, product_id, variant_id)

    return await _run_admin_action(
        request, accounts_service, path, action, "Varyant silindi."
    )


@router.post("/products/{product_id}/images", response_model=None)
async def image_create(
    product_id: Annotated[int, PathParameter(ge=1)],
    request: Request,
    accounts_service: AccountsServiceDep,
    catalog_service: CatalogServiceDep,
) -> HTMLResponse | RedirectResponse:
    path = f"/admin/products/{product_id}"

    async def action(token: str, form: dict[str, str]) -> object:
        return await catalog_service.images_post(
            token,
            product_id,
            CreateImageRequest(
                variant_id=_form_int(form, "variant_id", optional=True),
                image_url=form.get("image_url", "").strip(),
                alt_text=form.get("alt_text", "").strip() or None,
                display_order=_form_int(form, "display_order"),
                is_primary=form.get("is_primary", "false") == "true",
            ),
        )

    return await _run_admin_action(
        request, accounts_service, path, action, "Görsel eklendi."
    )


@router.post("/products/{product_id}/images/{image_id}/delete", response_model=None)
async def image_delete(
    product_id: Annotated[int, PathParameter(ge=1)],
    image_id: Annotated[int, PathParameter(ge=1)],
    request: Request,
    accounts_service: AccountsServiceDep,
    catalog_service: CatalogServiceDep,
) -> HTMLResponse | RedirectResponse:
    path = f"/admin/products/{product_id}"

    async def action(token: str, _form: dict[str, str]) -> object:
        return await catalog_service.images_delete(token, product_id, image_id)

    return await _run_admin_action(
        request, accounts_service, path, action, "Görsel silindi."
    )


@router.get("/coupons", response_class=HTMLResponse, response_model=None)
async def coupon_list(
    request: Request,
    accounts_service: AccountsServiceDep,
    promotions_service: PromotionsServiceDep,
    page: Annotated[int, Query(ge=1, le=10_000)] = 1,
    is_active: str | None = None,
) -> HTMLResponse | RedirectResponse:
    token, denied = await _admin_token(request, accounts_service)
    if denied is not None:
        return denied
    if token is None:
        return _login_redirect(request)
    active_filter = {"true": True, "false": False}.get((is_active or "").casefold())
    try:
        result = await promotions_service.coupons_get(
            token, CouponListQuery(page=page, limit=25, is_active=active_filter)
        )
    except AppException as exc:
        _log_admin_service_error(exc)
        return _render(request, "admin/error.html", status_code=503)
    return _render(
        request,
        "admin/coupons.html",
        coupons=result.items,
        pagination=result.pagination,
        is_active=active_filter,
    )


@router.post("/coupons", response_model=None)
async def coupon_create(
    request: Request,
    accounts_service: AccountsServiceDep,
    promotions_service: PromotionsServiceDep,
) -> HTMLResponse | RedirectResponse:
    async def action(token: str, form: dict[str, str]) -> object:
        return await promotions_service.coupons_post(
            token,
            CreateCouponRequest(
                code=form.get("code", "").strip(),
                name=form.get("name", "").strip(),
                description=form.get("description", "").strip() or None,
                discount_type=_form_discount_type(form),
                discount_value=_form_decimal(form, "discount_value"),
                max_discount=_form_decimal(form, "max_discount", optional=True),
                min_order_amount=_form_decimal(form, "min_order_amount"),
                usage_limit_total=_form_int(form, "usage_limit_total", optional=True),
                usage_limit_per_person=_form_int(form, "usage_limit_per_person"),
                valid_from=_form_datetime(form, "valid_from"),
                valid_until=_form_datetime(form, "valid_until"),
            ),
        )

    return await _run_admin_action(
        request, accounts_service, "/admin/coupons", action, "Kupon oluşturuldu."
    )


@router.post("/coupons/{coupon_id}", response_model=None)
async def coupon_update(
    coupon_id: Annotated[int, PathParameter(ge=1)],
    request: Request,
    accounts_service: AccountsServiceDep,
    promotions_service: PromotionsServiceDep,
) -> HTMLResponse | RedirectResponse:
    async def action(token: str, form: dict[str, str]) -> object:
        return await promotions_service.coupons_patch(
            token,
            coupon_id,
            UpdateCouponRequest(
                code=form.get("code", "").strip(),
                name=form.get("name", "").strip(),
                description=form.get("description", "").strip() or None,
                discount_type=_form_discount_type(form),
                discount_value=_form_decimal(form, "discount_value"),
                max_discount=_form_decimal(form, "max_discount", optional=True),
                min_order_amount=_form_decimal(form, "min_order_amount"),
                usage_limit_total=_form_int(form, "usage_limit_total", optional=True),
                usage_limit_per_person=_form_int(form, "usage_limit_per_person"),
                valid_from=_form_datetime(form, "valid_from"),
                valid_until=_form_datetime(form, "valid_until"),
                is_active=form.get("is_active", "false") == "true",
            ),
        )

    return await _run_admin_action(
        request,
        accounts_service,
        "/admin/coupons",
        action,
        "Kupon güncellendi.",
    )
