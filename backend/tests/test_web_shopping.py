from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from httpx import ASGITransport, AsyncClient

from src.api.dependencies import (
    get_accounts_service,
    get_orders_service,
    get_payments_service,
    get_shopping_service,
)
from src.utils.exceptions.exceptions import ConflictException, UnauthorizedException
from src.web.routes.authentication import _new_csrf_pair
from src.web.routes.checkout import router as checkout_router
from src.web.routes.shopping import router as shopping_router


@pytest.fixture
def shopping_service():
    return SimpleNamespace(
        cart_get=AsyncMock(),
        cart_item_post=AsyncMock(),
        cart_item_patch=AsyncMock(),
        cart_item_delete=AsyncMock(),
        wishlist_get=AsyncMock(),
        wishlist_item_post=AsyncMock(),
        wishlist_item_delete=AsyncMock(),
    )


@pytest.fixture
def accounts_service():
    return SimpleNamespace(
        me_addresses_get=AsyncMock(),
        me_earchive_get=AsyncMock(return_value=SimpleNamespace(earchive=None)),
    )


@pytest.fixture
def orders_service():
    return SimpleNamespace(checkout=AsyncMock())


@pytest.fixture
def payments_service():
    return SimpleNamespace(create_payment=AsyncMock())


@pytest_asyncio.fixture
async def shopping_client(
    shopping_service, accounts_service, orders_service, payments_service
):
    app = FastAPI()
    app.include_router(shopping_router)
    app.include_router(checkout_router)
    app.dependency_overrides[get_shopping_service] = lambda: shopping_service
    app.dependency_overrides[get_accounts_service] = lambda: accounts_service
    app.dependency_overrides[get_orders_service] = lambda: orders_service
    app.dependency_overrides[get_payments_service] = lambda: payments_service
    static_dir = Path(__file__).resolve().parents[1] / "src" / "web" / "static"
    app.mount("/static", StaticFiles(directory=static_dir), name="static")
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        yield client


def _authenticate(client: AsyncClient) -> str:
    csrf_token, signed_cookie = _new_csrf_pair()
    client.cookies.set("access_token", "customer-access-token")
    client.cookies.set("csrf_token", signed_cookie)
    return csrf_token


def _cart(items):
    return SimpleNamespace(
        cart_id=1,
        items=items,
        summary=SimpleNamespace(
            subtotal=Decimal("240.00"),
            variant_discount=Decimal("20.00"),
            items_total=Decimal("220.00"),
        ),
    )


def _cart_item(quantity=2, image_url=None):
    return SimpleNamespace(
        cart_item_id=5,
        variant_id=18,
        product_id=12,
        product_name="El yapımı seramik vazo",
        primary_image_url=image_url,
        color="Krem",
        size=None,
        sku="VAZO-18",
        quantity=quantity,
        base_unit_price=Decimal("120.00"),
        effective_unit_price=Decimal("110.00"),
        kdv_rate=Decimal("20.00"),
        line_total=Decimal("220.00"),
        available_stock=4,
        is_available=True,
    )


def _address(address_id=4):
    return SimpleNamespace(
        address_id=address_id,
        title="Ev",
        recipient_name="Ada Yılmaz",
        recipient_phone="+905551234567",
        neighborhood="Merkez",
        district="Kadıköy",
        province="İstanbul",
        street="Örnek Sokak",
        building_no="12",
        apartment_no="3",
        is_default=True,
    )


def _wishlist_item(image_url=None):
    return SimpleNamespace(
        wishlist_item_id=7,
        variant_id=18,
        product_id=12,
        product_name="El yapımı seramik vazo",
        primary_image_url=image_url,
        color="Krem",
        size=None,
        base_price=Decimal("120.00"),
        discount_price=Decimal("110.00"),
        in_stock=True,
    )


@pytest.mark.asyncio
async def test_empty_cart_renders_empty_state(shopping_client, shopping_service):
    _authenticate(shopping_client)
    shopping_service.cart_get.return_value = _cart([])

    response = await shopping_client.get("/cart")

    assert response.status_code == 200
    assert "Sepetiniz boş" in response.text
    assert "/creations" in response.text
    shopping_service.cart_get.assert_awaited_once_with("customer-access-token")


