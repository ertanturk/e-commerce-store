"""Server-rendered public storefront pages backed by existing services."""

import logging
import re
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import quote, urlencode, urlsplit

from fastapi import APIRouter, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from pydantic import BeforeValidator

from ...api.dependencies import CatalogServiceDep, ReviewsServiceDep
from ...config.settings import WebsiteSettings, get_website_settings
from ...schemas.catalog import CategoryListQuery, ProductListQuery
from ...schemas.comment import CommentListQuery
from ...utils.exceptions.exceptions import NotFoundException

router = APIRouter()
logger = logging.getLogger(__name__)
EMPTY_FORM_VALUE = ""
BASE_DIR = Path(__file__).resolve().parents[1]
templates = Jinja2Templates(directory=BASE_DIR / "templates")


def _empty_query_to_none(value: object) -> object:
    return None if value == "" else value


def _format_try_number(value: Decimal | float) -> str:
    formatted = f"{Decimal(str(value)):,.2f}"
    return formatted.replace(",", "_").replace(".", ",").replace("_", ".")


templates.env.filters["try_number"] = _format_try_number

LEGAL_PAGES = {
    "seller-information": "Satıcı ve işletme bilgileri",
    "pre-information": "Mesafeli satış ön bilgilendirme formu",
    "distance-sales-agreement": "Mesafeli satış sözleşmesi",
    "delivery": "Teslimat ve kargo koşulları",
    "returns": "İade ve cayma hakkı",
    "privacy": "KVKK aydınlatma metni",
    "cookies": "Çerez bildirimi ve tercihleri",
    "terms": "Kullanım koşulları",
    "complaints": "İletişim ve şikâyet kanalları",
}


def _contact_settings(
    settings: WebsiteSettings | None = None,
) -> tuple[str | None, str | None]:
    settings = settings or get_website_settings()
    email = settings.CONTACT_EMAIL.strip()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        email = ""
    phone = settings.WHATSAPP_PHONE_E164.strip()
    if not re.fullmatch(r"\+[1-9]\d{1,14}", phone):
        phone = ""
    return email or None, phone[1:] if phone else None


def _store_context(request: Request) -> dict[str, object]:
    settings = get_website_settings()
    email, phone = _contact_settings(settings)
    brand_name = settings.BRAND_NAME.strip()
    cookie_prefix = "__Host-" if settings.APP_ENV.casefold() == "production" else ""
    access_token = request.cookies.get(f"{cookie_prefix}access_token")
    csrf_cookie = request.cookies.get(f"{cookie_prefix}csrf_token", "")
    csrf_token, separator, signature = csrf_cookie.partition(".")
    if not separator or not signature:
        csrf_token = EMPTY_FORM_VALUE
    return {
        "brand_name": brand_name or "Handmade Creations",
        "is_authenticated": bool(access_token),
        "csrf_token": csrf_token,
        "contact_email": email,
        "contact_email_url": f"mailto:{quote(email, safe='@.+-_')}" if email else None,
        "whatsapp_url": f"https://wa.me/{phone}" if phone else None,
        "current_path": request.url.path,
    }


def _product_link(product_id: int) -> str:
    path = f"/creations/{product_id}"
    public_site_url = get_website_settings().PUBLIC_SITE_URL
    configured_base = (
        str(public_site_url).strip().rstrip("/") if public_site_url else ""
    )
    parsed = urlsplit(configured_base)
    if (
        parsed.scheme in {"http", "https"}
        and parsed.netloc
        and parsed.username is None
        and parsed.password is None
        and not parsed.query
        and not parsed.fragment
    ):
        return f"{configured_base}{path}"
    return path


def _enquiry_urls(
    email: str | None,
    phone: str | None,
    product_name: str,
    product_link: str,
    prompt: str,
) -> tuple[str | None, str | None]:
    message = f"Merhaba, {prompt}: {product_name} — {product_link}"
    email_url = None
    whatsapp_url = None
    if email:
        email_url = (
            f"mailto:{quote(email, safe='@.+-_')}?"
            f"{urlencode({'subject': f'{prompt}: {product_name}', 'body': message})}"
        )
    if phone:
        whatsapp_url = f"https://wa.me/{phone}?text={quote(message, safe='')}"
    return email_url, whatsapp_url


def _flatten_categories(categories: list) -> list:
    flattened = []
    for category in categories:
        flattened.append(category)
        flattened.extend(_flatten_categories(category.children))
    return flattened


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
        context={"request": request, **_store_context(request), **context},
        status_code=status_code,
    )
    response.headers["Cache-Control"] = "private, no-store"
    return response


@router.get("/", response_class=HTMLResponse, name="home")
async def home(request: Request, catalog_service: CatalogServiceDep) -> HTMLResponse:
    """Render real featured catalogue data, without inventing products or categories."""
    try:
        result = await catalog_service.products_get(ProductListQuery(limit=4))
        products = result.items[:4]
        catalog_error = False
    except Exception:
        logger.exception("Unable to load homepage products")
        products = []
        catalog_error = True

    try:
        category_result = await catalog_service.categories_get(CategoryListQuery())
        categories = _flatten_categories(category_result.categories)
    except Exception:
        logger.exception("Unable to load homepage categories")
        categories = []

    return _render(
        request,
        "pages/home.html",
        products=products,
        categories=categories,
        catalog_error=catalog_error,
    )


