from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from httpx import ASGITransport, AsyncClient

from src.api.dependencies import (
    get_accounts_service,
    get_catalog_service,
    get_orders_service,
    get_promotions_service,
    get_reviews_service,
)
from src.config.settings import get_website_settings
from src.utils.exceptions.exceptions import ConflictException, UnauthorizedException
from src.web.routes.admin import router as admin_router
from src.web.routes.authentication import _csrf_signature


@pytest_asyncio.fixture
async def admin_client(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    get_website_settings.cache_clear()
    accounts = SimpleNamespace(me_get=AsyncMock())
    catalog = SimpleNamespace(
        products_get=AsyncMock(),
        products_detail_get=AsyncMock(),
        categories_get=AsyncMock(),
        categories_post=AsyncMock(),
        categories_patch=AsyncMock(),
        categories_delete=AsyncMock(),
        products_post=AsyncMock(),
        products_patch=AsyncMock(),
        products_delete=AsyncMock(),
        variants_post=AsyncMock(),
        variants_patch=AsyncMock(),
        variants_delete=AsyncMock(),
        images_post=AsyncMock(),
        images_delete=AsyncMock(),
    )
    orders = SimpleNamespace(
        list=AsyncMock(),
        get=AsyncMock(),
        update_status=AsyncMock(),
        admin_sales_summary=AsyncMock(
            return_value=SimpleNamespace(
                paid_orders=1,
                units_sold=3,
                net_sales=Decimal("42.00"),
                daily_sales=[
                    SimpleNamespace(day=f"Day {index}", revenue=Decimal("6.00"))
                    for index in range(7)
                ],
                top_products=[SimpleNamespace(name="Ceramic vase", units_sold=3)],
            )
        ),
    )
    reviews = SimpleNamespace(
        list=AsyncMock(
            return_value=SimpleNamespace(
                items=[],
                pagination=SimpleNamespace(
                    page=1, limit=25, total_items=0, total_pages=0
                ),
            )
        ),
        update=AsyncMock(),
    )
    now = datetime.now(UTC)
    promotions = SimpleNamespace(
        coupons_post=AsyncMock(),
        coupons_patch=AsyncMock(),
        coupons_get=AsyncMock(
            return_value=SimpleNamespace(
                pagination=SimpleNamespace(page=1, total_pages=1, total_items=1),
                items=[
                    SimpleNamespace(
                        coupon_id=4,
                        code="WELCOME",
                        name="Welcome",
                        description="New customer offer",
                        discount_type="Percentage",
                        discount_value=Decimal("10.00"),
                        max_discount=None,
                        min_order_amount=Decimal("50.00"),
                        usage_limit_per_person=1,
                        is_active=True,
                        valid_from=now - timedelta(days=1),
                        valid_until=now + timedelta(days=1),
                        times_used=2,
                        usage_limit_total=10,
                    )
                ],
            )
        ),
    )
    test_app = FastAPI()
    test_app.mount("/static", StaticFiles(directory="src/web/static"), name="static")
    test_app.include_router(admin_router)
    test_app.dependency_overrides[get_accounts_service] = lambda: accounts
    test_app.dependency_overrides[get_catalog_service] = lambda: catalog
    test_app.dependency_overrides[get_orders_service] = lambda: orders
    test_app.dependency_overrides[get_promotions_service] = lambda: promotions
    test_app.dependency_overrides[get_reviews_service] = lambda: reviews
    orders.promotions = promotions
    orders.reviews = reviews

    async with AsyncClient(
        transport=ASGITransport(app=test_app), base_url="http://testserver"
    ) as client:
        yield client, accounts, catalog, orders

    get_website_settings.cache_clear()


@pytest.mark.asyncio
async def test_admin_overview_renders_limited_record_snapshot(admin_client):
    client, accounts, catalog, orders = admin_client
    accounts.me_get.return_value = SimpleNamespace(person=SimpleNamespace(role="Admin"))
    client.cookies.set("access_token", "admin-token")
    orders.list.return_value = SimpleNamespace(
        items=[
            SimpleNamespace(
                order_id=17,
                order_number="ORD-17",
                person_id=5,
                status="Pending",
                total_price="42.00",
                created_at="2026-01-02",
            )
        ]
    )
    catalog.categories_get.return_value = SimpleNamespace(
        categories=[
            SimpleNamespace(
                category_id=3,
                name="Decor",
                is_active=True,
                children=[],
            )
        ]
    )

    response = await client.get("/admin")

    assert response.status_code == 200
    assert '<meta charset="utf-8">' in response.text
    assert '<html lang="tr">' in response.text
    assert "Mağaza performansı" in response.text
    assert "charset</head>" not in response.text
    assert "noindex,nofollow" in response.text.split("</head>", 1)[0]
    assert '</head>meta name="robots"' not in response.text
    assert response.text.index("<body>") < response.text.index('class="admin-shell"')
    assert response.text.index('class="admin-shell"') < response.text.index("</body>")
    assert 'class="admin-shell"' in response.text
    assert 'href="/static/css/admin.css?v=7"' in response.text
    assert 'href="/admin" aria-current="page"' in response.text
    assert "Son siparişler" in response.text
    assert "ORD-17" in response.text
    assert "Ceramic vase" in response.text
    assert "Satılan adet" in response.text
    assert "Net satış" in response.text
    assert "Satış eğilimi" in response.text
    assert "Çok satanlar" in response.text
    assert "Aktif kuponlar" in response.text
    assert "WELCOME" in response.text
    assert "Starting prices" not in response.text
    assert "<progress" in response.text
    stylesheet = await client.get("/static/css/admin.css")
    assert stylesheet.status_code == 200
    assert "--admin-highlight: #b9785b" in stylesheet.text
    assert orders.list.await_args.args[1].limit == 5
    orders.admin_sales_summary.assert_awaited_once_with("admin-token")


@pytest.mark.asyncio
async def test_product_management_page_loads_admin_products_and_create_form(
    admin_client,
):
    client, accounts, catalog, _ = admin_client
    accounts.me_get.return_value = SimpleNamespace(person=SimpleNamespace(role="Admin"))
    catalog.products_get.return_value = SimpleNamespace(
        items=[],
        pagination=SimpleNamespace(page=1, total_pages=0, total_items=0),
    )
    catalog.categories_get.return_value = SimpleNamespace(categories=[])
    client.cookies.set("access_token", "admin-token")

    response = await client.get("/admin/products")

    assert response.status_code == 200
    assert "Ürün oluştur" in response.text
    assert "Aktif ve pasif" in response.text
    assert 'href="/admin/coupons"' in response.text
    query = catalog.products_get.await_args.args[0]
    assert query.include_inactive is True


@pytest.mark.asyncio
async def test_coupon_management_page_renders_redemption_usage(admin_client):
    client, accounts, _, _ = admin_client
    accounts.me_get.return_value = SimpleNamespace(person=SimpleNamespace(role="Admin"))
    client.cookies.set("access_token", "admin-token")

    response = await client.get("/admin/coupons")

    assert response.status_code == 200
    assert "Kupon oluştur" in response.text
    assert "WELCOME" in response.text
    assert "Kullanım" in response.text
    assert "2" in response.text and "10" in response.text


@pytest.mark.asyncio
async def test_product_detail_renders_variant_and_image_management_forms(admin_client):
    client, accounts, catalog, _ = admin_client
    accounts.me_get.return_value = SimpleNamespace(person=SimpleNamespace(role="Admin"))
    catalog.products_detail_get.return_value = SimpleNamespace(
        product=SimpleNamespace(
            product_id=3,
            category_id=1,
            name="Ceramic vase",
            slug="ceramic-vase",
            description="Handmade",
            is_active=True,
            average_rating=None,
            review_count=0,
        ),
        variants=[
            SimpleNamespace(
                variant_id=17,
                sku="VASE-RED-M",
                color="Kırmızı",
                size="M",
                base_price=Decimal("120.00"),
                discount_price=None,
                kdv_rate=Decimal("20.00"),
                stock=5,
                is_active=True,
            )
        ],
        images=[],
    )
    catalog.categories_get.return_value = SimpleNamespace(categories=[])
    client.cookies.set("access_token", "admin-token")

    response = await client.get("/admin/products/3")

    assert response.status_code == 200
    assert "Ürün bilgileri" in response.text
    assert "Varyant ekle" in response.text
    assert "Varyant kimliği: 17" in response.text
    assert 'name="variant_id"' in response.text
    assert 'value="17"' in response.text
    assert "VASE-RED-M" in response.text
    assert "Görsel ekle" in response.text


@pytest.mark.asyncio
async def test_order_detail_renders_and_status_update_uses_orders_api(admin_client):
    client, accounts, _, orders = admin_client
    accounts.me_get.return_value = SimpleNamespace(person=SimpleNamespace(role="Admin"))
    orders.get.return_value = SimpleNamespace(
        order=SimpleNamespace(
            order_id=17,
            person_id=5,
            order_number="ORD-17",
            status="Paid",
            subtotal=Decimal("42.00"),
            total_discount=Decimal("0.00"),
            total_kdv=Decimal("7.00"),
            shipping_cost=Decimal("0.00"),
            total_price=Decimal("42.00"),
            created_at=datetime.now(UTC),
            shipping_address_snapshot='{"Title": "Ev", "Recipient Name": "Ertan", "Province": "İstanbul"}',
            billing_snapshot='{"Customer Type": "Individual", "Billing Address": {"country": "Türkiye", "province": "İstanbul"}}',
            billing_tc_no=None,
        ),
        items=[],
        payments=[],
        shipments=[],
    )
    client.cookies.set("access_token", "admin-token")

    response = await client.get("/admin/orders/17")

    assert response.status_code == 200
    assert "Sipariş durumunu güncelle" in response.text
    assert "Adres ve fatura bilgileri" in response.text
    assert "Adres başlığı" in response.text
    assert "Fatura adresi" in response.text
    assert "İl: İstanbul" in response.text
    assert "Bireysel" in response.text
    assert "Customer Type" not in response.text

    csrf_token = set_admin_session(client, accounts)
    update = await client.post(
        "/admin/orders/17/status",
        data={"csrf_token": csrf_token, "status": "Preparing"},
        follow_redirects=False,
    )

    assert update.status_code == 303
    assert orders.update_status.await_args.args[1] == 17
    assert orders.update_status.await_args.args[2].status == "Preparing"


ADMIN_PATHS = (
    "/admin",
    "/admin/orders",
    "/admin/orders/12",
    "/admin/products",
    "/admin/products/3",
    "/admin/categories",
    "/admin/coupons",
)


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ADMIN_PATHS)
async def test_customer_is_denied_before_admin_data_load(path, admin_client):
    client, accounts, catalog, orders = admin_client
    accounts.me_get.return_value = SimpleNamespace(
        person=SimpleNamespace(role="Customer")
    )
    client.cookies.set("access_token", "customer-token")

    response = await client.get(path)

    assert response.status_code == 403
    assert "Bu sayfa mağaza yöneticilerine özel" in response.text
    assert "erişim yetkisine sahip değil" in " ".join(response.text.split())
    assert 'class="access-denied-card"' in response.text
    assert 'class="admin-shell"' not in response.text
    assert 'class="sidebar"' not in response.text
    assert "admin-data-secret" not in response.text
    accounts.me_get.assert_awaited_once_with("customer-token")
    catalog.products_get.assert_not_awaited()
    catalog.products_detail_get.assert_not_awaited()
    catalog.categories_get.assert_not_awaited()
    orders.list.assert_not_awaited()
    orders.get.assert_not_awaited()