@pytest.mark.asyncio
async def test_populated_cart_renders_backend_values_without_invented_images(
    shopping_client, shopping_service
):
    _authenticate(shopping_client)
    shopping_service.cart_get.return_value = _cart([_cart_item()])

    response = await shopping_client.get("/cart?added=1")

    assert response.status_code == 200
    rendered = " ".join(response.text.split())
    assert "El yapımı seramik vazo" in rendered
    assert "VAZO-18" in rendered
    assert "110,00 ₺" in rendered
    assert 'class="editorial-page section cart-page"' in rendered
    assert 'class="cart-layout"' in rendered
    assert 'class="cart-item"' in rendered
    assert 'class="cart-summary"' in rendered
    assert 'class="cart-toast"' in rendered
    assert "Kreasyon sepete eklendi." in rendered
    assert "data-toast-dismiss" in rendered
    assert "Kupon kodu" in rendered
    assert "Varyant indirimi" in rendered
    assert "app.css?v=19" in rendered
    assert "app.js?v=7" in rendered
    assert "220,00 ₺" in rendered
    assert "240,00 ₺" in rendered
    assert "<img" not in rendered
    assert "/checkout" in rendered


@pytest.mark.asyncio
async def test_cart_renders_product_image_when_available(
    shopping_client, shopping_service
):
    _authenticate(shopping_client)
    shopping_service.cart_get.return_value = _cart(
        [_cart_item(image_url="https://images.example.test/vase.jpg")]
    )

    response = await shopping_client.get("/cart")

    assert response.status_code == 200
    assert "https://images.example.test/vase.jpg" in response.text
    assert "<img" in response.text
    assert 'alt="El yapımı seramik vazo"' in response.text


@pytest.mark.asyncio
async def test_empty_wishlist_renders_empty_state(shopping_client, shopping_service):
    _authenticate(shopping_client)
    shopping_service.wishlist_get.return_value = SimpleNamespace(
        wishlist_id=1, items=[]
    )

    response = await shopping_client.get("/wishlist")

    assert response.status_code == 200
    assert "İstek listeniz boş" in response.text
    assert "/creations" in response.text
    shopping_service.wishlist_get.assert_awaited_once_with("customer-access-token")


@pytest.mark.asyncio
async def test_populated_wishlist_renders_backend_values(
    shopping_client, shopping_service
):
    _authenticate(shopping_client)
    shopping_service.wishlist_get.return_value = SimpleNamespace(
        wishlist_id=1,
        items=[
            _wishlist_item(image_url="https://images.example.test/wishlist-vase.jpg")
        ],
    )

    response = await shopping_client.get("/wishlist")

    assert response.status_code == 200
    assert "El yapımı seramik vazo" in response.text
    assert "110,00 ₺" in response.text
    assert "<s " not in " ".join(response.text.split())
    assert "https://images.example.test/wishlist-vase.jpg" in response.text
    assert 'alt="El yapımı seramik vazo"' in response.text
    assert "Stokta" in response.text
    assert "ürünleri sepete eklemez veya stok ayırmaz" in " ".join(
        response.text.split()
    )
    assert 'class="editorial-page section wishlist-page"' in response.text
    assert 'class="wishlist-heading"' in response.text
    assert 'class="wishlist-count"' in response.text
    assert 'class="wishlist-content"' in response.text
    assert 'class="wishlist-item"' in response.text
    assert 'class="wishlist-item-image"' in response.text
    assert 'class="wishlist-item-copy"' in response.text


@pytest.mark.asyncio
async def test_mutations_reject_bad_csrf_and_cross_origin(
    shopping_client, shopping_service
):
    _authenticate(shopping_client)

    bad_csrf = await shopping_client.post(
        "/cart/items/5/remove",
        data={"csrf_token": "invalid"},
        headers={"Origin": "http://testserver"},
    )
    bad_origin = await shopping_client.post(
        "/wishlist/items/7/remove",
        data={"csrf_token": "irrelevant"},
        headers={"Origin": "https://attacker.example"},
    )

    assert bad_csrf.status_code == 403
    assert bad_origin.status_code == 403
    shopping_service.cart_item_delete.assert_not_awaited()
    shopping_service.wishlist_item_delete.assert_not_awaited()