@router.get("/creations", response_class=HTMLResponse, name="creations")
async def creations(
    request: Request,
    catalog_service: CatalogServiceDep,
    category_id: Annotated[
        int | None, Query(ge=1), BeforeValidator(_empty_query_to_none)
    ] = None,
    search: Annotated[str | None, Query(max_length=150)] = None,
    min_price: Annotated[
        Decimal | None, Query(ge=0), BeforeValidator(_empty_query_to_none)
    ] = None,
    max_price: Annotated[
        Decimal | None, Query(ge=0), BeforeValidator(_empty_query_to_none)
    ] = None,
    in_stock: Annotated[bool | None, BeforeValidator(_empty_query_to_none)] = None,
    sort: Literal["newest", "price_asc", "price_desc"] = "newest",
    page: Annotated[int, Query(ge=1)] = 1,
) -> HTMLResponse:
    """Render catalogue filters and pagination using the API's supported query contract."""
    filter_error = (
        min_price is not None and max_price is not None and min_price > max_price
    )
    if filter_error:
        products = []
        pagination = None
        catalog_error = False
    else:
        query = ProductListQuery(
            category_id=category_id,
            search=search or None,
            min_price=min_price,
            max_price=max_price,
            in_stock=in_stock,
            sort=sort,
            page=page,
            limit=20,
        )
        try:
            result = await catalog_service.products_get(query)
            products = result.items
            pagination = result.pagination
            catalog_error = False
        except Exception:
            logger.exception("Unable to load catalogue")
            products = []
            pagination = None
            catalog_error = True

    try:
        category_result = await catalog_service.categories_get(CategoryListQuery())
        categories = _flatten_categories(category_result.categories)
    except Exception:
        logger.exception("Unable to load catalogue categories")
        categories = []

    filters = {
        "category_id": category_id,
        "search": search,
        "min_price": min_price,
        "max_price": max_price,
        "in_stock": in_stock,
        "sort": sort,
    }
    active_filters = any(
        value is not None and value != "" and value != "newest"
        for value in filters.values()
    )
    pagination_query = urlencode(
        {key: str(value) for key, value in filters.items() if value is not None}
    )
    return _render(
        request,
        "pages/creations.html",
        products=products,
        pagination=pagination,
        categories=categories,
        filters=filters,
        pagination_query=pagination_query,
        active_filters=active_filters,
        catalog_error=catalog_error,
        filter_error=filter_error,
    )


@router.get(
    "/creations/{product_id}", response_class=HTMLResponse, name="product-detail"
)
async def product_detail(
    product_id: int,
    request: Request,
    catalog_service: CatalogServiceDep,
    reviews_service: ReviewsServiceDep,
    review_submitted: bool = False,
    review_error: Literal["invalid", "duplicate", "purchase_required", "failed"]
    | None = None,
) -> HTMLResponse:
    """Render a product using the API's numeric product identifier."""
    try:
        detail = await catalog_service.products_detail_get(product_id)
    except NotFoundException:
        return _render(
            request,
            "pages/not_found.html",
            status_code=404,
            page_title="Kreasyon bulunamadı",
        )
    except Exception:
        logger.exception("Unable to load product detail")
        return _render(
            request,
            "pages/not_found.html",
            status_code=503,
            page_title="Kreasyon şu anda görüntülenemiyor",
        )

    product = detail.product
    try:
        review_result = await reviews_service.list(
            CommentListQuery(product_id=product_id, limit=20)
        )
        reviews = [
            review for review in review_result.items if review.status == "Approved"
        ]
        reviews_available = True
    except Exception:
        logger.exception("Unable to load product reviews")
        reviews = []
        reviews_available = False

    images = sorted(
        detail.images, key=lambda image: (not image.is_primary, image.display_order)
    )
    variants = detail.variants
    available_variants = [
        variant for variant in variants if variant.is_active and variant.stock > 0
    ]
    price = min(
        (
            variant.discount_price or variant.base_price
            for variant in available_variants
        ),
        default=None,
    )
    email, phone = _contact_settings()
    product_link = _product_link(product_id)
    email_url, whatsapp_url = _enquiry_urls(
        email,
        phone,
        product.name,
        product_link,
        "Bu kreasyon hakkında bilgi almak istiyorum",
    )

    return _render(
        request,
        "pages/product_detail.html",
        product=product,
        images=images,
        variants=variants,
        available_variants=available_variants,
        price=price,
        email_url=email_url,
        whatsapp_url=whatsapp_url,
        reviews=reviews,
        reviews_available=reviews_available,
        review_submitted=review_submitted,
        review_error=review_error,
    )


@router.get("/our-story", response_class=HTMLResponse, name="our-story")
async def our_story(request: Request) -> HTMLResponse:
    return _render(request, "pages/story.html")


@router.get("/contact", response_class=HTMLResponse, name="contact")
async def contact(request: Request) -> HTMLResponse:
    return _render(request, "pages/contact.html")


@router.get("/information", response_class=HTMLResponse, name="information")
async def information(request: Request) -> HTMLResponse:
    return _render(request, "pages/information.html", legal_pages=LEGAL_PAGES)


@router.get("/information/{slug}", response_class=HTMLResponse, name="legal-page")
async def legal_page(slug: str, request: Request) -> HTMLResponse:
    title = LEGAL_PAGES.get(slug)
    if title is None:
        return _render(
            request,
            "pages/not_found.html",
            status_code=404,
            page_title="Sayfa bulunamadı",
        )
    return _render(
        request,
        "pages/legal_page.html",
        legal_title=title,
    )
