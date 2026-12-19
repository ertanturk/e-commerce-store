import json
import logging
from decimal import Decimal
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
)
from src.utils.exceptions.exceptions import (
    ConflictException,
    InternalServerException,
    UnauthorizedException,
)
from src.web.routes.accounts import router
from src.web.routes.authentication import _new_csrf_pair


@pytest_asyncio.fixture
async def account_client():
    web_app = FastAPI()
    web_app.mount("/static", StaticFiles(directory="src/web/static"), name="static")
    web_app.include_router(router)
    accounts = SimpleNamespace(
        me_get=AsyncMock(),
        me_patch=AsyncMock(),
        me_delete=AsyncMock(),
        me_deactivate=AsyncMock(),
        me_addresses_get=AsyncMock(),
        me_addresses_post=AsyncMock(),
        me_addresses_patch=AsyncMock(),
        me_addresses_delete=AsyncMock(),
        me_phone_post=AsyncMock(),
        me_phone_patch=AsyncMock(),
        me_phone_delete=AsyncMock(),
        me_earchive_get=AsyncMock(),
        me_earchive_put=AsyncMock(),
    )
    payments = SimpleNamespace(refund_payment=AsyncMock())
    orders = SimpleNamespace(list=AsyncMock(), get=AsyncMock(), payments=payments)
    web_app.dependency_overrides[get_accounts_service] = lambda: accounts
    web_app.dependency_overrides[get_orders_service] = lambda: orders
    web_app.dependency_overrides[get_payments_service] = lambda: payments
    async with AsyncClient(
        transport=ASGITransport(app=web_app), base_url="http://testserver"
    ) as client:
        yield client, accounts, orders


def _login(client: AsyncClient, token: str = "server-only-token") -> str:
    csrf, signed_cookie = _new_csrf_pair()
    client.cookies.set("access_token", token)
    client.cookies.set("csrf_token", signed_cookie)
    return csrf


def _profile():
    return SimpleNamespace(
        person=SimpleNamespace(
            person_id=7,
            first_name="Aylin",
            middle_name=None,
            last_name="Yılmaz",
            email="aylin@example.test",
            username="aylin",
            role="Customer",
            status="Active",
            created_at=SimpleNamespace(strftime=lambda _: "01.01.2025"),
            updated_at=None,
        ),
        phones=[],
        addresses=[],
        earchive=None,
    )


@pytest.mark.asyncio
async def test_missing_or_expired_cookie_redirects_to_local_login(account_client):
    client, _, orders = account_client
    response = await client.get("/account/orders?page=3")
    assert response.status_code == 303
    assert (
        response.headers["location"]
        == "/web/auth/login?next=%2Faccount%2Forders%3Fpage%3D3"
    )

    client.cookies.set("access_token", "expired")
    orders.get.side_effect = UnauthorizedException("expired")
    expired = await client.get("/account/orders/12")
    assert expired.status_code == 303
    assert (
        expired.headers["location"] == "/web/auth/login?next=%2Faccount%2Forders%2F12"
    )


@pytest.mark.asyncio
async def test_profile_reads_cookie_token_without_rendering_it(account_client):
    client, accounts, _ = account_client
    _login(client)
    accounts.me_get.return_value = _profile()

    response = await client.get("/account/profile")

    assert response.status_code == 200
    assert "Aylin" in response.text
    assert 'class="profile-form-grid"' in response.text
    assert "Şifre değiştir" in response.text
    assert "server-only-token" not in response.text
    accounts.me_get.assert_awaited_once_with("server-only-token")


@pytest.mark.asyncio
async def test_account_service_server_error_is_logged_and_rendered_safely(
    account_client, caplog
):
    client, accounts, _ = account_client
    _login(client)
    accounts.me_get.side_effect = InternalServerException("account database failed")

    with caplog.at_level(logging.ERROR, logger="src.web.routes.accounts"):
        response = await client.get("/account/profile")

    assert response.status_code == 500
    assert "account database failed" not in response.text
    assert any(
        record.name == "src.web.routes.accounts" and record.levelno == logging.ERROR
        for record in caplog.records
    )


@pytest.mark.asyncio
async def test_account_overview_renders_empty_and_populated_orders(account_client):
    client, accounts, orders = account_client
    _login(client)
    accounts.me_get.return_value = _profile()
    orders.list.return_value = SimpleNamespace(items=[])

    empty_response = await client.get("/account")

    assert empty_response.status_code == 200
    assert "Henüz siparişiniz bulunmuyor" in empty_response.text
    assert 'class="content-card account-summary-card"' in empty_response.text
    assert "account-overview" in empty_response.text

    order = SimpleNamespace(
        order_id=81,
        order_number="ORD-81",
        created_at=SimpleNamespace(strftime=lambda _: "03.02.2025"),
        status="Paid",
        total_price=Decimal("123.45"),
    )
    orders.list.return_value = SimpleNamespace(items=[order])

    populated_response = await client.get("/account")

    assert populated_response.status_code == 200
    assert "ORD-81" in populated_response.text
    assert "123.45 ₺" in populated_response.text