@pytest.mark.asyncio
async def test_cart_quantity_update_calls_service_and_renders_latest_cart(
    shopping_client, shopping_service
):
    csrf_token = _authenticate(shopping_client)
    shopping_service.cart_item_patch.return_value = SimpleNamespace(
        cart_item=SimpleNamespace(quantity=3)
    )
    shopping_service.cart_get.return_value = _cart([_cart_item(quantity=3)])

    response = await shopping_client.post(
        "/cart/items/5/quantity",
        data={"quantity": "3", "csrf_token": csrf_token},
        headers={"Origin": "http://testserver"},
    )

    assert response.status_code == 200
    assert "Ürün miktarı 3 olarak güncellendi" in response.text
    assert 'value="3"' in response.text
    shopping_service.cart_item_patch.assert_awaited_once()
    assert (
        shopping_service.cart_item_patch.await_args.args[0] == "customer-access-token"
    )
    assert shopping_service.cart_item_patch.await_args.args[1] == 5
    assert shopping_service.cart_item_patch.await_args.args[2].quantity == 3
    shopping_service.cart_get.assert_awaited_once_with("customer-access-token")


@pytest.mark.asyncio
async def test_wishlist_remove_calls_service_and_renders_latest_list(
    shopping_client, shopping_service
):
    csrf_token = _authenticate(shopping_client)
    shopping_service.wishlist_item_delete.return_value = SimpleNamespace(
        message="Item removed from wishlist"
    )
    shopping_service.wishlist_get.return_value = SimpleNamespace(
        wishlist_id=1, items=[]
    )

    response = await shopping_client.post(
        "/wishlist/items/7/remove",
        data={"csrf_token": csrf_token},
        headers={"Origin": "http://testserver"},
    )

    assert response.status_code == 200
    assert "Kreasyon istek listenizden kaldırıldı." in response.text
    assert "Item removed from wishlist" not in response.text
    assert "İstek listeniz boş" in response.text
    shopping_service.wishlist_item_delete.assert_awaited_once_with(
        "customer-access-token", 7
    )
    shopping_service.wishlist_get.assert_awaited_once_with("customer-access-token")


@pytest.mark.asyncio
async def test_cart_service_errors_are_shown_in_turkish(
    shopping_client, shopping_service
):
    csrf_token = _authenticate(shopping_client)
    shopping_service.cart_item_post.side_effect = ConflictException(
        "Requested quantity exceeds available stock"
    )
    shopping_service.cart_get.return_value = _cart([_cart_item()])

    response = await shopping_client.post(
        "/cart/items",
        data={"csrf_token": csrf_token, "variant_id": "18", "quantity": "99"},
        headers={"Origin": "http://testserver"},
    )

    assert response.status_code == 409
    assert "İstenen miktar mevcut stoktan fazla" in response.text
    assert "Requested quantity exceeds available stock" not in response.text


@pytest.mark.asyncio
async def test_missing_and_expired_access_cookie_redirect_to_safe_login_path(
    shopping_client, shopping_service
):
    missing = await shopping_client.get("/cart")

    assert missing.status_code == 303
    assert missing.headers["location"] == "/web/auth/login?next_path=/cart"
    shopping_service.cart_get.assert_not_awaited()

    shopping_client.cookies.set("access_token", "expired-token")
    shopping_service.cart_get.side_effect = UnauthorizedException("expired")
    expired = await shopping_client.get("/cart")

    assert expired.status_code == 303
    assert expired.headers["location"] == "/web/auth/login?next_path=/cart"
    shopping_service.cart_get.assert_awaited_once_with("expired-token")


@pytest.mark.asyncio
async def test_checkout_service_errors_are_shown_in_turkish(
    shopping_client,
    shopping_service,
    accounts_service,
    orders_service,
):
    csrf_token = _authenticate(shopping_client)
    shopping_service.cart_get.return_value = _cart([_cart_item()])
    accounts_service.me_addresses_get.return_value = SimpleNamespace(
        addresses=[_address()]
    )
    orders_service.checkout.side_effect = ConflictException("Order could not be placed")

    response = await shopping_client.post(
        "/checkout",
        data={
            "csrf_token": csrf_token,
            "shipping_address_id": "4",
            "method": "Credit Card",
            "installment_count": "1",
        },
        headers={"Origin": "http://testserver"},
    )

    assert response.status_code == 409
    assert "Siparişiniz oluşturulamadı" in response.text
    assert "Order could not be placed" not in response.text


