from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.api.dependencies import get_catalog_service, get_reviews_service
from src.config.settings import get_website_settings
from src.main import app
from src.utils.exceptions.exceptions import ConflictException
from src.web.routes.authentication import _csrf_signature


@pytest.fixture(autouse=True)
def clear_website_settings_cache():
    get_website_settings.cache_clear()
    yield
    get_website_settings.cache_clear()


@pytest.fixture(autouse=True)
def reviews_service():
    service = SimpleNamespace(
        list=AsyncMock(return_value=SimpleNamespace(items=[])),
        create=AsyncMock(),
    )
    previous = app.dependency_overrides.get(get_reviews_service)
    app.dependency_overrides[get_reviews_service] = lambda: service
    try:
        yield service
    finally:
        if previous is None:
            app.dependency_overrides.pop(get_reviews_service, None)
        else:
            app.dependency_overrides[get_reviews_service] = previous


@pytest.fixture
def catalog_service():
    service = SimpleNamespace(
        products_get=AsyncMock(),
        products_detail_get=AsyncMock(),
        categories_get=AsyncMock(),
    )
    previous = app.dependency_overrides.get(get_catalog_service)
    app.dependency_overrides[get_catalog_service] = lambda: service
    try:
        yield service
    finally:
        if previous is None:
            app.dependency_overrides.pop(get_catalog_service, None)
        else:
            app.dependency_overrides[get_catalog_service] = previous


def _empty_products():
    return SimpleNamespace(
        items=[],
        pagination=SimpleNamespace(page=1, limit=20, total_items=0, total_pages=0),
    )


@pytest.mark.asyncio
async def test_homepage_uses_real_catalog_data(client, catalog_service, monkeypatch):
    monkeypatch.setenv("BRAND_NAME", "Atölye")
    product = SimpleNamespace(
        product_id=17,
        name="Dal ve kozalak süsü",
        starting_price=Decimal("245.00"),
        primary_image_url=None,
    )
    catalog_service.products_get.return_value = SimpleNamespace(
        items=[product],
        pagination=SimpleNamespace(page=1, limit=4, total_items=1, total_pages=1),
    )
    catalog_service.categories_get.return_value = SimpleNamespace(
        categories=[
            SimpleNamespace(
                category_id=4,
                name="Ev dekoru",
                children=[
                    SimpleNamespace(category_id=5, name="Aydınlatma", children=[])
                ],
            )
        ]
    )

    response = await client.get("/")

    assert response.status_code == 200
    assert "Dal ve kozalak süsü" in response.text
    assert "/creations/17" in response.text
    assert 'href="/creations?category_id=4"' in response.text
    assert 'href="/creations?category_id=5"' in response.text
    assert "Atölye" in response.text
    query = catalog_service.products_get.await_args.args[0]
    assert query.limit == 4


@pytest.mark.asyncio
async def test_homepage_limits_featured_products_to_four(client, catalog_service):
    products = [
        SimpleNamespace(
            product_id=product_id,
            name=f"Kreasyon {product_id}",
            starting_price=Decimal("100.00"),
            primary_image_url=None,
        )
        for product_id in range(1, 6)
    ]
    catalog_service.products_get.return_value = SimpleNamespace(items=products)
    catalog_service.categories_get.return_value = SimpleNamespace(categories=[])

    response = await client.get("/")

    assert response.status_code == 200
    for product_id in range(1, 5):
        assert f"Kreasyon {product_id}" in response.text
    assert "Kreasyon 5" not in response.text


@pytest.mark.asyncio
async def test_catalogue_paginates_category_results_and_preserves_filter(
    client, catalog_service
):
    catalog_service.products_get.return_value = SimpleNamespace(
        items=[],
        pagination=SimpleNamespace(page=1, limit=20, total_items=41, total_pages=3),
    )
    catalog_service.categories_get.return_value = SimpleNamespace(categories=[])

    response = await client.get("/creations?category_id=8")

    assert response.status_code == 200
    assert 'aria-label="Koleksiyon sayfaları"' in response.text
    assert 'href="?category_id=8&amp;sort=newest&amp;page=2"' in response.text
    query = catalog_service.products_get.await_args.args[0]
    assert query.category_id == 8
    assert query.page == 1
    assert query.limit == 20


