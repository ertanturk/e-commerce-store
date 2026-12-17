import pytest


@pytest.mark.asyncio
async def test_customer_and_admin_routers_are_mounted(client):
    account = await client.get("/account")
    cart = await client.get("/cart")
    wishlist = await client.get("/wishlist")
    admin = await client.get("/admin")
    checkout = await client.get("/checkout")

    assert account.status_code == 303
    assert account.headers["location"].startswith("/web/auth/login?")
    assert cart.status_code == 303
    assert wishlist.status_code == 303
    assert admin.status_code == 303
    assert admin.headers["location"].startswith("/web/auth/login?")
    assert checkout.status_code == 303
    assert checkout.headers["location"].startswith("/web/auth/login?")