@pytest.mark.asyncio
async def test_checkout_renders_address_payment_method_and_server_total(
    shopping_client, shopping_service, accounts_service
):
    _authenticate(shopping_client)
    shopping_service.cart_get.return_value = _cart([_cart_item()])
    accounts_service.me_addresses_get.return_value = SimpleNamespace(
        addresses=[_address()]
    )
    accounts_service.me_earchive_get.return_value = SimpleNamespace(
        earchive=SimpleNamespace(
            customer_type="Company",
            company_title="Örnek Ltd.",
            tax_office="Kadıköy",
            tax_number="1234567890",
            tc_no=None,
        )
    )

    response = await shopping_client.get("/checkout?coupon_code=BAHAR25")

    assert response.status_code == 200
    assert 'id="coupon-code" name="coupon_code"' in response.text
    assert 'value="BAHAR25"' in response.text
    assert "Varyant indirimi" in response.text
    assert "Kayıtlı e-arşiv profilimi kullan" in response.text
    assert "Örnek Ltd." in response.text
    assert "Kadıköy" in response.text
    assert "1234567890" in response.text
    assert 'name="use_billing_profile"' in response.text
    assert "Siparişinizi tamamlayın" in response.text
    assert "Ada Yılmaz" in response.text
    assert 'name="shipping_address_id"' in response.text
    assert 'value="Credit Card"' in response.text
    assert 'value="Bank Transfer"' in response.text
    assert "220,00 ₺" in " ".join(response.text.split())
    assert "mock ödeme servisine gönderilir" in response.text
    assert 'name="card_number"' not in response.text


@pytest.mark.asyncio
async def test_checkout_empty_address_uses_compact_guidance(
    shopping_client, shopping_service, accounts_service
):
    _authenticate(shopping_client)
    shopping_service.cart_get.return_value = _cart([_cart_item()])
    accounts_service.me_addresses_get.return_value = SimpleNamespace(addresses=[])

    response = await shopping_client.get("/checkout")

    assert response.status_code == 200
    assert 'class="checkout-address-empty" role="status"' in response.text
    assert "Teslimat adresi ekle" in response.text
    assert 'class="checkout-billing-note" role="note"' in response.text
    assert "Bireysel alışverişte fatura profili gerekmez." in response.text


@pytest.mark.asyncio
async def test_checkout_posts_order_then_redirects_to_mock_payment(
    shopping_client,
    shopping_service,
    accounts_service,
    orders_service,
    payments_service,
):
    csrf = _authenticate(shopping_client)
    shopping_service.cart_get.return_value = _cart([_cart_item()])
    accounts_service.me_addresses_get.return_value = SimpleNamespace(
        addresses=[_address()]
    )
    orders_service.checkout.return_value = SimpleNamespace(
        order=SimpleNamespace(
            order_id=42, order_number="ORD-42", total_price=Decimal("220.00")
        ),
        items=[],
    )
    payments_service.create_payment.return_value = SimpleNamespace(
        gateway_redirect_url="http://mockserver:8001/checkout-sim/17"
    )

    response = await shopping_client.post(
        "/checkout",
        data={
            "csrf_token": csrf,
            "shipping_address_id": "4",
            "method": "Credit Card",
            "installment_count": "3",
            "coupon_code": "BAHAR25",
        },
        headers={"Origin": "http://testserver"},
    )

    assert response.status_code == 303
    assert response.headers["location"] == "http://mockserver:8001/checkout-sim/17"
    order_request = orders_service.checkout.await_args.args[1]
    assert order_request.shipping_address_id == 4
    assert order_request.coupon_code == "BAHAR25"
    assert order_request.use_billing_profile is False
    payment_request = payments_service.create_payment.await_args.args[1]
    assert payment_request.order_id == 42
    assert payment_request.method == "Credit Card"
    assert payment_request.installment_count == 3
    assert payments_service.create_payment.await_args.kwargs["return_url"] == (
        "http://testserver/account/orders/42"
    )