@pytest.mark.asyncio
async def test_missing_cookie_redirects_to_login_with_local_next(admin_client):
    client, accounts, catalog, orders = admin_client

    response = await client.get("/admin/products", follow_redirects=False)

    assert response.status_code == 303
    location = urlsplit(response.headers["location"])
    assert location.path == "/web/auth/login"
    assert parse_qs(location.query) == {"next_path": ["/admin/products"]}
    assert response.headers["cache-control"] == "no-store"
    accounts.me_get.assert_not_awaited()
    catalog.products_get.assert_not_awaited()
    orders.list.assert_not_awaited()


@pytest.mark.asyncio
async def test_expired_cookie_redirects_to_login_without_loading_admin_data(
    admin_client,
):
    client, accounts, _, orders = admin_client
    accounts.me_get.side_effect = UnauthorizedException("expired")
    client.cookies.set("access_token", "expired-token")

    response = await client.get("/admin/orders/42", follow_redirects=False)

    location = urlsplit(response.headers["location"])
    assert response.status_code == 303
    assert location.path == "/web/auth/login"
    assert parse_qs(location.query) == {"next_path": ["/admin/orders/42"]}
    accounts.me_get.assert_awaited_once_with("expired-token")
    orders.get.assert_not_awaited()


@pytest.mark.asyncio
async def test_admin_order_list_uses_validated_cookie_token_and_bounded_page(
    admin_client,
):
    client, accounts, _, orders = admin_client
    accounts.me_get.return_value = SimpleNamespace(person=SimpleNamespace(role="Admin"))
    client.cookies.set("access_token", "admin-token")
    orders.list.return_value = SimpleNamespace(
        items=[
            SimpleNamespace(
                order_id=17,
                order_number="ORD-17",
                person_id=5,
                status="Pending",
                total_price="42.00",
                created_at="2026-01-02",
            )
        ],
        pagination=SimpleNamespace(page=2, total_pages=4),
    )

    response = await client.get("/admin/orders?page=2")

    assert response.status_code == 200
    assert "ORD-17" in response.text
    assert "<table>" in response.text
    assert "&lt;table&gt;" not in response.text
    assert "Beklemede" in response.text
    accounts.me_get.assert_awaited_once_with("admin-token")
    query = orders.list.await_args.args[1]
    assert query.page == 2
    assert query.limit == 25