@pytest.mark.asyncio
async def test_profile_mutation_requires_csrf_and_same_origin(account_client):
    client, accounts, _ = account_client
    csrf = _login(client)
    response = await client.post(
        "/account/profile",
        data={"csrf_token": "incorrect", "first_name": "Yeni"},
        headers={"Origin": "http://testserver"},
    )
    assert response.status_code == 403
    accounts.me_get.assert_not_awaited()
    accounts.me_patch.assert_not_awaited()

    response = await client.post(
        "/account/profile",
        data={"csrf_token": csrf, "first_name": "Yeni"},
        headers={"Origin": "https://attacker.example"},
    )
    assert response.status_code == 403
    accounts.me_patch.assert_not_awaited()


@pytest.mark.asyncio
async def test_profile_validation_preserves_non_secret_fields(account_client):
    client, accounts, _ = account_client
    csrf = _login(client)
    accounts.me_get.return_value = _profile()

    response = await client.post(
        "/account/profile",
        data={
            "csrf_token": csrf,
            "first_name": "Aylin Yeni",
            "middle_name": "",
            "last_name": "Yılmaz",
            "email": "not-an-email",
            "new_password": "never-echo-this",
        },
        headers={"Origin": "http://testserver"},
    )

    assert response.status_code == 422
    assert "Aylin Yeni" in response.text
    assert "not-an-email" in response.text
    assert "never-echo-this" not in response.text
    accounts.me_patch.assert_not_awaited()


@pytest.mark.asyncio
async def test_profile_business_error_preserves_form_and_keeps_password_private(
    account_client,
):
    client, accounts, _ = account_client
    csrf = _login(client)
    accounts.me_get.return_value = _profile()
    accounts.me_patch.side_effect = ConflictException("unverified email")

    response = await client.post(
        "/account/profile",
        data={
            "csrf_token": csrf,
            "first_name": "Aylin Güncel",
            "last_name": "Yılmaz",
            "email": "new@example.com",
            "current_password": "secret-current",
            "new_password": "secret-new",
        },
        headers={"Origin": "http://testserver"},
    )

    assert response.status_code == 409
    assert "Aylin Güncel" in response.text
    assert "new@example.com" in response.text
    assert "secret-current" not in response.text
    assert "secret-new" not in response.text