@pytest.mark.asyncio
async def test_catalogue_passes_only_supported_filters(client, catalog_service):
    catalog_service.products_get.return_value = _empty_products()
    catalog_service.categories_get.return_value = SimpleNamespace(categories=[])

    response = await client.get(
        "/creations?search=dal&min_price=10&max_price=500&in_stock=true&sort=price_asc&page=2"
    )

    assert response.status_code == 200
    assert "Bu filtrelerle eşleşen kreasyon yok" in response.text
    query = catalog_service.products_get.await_args.args[0]
    assert query.search == "dal"
    assert query.min_price == Decimal(10)
    assert query.max_price == Decimal(500)
    assert query.in_stock is True
    assert query.sort == "price_asc"
    assert query.page == 2
    assert query.limit == 20


@pytest.mark.asyncio
async def test_catalogue_ignores_blank_optional_filter_values(client, catalog_service):
    catalog_service.products_get.return_value = _empty_products()
    catalog_service.categories_get.return_value = SimpleNamespace(categories=[])

    response = await client.get(
        "/creations?category_id=&search=&min_price=&max_price=&in_stock=&sort=newest&page=1"
    )

    assert response.status_code == 200
    query = catalog_service.products_get.await_args.args[0]
    assert query.category_id is None
    assert query.search is None
    assert query.min_price is None
    assert query.max_price is None
    assert query.in_stock is None


@pytest.mark.asyncio
async def test_catalogue_rejects_inverted_price_range_without_calling_service(
    client, catalog_service
):
    catalog_service.categories_get.return_value = SimpleNamespace(categories=[])

    response = await client.get("/creations?min_price=500&max_price=10")

    assert response.status_code == 200
    assert "Fiyat aralığı geçersiz" in response.text
    catalog_service.products_get.assert_not_awaited()


@pytest.mark.asyncio
async def test_contact_hides_unconfigured_channels(client, monkeypatch):
    monkeypatch.setenv("CONTACT_EMAIL", " ")
    monkeypatch.setenv("WHATSAPP_PHONE_E164", " ")

    response = await client.get("/contact")

    assert response.status_code == 200
    assert "İletişim bilgileri henüz eklenmedi" in response.text
    assert "mailto:" not in response.text
    assert "wa.me/" not in response.text


@pytest.mark.asyncio
async def test_legal_pages_are_explicitly_not_ready_for_sales(client):
    response = await client.get("/information/returns")

    assert response.status_code == 200
    assert "henüz sağlanmadı ve yayına hazır değildir" in response.text
    assert "genel hukuki tavsiye" in response.text


@pytest.mark.asyncio
async def test_product_detail_shows_backend_variant_and_contact_links(
    client, catalog_service, monkeypatch
):
    monkeypatch.setenv("CONTACT_EMAIL", "maker@example.com")
    monkeypatch.setenv("WHATSAPP_PHONE_E164", "+905551234567")
    monkeypatch.setenv("PUBLIC_SITE_URL", "https://shop.example")
    product = SimpleNamespace(
        product_id=9,
        name="El emeği obje",
        description="Kısa ürün açıklaması",
        average_rating=None,
        review_count=0,
    )
    variant = SimpleNamespace(
        variant_id=31,
        color=None,
        size=None,
        base_price=Decimal("1250.50"),
        discount_price=None,
        stock=2,
        is_active=True,
    )
    catalog_service.products_detail_get.return_value = SimpleNamespace(
        product=product,
        variants=[variant],
        images=[],
    )

    response = await client.get("/creations/9")

    assert response.status_code == 200
    assert "1.250,50" in response.text
    assert "₺</span>" in response.text
    assert "mailto:maker@example.com" in response.text
    assert "https://wa.me/905551234567" in response.text
    assert "https%3A%2F%2Fshop.example%2Fcreations%2F9" in response.text
    assert "Stokta" in response.text
    assert 'class="product-stock-card stock-in"' in response.text
    assert response.text.count('class="enquiry-box"') == 1
    assert response.text.count("E-posta ile sor") == 1
    assert response.text.count("WhatsApp ile sor") == 1
    assert "Benzer bir parça hakkında" not in response.text
    assert "bu iletişim sipariş oluşturmaz" in response.text
    assert "Yorum yazmak için giriş yapın" in response.text
    assert "Giriş yap" in response.text