@pytest.mark.asyncio
async def test_admin_routes_accept_production_cookie_name(admin_client, monkeypatch):
    client, accounts, catalog, _ = admin_client
    monkeypatch.setenv("APP_ENV", "production")
    get_website_settings.cache_clear()
    client.cookies.set("__Host-access_token", "admin-token")
    accounts.me_get.return_value = SimpleNamespace(person=SimpleNamespace(role="Admin"))
    catalog.categories_get.return_value = SimpleNamespace(categories=[])

    response = await client.get("/admin/categories")

    assert response.status_code == 200
    assert "Kategoriler" in response.text
    accounts.me_get.assert_awaited_once_with("admin-token")
    query = catalog.categories_get.await_args.args[0]
    assert query.include_inactive is True
    assert catalog.categories_get.await_args.kwargs["raw_token"] == "admin-token"


@pytest.mark.asyncio
async def test_category_management_page_renders_category_rows_as_html(admin_client):
    client, accounts, catalog, _ = admin_client
    accounts.me_get.return_value = SimpleNamespace(person=SimpleNamespace(role="Admin"))
    catalog.categories_get.return_value = SimpleNamespace(
        categories=[
            SimpleNamespace(
                category_id=3,
                parent_id=None,
                name="Ev dekorasyonu",
                slug="ev-dekorasyonu",
                is_active=True,
                description=None,
                children=[],
            )
        ]
    )
    client.cookies.set("access_token", "admin-token")

    response = await client.get("/admin/categories")

    assert response.status_code == 200
    assert "Kategori oluştur" in response.text
    assert "Ev dekorasyonu" in response.text
    assert "Düzenle" in response.text
    assert 'data-dialog-open="category-editor-3"' in response.text
    assert 'class="admin-dialog"' in response.text
    assert 'id="category-editor-3"' in response.text
    assert 'action="/admin/categories/3"' in response.text
    assert "<table>" in response.text
    assert "&lt;table&gt;" not in response.text


