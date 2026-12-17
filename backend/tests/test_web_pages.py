from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.api.dependencies import get_catalog_service
from src.config.settings import get_website_settings
from src.main import app


@pytest.fixture(autouse=True)
def clear_website_settings_cache():
    get_website_settings.cache_clear()
    yield
    get_website_settings.cache_clear()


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
    assert 'class="product-stock-card stock-pending"' in response.text
    assert "Stok bilgisi seçenek seçiminize göre güncellenir." in response.text
    assert 'data-stock="2"' in response.text
    assert 'data-stock="1"' in response.text
    assert 'name="variant_id"' in response.text
    assert 'form action="/cart/items"' in response.text
    assert 'formaction="/wishlist/items"' in response.text
    assert "wishlist-variant" not in response.text
    assert "</select>          <option" not in response.text