@pytest.mark.asyncio
async def test_authenticated_product_uses_one_variant_control_for_both_actions(
    client, catalog_service
):
    client.cookies.set("access_token", "customer-access-token")
    product = SimpleNamespace(
        product_id=9,
        name="El emeği obje",
        description="Kısa ürün açıklaması",
        average_rating=None,
        review_count=0,
    )
    variants = [
        SimpleNamespace(
            variant_id=31,
            color="Krem",
            size=None,
            base_price=Decimal("1250.50"),
            discount_price=None,
            stock=2,
            is_active=True,
        ),
        SimpleNamespace(
            variant_id=32,
            color="Yeşil",
            size=None,
            base_price=Decimal("1350.00"),
            discount_price=Decimal("1290.00"),
            stock=1,
            is_active=True,
        ),
    ]
    catalog_service.products_detail_get.return_value = SimpleNamespace(
        product=product,
        variants=variants,
        images=[],
    )

    response = await client.get("/creations/9")

    assert response.status_code == 200
    assert response.text.count("data-variant-select") == 1
    assert "Bu ürün hakkında yorum yazın" in response.text
    assert response.text.count('name="rating"') == 5
    assert 'class="rating-options"' in response.text
    assert ">in</h3>" not in response.text
    assert 'class="product-stock-card stock-pending"' in response.text
    assert "Stok bilgisi seçenek seçiminize göre güncellenir." in response.text
    assert 'data-stock="2"' in response.text
    assert 'data-stock="1"' in response.text
    assert 'name="variant_id"' in response.text
    assert 'form action="/cart/items"' in response.text
    assert 'formaction="/wishlist/items"' in response.text
    assert "wishlist-variant" not in response.text
    assert "</select>          <option" not in response.text


def _set_review_auth(client, csrf_token="review-csrf-token"):
    client.cookies.set("access_token", "customer-access-token")
    client.cookies.set("csrf_token", f"{csrf_token}.{_csrf_signature(csrf_token)}")
    return csrf_token


@pytest.mark.asyncio
async def test_product_detail_displays_approved_reviews_only(
    client, catalog_service, reviews_service
):
    product = SimpleNamespace(
        product_id=9,
        name="El emeği obje",
        description=None,
        average_rating=4.5,
        review_count=2,
    )
    catalog_service.products_detail_get.return_value = SimpleNamespace(
        product=product,
        variants=[],
        images=[],
    )
    reviews_service.list.return_value = SimpleNamespace(
        items=[
            SimpleNamespace(
                status="Approved",
                author_name="Ayşe T.",
                rating=5,
                variant_color="Krem",
                variant_size=None,
                verified_purchase=True,
                text="Çok güzel ürün",
            ),
            SimpleNamespace(
                status="Pending",
                author_name="Gizli Yazar",
                rating=1,
                variant_color=None,
                variant_size=None,
                verified_purchase=False,
                text="Henüz onaylanmadı",
            ),
        ]
    )

    response = await client.get("/creations/9")

    assert response.status_code == 200
    assert "Çok güzel ürün" in response.text
    assert "Ayşe T." in response.text
    assert "Henüz onaylanmadı" not in response.text
    assert "Gizli Yazar" not in response.text
    reviews_service.list.assert_awaited_once()