def set_admin_session(client, accounts):
    accounts.me_get.return_value = SimpleNamespace(person=SimpleNamespace(role="Admin"))
    client.cookies.set("access_token", "admin-token")
    csrf_token = "admin-form-token"
    client.cookies.set("csrf_token", f"{csrf_token}.{_csrf_signature(csrf_token)}")
    return csrf_token


@pytest.mark.asyncio
async def test_comment_moderation_lists_pending_comments(admin_client):
    client, accounts, _, orders = admin_client
    set_admin_session(client, accounts)
    reviews = orders.reviews
    reviews.list.return_value = SimpleNamespace(
        items=[
            SimpleNamespace(
                comment_id=28,
                person_id=7,
                author_name="Ada L.",
                variant_id=14,
                variant_color="Krem",
                variant_size="M",
                verified_purchase=True,
                rating=5,
                text="Çok güzel bir ürün.",
                status="Pending",
                created_at=datetime(2026, 12, 19, tzinfo=UTC),
            )
        ],
        pagination=SimpleNamespace(page=1, limit=25, total_items=1, total_pages=1),
    )

    response = await client.get("/admin/comments")

    assert response.status_code == 200
    assert "Yorumlar" in response.text
    assert "Çok güzel bir ürün." in response.text
    assert "Onayla" in response.text
    assert "Reddet" in response.text
    assert 'action="/admin/comments/28/status"' in response.text
    query = reviews.list.await_args.args[0]
    assert query.status == "Pending"
    assert query.limit == 25
    assert reviews.list.await_args.kwargs["raw_token"] == "admin-token"