@pytest.mark.asyncio
async def test_address_create_uses_contract_and_redirects_after_success(account_client):
    client, accounts, _ = account_client
    csrf = _login(client)
    accounts.me_addresses_get.return_value = SimpleNamespace(addresses=[])
    accounts.me_addresses_post.return_value = SimpleNamespace(address=SimpleNamespace())

    response = await client.post(
        "/account/addresses",
        data={
            "csrf_token": csrf,
            "title": "Ev",
            "recipient_name": "Aylin Yılmaz",
            "recipient_phone": "+905551112233",
            "country": "Türkiye",
            "province": "İstanbul",
            "district": "Kadıköy",
            "neighborhood": "Moda",
            "street": "Örnek Sokak",
            "building_no": "4",
            "apartment_no": "2",
            "zip_code": "34710",
            "is_default": "on",
        },
        headers={"Origin": "http://testserver"},
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/account/addresses?saved=1"
    payload = accounts.me_addresses_post.await_args.args[1]
    assert payload.title == "Ev"
    assert payload.province == "İstanbul"
    assert payload.is_default is True


@pytest.mark.asyncio
async def test_address_list_renders_saved_address_edit_and_csrf_forms(account_client):
    client, accounts, _ = account_client
    _login(client)
    accounts.me_addresses_get.return_value = SimpleNamespace(
        addresses=[
            SimpleNamespace(
                address_id=9,
                title="Ev",
                recipient_name="Aylin Yılmaz",
                recipient_phone="+905551112233",
                country="Türkiye",
                province="İstanbul",
                district="Kadıköy",
                neighborhood="Moda",
                street="Örnek Sokak",
                building_no="4",
                apartment_no="2",
                zip_code="34710",
                is_default=True,
            )
        ]
    )

    response = await client.get("/account/addresses")

    assert response.status_code == 200
    assert "Aylin Yılmaz" in response.text
    assert "/account/addresses/9/edit" in response.text
    assert 'class="address-editor"' in response.text
    assert 'class="address-card-body"' in response.text
    assert 'class="address-location"' in response.text
    assert 'class="address-contact"' in response.text
    assert "ADRES ETİKETİ" in response.text
    assert "ALICI" in response.text
    assert "TELEFON" in response.text
    assert (
        '<form action="/account/addresses" method="post" class="auth-form account-form address-form">'
        in response.text
    )
    assert "<</h1>form" not in response.text
    assert 'name="csrf_token"' in response.text


@pytest.mark.asyncio
async def test_billing_validation_keeps_entered_company_fields(account_client):
    client, accounts, _ = account_client
    csrf = _login(client)

    response = await client.post(
        "/account/billing",
        data={
            "csrf_token": csrf,
            "customer_type": "Company",
            "company_title": "Örnek Tasarım Ltd.",
            "tax_office": "Kadıköy",
            "tax_number": "12345678901",
        },
        headers={"Origin": "http://testserver"},
    )

    assert response.status_code == 422
    assert "Örnek Tasarım Ltd." in response.text
    assert "Kadıköy" in response.text
    accounts.me_earchive_put.assert_not_awaited()


@pytest.mark.asyncio
async def test_billing_page_has_separate_person_and_company_fields(account_client):
    client, accounts, _ = account_client
    _login(client)
    accounts.me_earchive_get.return_value = SimpleNamespace(earchive=None)

    response = await client.get("/account/billing")

    assert response.status_code == 200
    assert "data-billing-type" in response.text
    assert 'data-billing-fields="Individual"' in response.text
    assert 'data-billing-fields="Company"' in response.text
    assert "Bireysel fatura bilgileri" in response.text
    assert "Şirket fatura bilgileri" in response.text


@pytest.mark.asyncio
async def test_existing_billing_profile_is_shown_with_prefilled_edit_form(
    account_client,
):
    client, accounts, _ = account_client
    _login(client)
    accounts.me_earchive_get.return_value = SimpleNamespace(
        earchive=SimpleNamespace(
            earchive_id=12,
            person_id=7,
            customer_type="Company",
            company_title="Örnek Tasarım Ltd.",
            tc_no=None,
            tax_office="Kadıköy",
            tax_number="1234567890",
        )
    )

    response = await client.get("/account/billing")

    assert response.status_code == 200
    assert "Fatura profiliniz" in response.text
    assert "Şirket" in response.text
    assert "Örnek Tasarım Ltd." in response.text
    assert "Kadıköy" in response.text
    assert "1234567890" in response.text
    assert "Fatura bilgilerini düzenle" in response.text
    assert 'value="Örnek Tasarım Ltd."' in response.text
    assert 'value="Kadıköy"' in response.text
    assert 'value="1234567890"' in response.text
    assert "Henüz fatura profili yok" not in response.text


@pytest.mark.asyncio
async def test_individual_billing_profile_shows_saved_identity_number(account_client):
    client, accounts, _ = account_client
    _login(client)
    accounts.me_earchive_get.return_value = SimpleNamespace(
        earchive=SimpleNamespace(
            earchive_id=13,
            person_id=7,
            customer_type="Individual",
            company_title=None,
            tc_no="12341251512",
            tax_office=None,
            tax_number=None,
        )
    )

    response = await client.get("/account/billing")

    assert response.status_code == 200
    assert "Fatura profiliniz" in response.text
    assert "T.C. kimlik numarası" in response.text
    assert "12341251512" in response.text
    assert 'value="12341251512"' in response.text
    assert "Fatura bilgilerini güncelle" in response.text


@pytest.mark.asyncio
async def test_order_history_is_paginated_and_uses_orders_service(account_client):
    client, _, orders = account_client
    _login(client)
    order = SimpleNamespace(
        order_id=81,
        order_number="ORD-81",
        created_at=SimpleNamespace(strftime=lambda _: "03.02.2025"),
        status="Paid",
        total_price=Decimal("123.45"),
    )
    orders.list.return_value = SimpleNamespace(
        items=[order],
        pagination=SimpleNamespace(page=2, limit=10, total_items=11, total_pages=2),
    )

    response = await client.get("/account/orders?page=2")

    assert response.status_code == 200
    assert "ORD-81" in response.text
    assert 'class="order-history-card"' in response.text
    assert 'data-status="Paid"' in response.text
    assert "Ödendi" in response.text
    assert "Sipariş detayları" in response.text
    assert "/account/orders?page=1" in response.text
    query = orders.list.await_args.args[1]
    assert query.page == 2
    assert query.limit == 10


@pytest.mark.asyncio
async def test_account_status_page_offers_temporary_and_permanent_actions(
    account_client,
):
    client, _, _ = account_client
    _login(client)

    response = await client.get("/account/close")

    assert response.status_code == 200
    assert "Hesap durumu" in response.text
    assert "Hesabınızı askıya alın" in response.text
    assert "Hesabınızdan çıkış yapılır" in response.text
    assert 'action="/account/suspend"' in response.text
    assert "Hesabınızı kalıcı olarak kapatın" in response.text
    assert 'action="/account/close"' in response.text


@pytest.mark.asyncio
async def test_account_suspension_requires_confirmation_and_csrf(account_client):
    client, accounts, _ = account_client
    csrf = _login(client)
    response = await client.post(
        "/account/suspend",
        data={"csrf_token": csrf, "confirmation": "no"},
        headers={"Origin": "http://testserver"},
    )
    assert response.status_code == 422
    assert 'value="no"' in response.text
    accounts.me_deactivate.assert_not_awaited()

    accounts.me_deactivate.return_value = SimpleNamespace(
        message="Account suspended successfully"
    )
    response = await client.post(
        "/account/suspend",
        data={"csrf_token": csrf, "confirmation": "ASKIYA AL"},
        headers={"Origin": "http://testserver"},
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/web/auth/login?suspended=1"
    assert any(
        "Max-Age=0" in value for value in response.headers.get_list("set-cookie")
    )
    accounts.me_deactivate.assert_awaited_once_with("server-only-token")


@pytest.mark.asyncio
async def test_account_closure_requires_explicit_confirmation_and_csrf(account_client):
    client, accounts, _ = account_client
    csrf = _login(client)
    response = await client.post(
        "/account/close",
        data={"csrf_token": csrf, "confirmation": "no"},
        headers={"Origin": "http://testserver"},
    )
    assert response.status_code == 422
    assert 'value="no"' in response.text
    accounts.me_delete.assert_not_awaited()

    accounts.me_delete.return_value = SimpleNamespace(message="closed")
    response = await client.post(
        "/account/close",
        data={"csrf_token": csrf, "confirmation": "KAPAT"},
        headers={"Origin": "http://testserver"},
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/web/auth/login?closed=1"
    assert any(
        "Max-Age=0" in value for value in response.headers.get_list("set-cookie")
    )
    accounts.me_delete.assert_awaited_once_with("server-only-token")


@pytest.mark.asyncio
async def test_address_default_and_delete_use_account_service(account_client):
    client, accounts, _ = account_client
    csrf = _login(client)
    accounts.me_addresses_patch.return_value = SimpleNamespace(
        address=SimpleNamespace(address_id=9)
    )
    accounts.me_addresses_delete.return_value = SimpleNamespace(message="deleted")

    default_response = await client.post(
        "/account/addresses/9/default",
        data={"csrf_token": csrf},
        headers={"Origin": "http://testserver"},
    )
    assert default_response.status_code == 303
    patch_args = accounts.me_addresses_patch.await_args.args
    assert patch_args[:2] == ("server-only-token", 9)
    assert patch_args[2].is_default is True

    delete_response = await client.post(
        "/account/addresses/9/delete",
        data={"csrf_token": csrf},
        headers={"Origin": "http://testserver"},
    )
    assert delete_response.status_code == 303
    assert delete_response.headers["location"] == "/account/addresses?deleted=1"
    accounts.me_addresses_delete.assert_awaited_once_with("server-only-token", 9)


@pytest.mark.asyncio
async def test_order_detail_uses_order_service(account_client):
    client, _, orders = account_client
    _login(client)
    detail = SimpleNamespace(
        order=SimpleNamespace(
            order_id=42,
            order_number="ORD-42",
            created_at=SimpleNamespace(strftime=lambda _: "04.03.2025 10:00"),
            status="Delivered",
            total_price=Decimal("88.50"),
            billing_tc_no="12345678901",
            shipping_address_snapshot=json.dumps(
                {
                    "title": "Ev",
                    "recipient_name": "Ada Yılmaz",
                    "recipient_phone": "+905551234567",
                    "country": "Türkiye",
                    "province": "İstanbul",
                    "district": "Kadıköy",
                    "neighborhood": "Moda",
                    "street": "Örnek Sokak",
                    "building_no": "12",
                    "apartment_no": "3",
                    "zip_code": "34700",
                },
                ensure_ascii=False,
            ),
            billing_snapshot=json.dumps(
                {
                    "customer_type": "Individual",
                    "recipient_name": "Ada Yılmaz",
                    "recipient_phone": "+905551234567",
                    "billing_address": {
                        "country": "Türkiye",
                        "province": "İstanbul",
                        "district": "Kadıköy",
                        "neighborhood": "Moda",
                        "street": "Örnek Sokak",
                        "building_no": "12",
                        "apartment_no": "3",
                        "zip_code": "34700",
                    },
                },
                ensure_ascii=False,
            ),
        ),
        items=[],
        shipments=[
            SimpleNamespace(
                type="Outbound",
                carrier="Mock Carrier",
                tracking_number="MOCK-8",
                tracking_url="https://carrier.example/track/MOCK-8",
                status="Delivered",
            )
        ],
        payments=[
            SimpleNamespace(
                payment_id=14,
                order_id=42,
                parent_payment_id=None,
                type="Charge",
                method="Credit Card",
                status="Succeeded",
                amount=Decimal("88.50"),
                created_at=SimpleNamespace(strftime=lambda _: "04.03.2025 10:00"),
            )
        ],
        coupon_usage=None,
    )
    orders.get.return_value = detail

    response = await client.get("/account/orders/42")

    assert response.status_code == 200
    assert "ORD-42" in response.text
    assert "Teslim edildi" in response.text
    assert "Ada Yılmaz" in response.text
    assert "Örnek Sokak" in response.text
    assert "FATURA BİLGİLERİ" in response.text
    assert "T.C. kimlik numarası" in response.text
    assert "12345678901" in response.text
    assert "Kargo bilgileri" in response.text
    assert "Mock Carrier" in response.text
    assert "Takip numarası" in response.text
    assert "MOCK-8" in response.text
    assert "Kargoyu takip et" in response.text
    assert 'class="order-shipment-list"' in response.text
    assert "Ödeme ve iadeler" in response.text
    assert "Tam tutarı iade et" in response.text
    assert "/account/orders/42/refunds/14" in response.text
    assert '"recipient_name"' not in response.text
    orders.get.assert_awaited_once_with("server-only-token", 42)


@pytest.mark.asyncio
async def test_order_refund_posts_full_charge_and_redirects_with_result(account_client):
    client, _, orders = account_client
    csrf = _login(client)
    charge = SimpleNamespace(
        payment_id=14,
        order_id=42,
        parent_payment_id=None,
        type="Charge",
        status="Succeeded",
        amount=Decimal("88.50"),
    )
    orders.get.return_value = SimpleNamespace(payments=[charge])

    response = await client.post(
        "/account/orders/42/refunds/14",
        data={"csrf_token": csrf},
        headers={"Origin": "http://testserver"},
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/account/orders/42?refund=success"
    orders.payments.refund_payment.assert_awaited_once()
    args = orders.payments.refund_payment.await_args.args
    assert args[0] == "server-only-token"
    assert args[1] == 14
    assert args[2].amount == Decimal("88.50")


@pytest.mark.asyncio
async def test_order_refund_rejects_bad_csrf(account_client):
    client, _, orders = account_client
    _login(client)

    response = await client.post(
        "/account/orders/42/refunds/14",
        data={"csrf_token": "invalid"},
        headers={"Origin": "http://testserver"},
    )

    assert response.status_code == 403
    orders.payments.refund_payment.assert_not_awaited()


@pytest.mark.asyncio
async def test_phone_management_adds_and_selects_primary_number(account_client):
    client, accounts, _ = account_client
    csrf = _login(client)
    accounts.me_get.return_value = _profile()
    accounts.me_phone_post.return_value = SimpleNamespace(
        phone_number=SimpleNamespace()
    )

    page = await client.get("/account/phones")
    assert page.status_code == 200
    assert 'name="is_primary"' in page.text
    assert 'class="checkbox-field"' in page.text
    assert "Telefonlarım" in page.text

    response = await client.post(
        "/account/phones",
        data={
            "csrf_token": csrf,
            "calling_code": "90",
            "phone_number": "5551234567",
            "is_primary": "on",
        },
        headers={"Origin": "http://testserver"},
    )

    assert response.status_code == 303
    payload = accounts.me_phone_post.await_args.args[1]
    assert payload.calling_code == "90"
    assert payload.phone_number == "5551234567"
    assert payload.is_primary is True

    accounts.me_phone_patch.return_value = SimpleNamespace(
        phone_number=SimpleNamespace()
    )
    response = await client.post(
        "/account/phones/9/primary",
        data={"csrf_token": csrf},
        headers={"Origin": "http://testserver"},
    )
    assert response.status_code == 303
    assert accounts.me_phone_patch.await_args.args[1] == 9
    assert accounts.me_phone_patch.await_args.args[2].is_primary is True