@pytest.mark.asyncio
async def test_authenticated_customer_can_submit_product_review(
    client, catalog_service, reviews_service
):
    csrf_token = _set_review_auth(client)
    variant = SimpleNamespace(
        variant_id=31,
        color="Krem",
        size=None,
        base_price=Decimal("1250.50"),
        discount_price=None,
        stock=2,
        is_active=True,
    )
    catalog_service.products_detail_get.return_value = SimpleNamespace(
        product=SimpleNamespace(
            product_id=9,
            name="El emeği obje",
            description=None,
            average_rating=None,
            review_count=0,
        ),
        variants=[variant],
        images=[],
    )

    response = await client.post(
        "/creations/9/reviews",
        data={
            "csrf_token": csrf_token,
            "variant_id": "31",
            "rating": "5",
            "text": "Çok güzel ürün",
        },
        headers={"origin": "http://testserver"},
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/creations/9?review_submitted=1#reviews"
    reviews_service.create.assert_awaited_once()
    token, payload = reviews_service.create.await_args.args
    assert token == "customer-access-token"
    assert payload.variant_id == 31
    assert payload.rating == 5
    assert payload.text == "Çok güzel ürün"

    page = await client.get("/creations/9?review_submitted=1")
    assert "Yorumunuz alındı" in page.text
    assert "onay için sıraya eklendi" in page.text


@pytest.mark.asyncio
async def test_review_submission_rejects_variant_from_another_product(
    client, catalog_service, reviews_service
):
    csrf_token = _set_review_auth(client)
    catalog_service.products_detail_get.return_value = SimpleNamespace(
        product=SimpleNamespace(product_id=9),
        variants=[SimpleNamespace(variant_id=31)],
        images=[],
    )

    response = await client.post(
        "/creations/9/reviews",
        data={
            "csrf_token": csrf_token,
            "variant_id": "99",
            "rating": "5",
            "text": "Yanlış ürün seçeneği",
        },
        headers={"origin": "http://testserver"},
    )

    assert response.status_code == 303
    assert "review_error=invalid" in response.headers["location"]
    reviews_service.create.assert_not_awaited()


@pytest.mark.asyncio
async def test_duplicate_review_submission_shows_actionable_message(
    client, catalog_service, reviews_service
):
    csrf_token = _set_review_auth(client)
    variant = SimpleNamespace(
        variant_id=31,
        color="Krem",
        size=None,
        base_price=Decimal("1250.50"),
        discount_price=None,
        stock=2,
        is_active=True,
    )
    catalog_service.products_detail_get.return_value = SimpleNamespace(
        product=SimpleNamespace(
            product_id=9,
            name="El emeği obje",
            description=None,
            average_rating=None,
            review_count=0,
        ),
        variants=[variant],
        images=[],
    )
    reviews_service.create.side_effect = ConflictException("Review already exists")

    response = await client.post(
        "/creations/9/reviews",
        data={
            "csrf_token": csrf_token,
            "variant_id": "31",
            "rating": "5",
            "text": "Çok güzel ürün",
        },
        headers={"origin": "http://testserver"},
    )

    assert response.status_code == 303
    assert "review_error=duplicate" in response.headers["location"]
    page = await client.get("/creations/9?review_error=duplicate")
    assert "Bu ürün seçeneği için daha önce yorum gönderdiniz" in page.text


@pytest.mark.asyncio
async def test_review_without_delivered_purchase_shows_purchase_requirement(
    client, catalog_service, reviews_service
):
    csrf_token = _set_review_auth(client)
    variant = SimpleNamespace(
        variant_id=31,
        color="Krem",
        size=None,
        stock=1,
        is_active=True,
        base_price=Decimal("1250.50"),
        discount_price=None,
    )
    catalog_service.products_detail_get.return_value = SimpleNamespace(
        product=SimpleNamespace(
            product_id=9,
            name="El emeği obje",
            description=None,
            average_rating=None,
            review_count=0,
        ),
        variants=[variant],
        images=[],
    )
    reviews_service.create.side_effect = ConflictException(
        "A delivered purchase is required to review this product."
    )

    response = await client.post(
        "/creations/9/reviews",
        data={
            "csrf_token": csrf_token,
            "variant_id": "31",
            "rating": "5",
            "text": "Çok güzel ürün",
        },
        headers={"origin": "http://testserver"},
    )

    assert response.status_code == 303
    assert "review_error=purchase_required" in response.headers["location"]
    page = await client.get("/creations/9?review_error=purchase_required")
    assert "teslim edilmiş bir siparişte bulunması gerekir" in page.text


@pytest.mark.asyncio
async def test_review_submission_requires_valid_csrf_and_same_origin(
    client, catalog_service, reviews_service
):
    csrf_token = _set_review_auth(client)

    response = await client.post(
        "/creations/9/reviews",
        data={
            "csrf_token": csrf_token,
            "variant_id": "31",
            "rating": "5",
            "text": "Çok güzel ürün",
        },
        headers={"origin": "https://attacker.example"},
    )

    assert response.status_code == 403
    catalog_service.products_detail_get.assert_not_awaited()
    reviews_service.create.assert_not_awaited()


@pytest.mark.asyncio
async def test_collection_cards_show_product_rating(client, catalog_service):
    catalog_service.products_get.return_value = SimpleNamespace(
        items=[
            SimpleNamespace(
                product_id=22,
                name="Dokuma çanta",
                starting_price=Decimal("350.00"),
                primary_image_url=None,
                average_rating=4.5,
                review_count=3,
            )
        ],
        pagination=SimpleNamespace(page=1, limit=20, total_items=1, total_pages=1),
    )
    catalog_service.categories_get.return_value = SimpleNamespace(categories=[])

    response = await client.get("/creations")

    assert response.status_code == 200
    assert "4.5" in response.text
    assert "(3)" in response.text
    assert 'aria-label="5 üzerinden 4.5 puan, 3 değerlendirme"' in response.text