@pytest.mark.asyncio
async def test_checkout_uses_saved_billing_profile_when_selected(
    shopping_client,
    shopping_service,
    accounts_service,
    orders_service,
    payments_service,
):
    csrf = _authenticate(shopping_client)
    shopping_service.cart_get.return_value = _cart([_cart_item()])
    accounts_service.me_addresses_get.return_value = SimpleNamespace(
        addresses=[_address()]
    )
    accounts_service.me_earchive_get.return_value = SimpleNamespace(
        earchive=SimpleNamespace(
            customer_type="Company",
            company_title="Örnek Ltd.",
            tax_office="Kadıköy",
            tax_number="1234567890",
            tc_no=None,
        )
    )
    orders_service.checkout.return_value = SimpleNamespace(
        order=SimpleNamespace(
            order_id=42, order_number="ORD-42", total_price=Decimal("220.00")
        ),
        items=[],
    )
    payments_service.create_payment.return_value = SimpleNamespace(
        gateway_redirect_url="http://mockserver:8001/checkout-sim/17"
    )

    response = await shopping_client.post(
        "/checkout",
        data={
            "csrf_token": csrf,
            "shipping_address_id": "4",
            "method": "Credit Card",
            "installment_count": "1",
            "use_billing_profile": "true",
        },
        headers={"Origin": "http://testserver"},
    )

    assert response.status_code == 303
    order_request = orders_service.checkout.await_args.args[1]
    assert order_request.use_billing_profile is True


@pytest.mark.asyncio
async def test_checkout_payment_failure_shows_single_pending_order_card(
    shopping_client,
    shopping_service,
    accounts_service,
    orders_service,
    payments_service,
):
    csrf = _authenticate(shopping_client)
    shopping_service.cart_get.return_value = _cart([_cart_item()])
    accounts_service.me_addresses_get.return_value = SimpleNamespace(
        addresses=[_address()]
    )
    orders_service.checkout.return_value = SimpleNamespace(
        order=SimpleNamespace(
            order_id=42, order_number="ORD-42", total_price=Decimal("220.00")
        ),
        items=[],
    )
    payments_service.create_payment.side_effect = RuntimeError("mock unavailable")

    response = await shopping_client.post(
        "/checkout",
        data={
            "csrf_token": csrf,
            "shipping_address_id": "4",
            "method": "Credit Card",
            "installment_count": "1",
        },
        headers={"Origin": "http://testserver"},
    )

    assert response.status_code == 502
    assert 'class="section checkout-page checkout-result-page"' in response.text
    assert "ORD-42" in response.text
    assert response.text.count("Ödeme şu anda başlatılamadı") == 1
    assert 'class="notice notice-danger"' not in response.text
    assert "Siparişinizi tamamlayın" not in response.text


@pytest.mark.asyncio
async def test_product_add_routes_validate_csrf_and_call_existing_services(
    shopping_client, shopping_service
):
    csrf = _authenticate(shopping_client)
    shopping_service.cart_item_post.return_value = SimpleNamespace(
        cart_item=SimpleNamespace()
    )
    shopping_service.wishlist_item_post.return_value = SimpleNamespace(
        wishlist_item=SimpleNamespace()
    )

    cart_response = await shopping_client.post(
        "/cart/items",
        data={"csrf_token": csrf, "variant_id": "18", "quantity": "2"},
        headers={"Origin": "http://testserver"},
    )
    wishlist_response = await shopping_client.post(
        "/wishlist/items",
        data={"csrf_token": csrf, "variant_id": "18", "quantity": "2"},
        headers={"Origin": "http://testserver"},
    )

    assert cart_response.status_code == 303
    assert cart_response.headers["location"] == "/cart?added=1"
    assert wishlist_response.status_code == 303
    assert wishlist_response.headers["location"] == "/wishlist?added=1"
    cart_payload = shopping_service.cart_item_post.await_args.args[1]
    assert cart_payload.variant_id == 18
    assert cart_payload.quantity == 2
    wishlist_payload = shopping_service.wishlist_item_post.await_args.args[1]
    assert wishlist_payload.variant_id == 18