@pytest.mark.asyncio
async def test_admin_can_approve_or_reject_comment(admin_client):
    client, accounts, _, orders = admin_client
    csrf_token = set_admin_session(client, accounts)
    reviews = orders.reviews

    response = await client.post(
        "/admin/comments/28/status",
        data={"csrf_token": csrf_token, "status": "Approved"},
        headers={"origin": "http://testserver"},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert parse_qs(urlsplit(response.headers["location"]).query)["notice"] == [
        "Yorum durumu güncellendi."
    ]
    reviews.update.assert_awaited_once()
    token, comment_id, payload = reviews.update.await_args.args
    assert token == "admin-token"
    assert comment_id == 28
    assert payload.status == "Approved"


@pytest.mark.asyncio
async def test_comment_moderation_rejects_pending_as_a_decision(admin_client):
    client, accounts, _, orders = admin_client
    csrf_token = set_admin_session(client, accounts)
    reviews = orders.reviews

    response = await client.post(
        "/admin/comments/28/status",
        data={"csrf_token": csrf_token, "status": "Pending"},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert "error" in parse_qs(urlsplit(response.headers["location"]).query)
    reviews.update.assert_not_awaited()


@pytest.mark.asyncio
async def test_category_creation_uses_catalog_admin_api(admin_client):
    client, accounts, catalog, _ = admin_client
    csrf_token = set_admin_session(client, accounts)

    response = await client.post(
        "/admin/categories",
        data={
            "csrf_token": csrf_token,
            "name": "Home decor",
            "slug": "home-decor",
            "parent_id": "",
            "description": "Decor for the home",
            "is_active": "true",
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"].startswith("/admin/categories?notice=")
    token, payload = catalog.categories_post.await_args.args
    assert token == "admin-token"
    assert payload.name == "Home decor"
    assert payload.parent_id is None


@pytest.mark.asyncio
async def test_category_delete_error_is_translated_for_admin(admin_client):
    client, accounts, catalog, _ = admin_client
    csrf_token = set_admin_session(client, accounts)
    catalog.categories_delete.side_effect = ConflictException(
        "Category has subcategories or products attached"
    )

    response = await client.post(
        "/admin/categories/3/delete",
        data={"csrf_token": csrf_token},
        follow_redirects=False,
    )

    assert response.status_code == 303
    error = parse_qs(urlsplit(response.headers["location"]).query)["error"][0]
    assert error == "Alt kategorileri veya ürünleri bulunan kategori silinemez."
    assert "Category has subcategories" not in error


@pytest.mark.asyncio
async def test_unknown_admin_service_error_uses_turkish_fallback(admin_client):
    client, accounts, catalog, _ = admin_client
    csrf_token = set_admin_session(client, accounts)
    catalog.categories_delete.side_effect = ConflictException(
        "Database constraint details must not reach the page"
    )

    response = await client.post(
        "/admin/categories/3/delete",
        data={"csrf_token": csrf_token},
        follow_redirects=False,
    )

    error = parse_qs(urlsplit(response.headers["location"]).query)["error"][0]
    assert error == (
        "Bu işlem mevcut kayıtlar veya sipariş geçmişi nedeniyle tamamlanamıyor."
    )
    assert "Database constraint" not in error


@pytest.mark.asyncio
async def test_product_creation_uses_catalog_admin_api(admin_client):
    client, accounts, catalog, _ = admin_client
    csrf_token = set_admin_session(client, accounts)

    response = await client.post(
        "/admin/products",
        data={
            "csrf_token": csrf_token,
            "name": "Ceramic vase",
            "slug": "ceramic-vase",
            "category_id": "9",
            "is_active": "true",
            "description": "Handmade",
            "sku": "VASE-1",
            "color": "Sand",
            "size": "Small",
            "base_price": "120.00",
            "discount_price": "",
            "kdv_rate": "20",
            "stock": "5",
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    token, payload = catalog.products_post.await_args.args
    assert token == "admin-token"
    assert payload.category_id == 9
    assert payload.variants[0].sku == "VASE-1"
    assert payload.variants[0].base_price == Decimal("120.00")


@pytest.mark.asyncio
async def test_coupon_creation_uses_promotions_admin_api(admin_client):
    client, accounts, _, orders = admin_client
    csrf_token = set_admin_session(client, accounts)

    response = await client.post(
        "/admin/coupons",
        data={
            "csrf_token": csrf_token,
            "code": "welcome10",
            "name": "Welcome offer",
            "description": "First order",
            "discount_type": "Percentage",
            "discount_value": "10",
            "max_discount": "",
            "min_order_amount": "100",
            "usage_limit_total": "50",
            "usage_limit_per_person": "1",
            "valid_from": "2026-01-01T00:00",
            "valid_until": "2027-01-01T00:00",
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"].startswith("/admin/coupons?notice=")
    token, payload = orders.promotions.coupons_post.await_args.args
    assert token == "admin-token"
    assert payload.code == "WELCOME10"
    assert payload.usage_limit_total == 50


@pytest.mark.asyncio
async def test_admin_mutation_rejects_missing_csrf(admin_client):
    client, accounts, catalog, _ = admin_client
    accounts.me_get.return_value = SimpleNamespace(person=SimpleNamespace(role="Admin"))
    client.cookies.set("access_token", "admin-token")

    response = await client.post(
        "/admin/categories",
        data={"name": "Decor", "slug": "decor"},
        follow_redirects=False,
    )

    assert response.status_code == 403
    assert "güvenlik doğrulaması" in response.text
    catalog.categories_post.assert_not_awaited()
