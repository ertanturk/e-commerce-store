"""Shopping service and router tests.

SQLite exercises persistence and concurrent request behavior only as a lightweight
functional check; it does not emulate SQL Server locking or isolation semantics.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID

import pytest
from sqlalchemy import text

from src.api.dependencies import get_shopping_service
from src.api.services import shopping as shopping_module
from src.api.services.shopping import ShoppingService
from src.database.models.main.main_model import (
    Cart,
    Product,
    ProductVariant,
    Wishlist,
)
from src.database.repositories.main import cart_repository, wishlist_repository
from src.main import app
from src.schemas.shopping import (
    AddCartItemRequest,
    AddWishlistItemRequest,
    CartItemEnvelope,
    CartResponse,
    UpdateCartItemRequest,
    WishlistItemEnvelope,
    WishlistResponse,
)
from src.utils.exceptions.exceptions import (
    ConflictException,
    InternalServerException,
    NotFoundException,
    UnauthorizedException,
)

TOKEN = "valid-shopping-token"
SESSION_TOKEN = UUID("c7fd9079-451b-4e2b-9434-2d835407c17b")
PERSON = SimpleNamespace(person_id=71)
NOW = datetime(2025, 1, 2, 3, 4, 5)


class _DBSession:
    """Small async session double for service transaction assertions."""

    def __init__(self, *, commit_error: Exception | None = None) -> None:
        self.commits = 0
        self.rollbacks = 0
        self.commit_error = commit_error

    async def commit(self) -> None:
        self.commits += 1
        if self.commit_error:
            raise self.commit_error

    async def rollback(self) -> None:
        self.rollbacks += 1

    async def execute(self, *_args: object, **_kwargs: object) -> object:
        return None

    async def get(self, *_args: object, **_kwargs: object) -> object:
        return None


@pytest.fixture
def service(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[ShoppingService, _DBSession, _DBSession]:
    main = _DBSession()
    telemetry = _DBSession()
    instance = ShoppingService(
        main, telemetry, SimpleNamespace(hash_token=lambda value: value)
    )

    async def authenticated_person(_raw_token: str) -> SimpleNamespace:
        return PERSON

    monkeypatch.setattr(instance, "_get_authenticated_person", authenticated_person)
    return instance, main, telemetry


def _cart_item(**overrides: object) -> SimpleNamespace:
    values = {
        "cart_item_id": 13,
        "cart_id": 8,
        "variant_id": 21,
        "quantity": 2,
        "added_at": NOW,
        "updated_at": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _wishlist_item(**overrides: object) -> SimpleNamespace:
    values = {
        "wishlist_item_id": 15,
        "wishlist_id": 9,
        "variant_id": 21,
        "added_at": NOW,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


@pytest.mark.asyncio
async def test_cart_get_maps_details_and_discount_summary(
    service: tuple[ShoppingService, _DBSession, _DBSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    instance, _, _ = service
    cart = SimpleNamespace(cart_id=8)
    variant = SimpleNamespace(
        variant_id=21,
        base_price=Decimal("20.00"),
        discount_price=Decimal("15.00"),
        kdv_rate=Decimal("10.00"),
        color="Blue",
        size="M",
        sku="SKU-21",
        stock=3,
        is_active=True,
        product_id=31,
    )
    product = SimpleNamespace(product_id=31, name="Jacket", is_active=True)
    monkeypatch.setattr(
        shopping_module,
        "get_cart_details",
        _async_return((cart, [(_cart_item(), variant, product, None)])),
    )

    response = await instance.cart_get(TOKEN)

    assert isinstance(response, CartResponse)
    assert response.cart_id == 8
    assert response.items[0].product_name == "Jacket"
    assert response.items[0].line_total == Decimal("30.00")
    assert response.items[0].is_available is True
    assert response.summary.subtotal == Decimal("40.00")
    assert response.summary.variant_discount == Decimal("10.00")
    assert response.summary.items_total == Decimal("30.00")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("inactive_variant", "inactive_product", "stock", "expected"),
    [(True, False, 5, False), (False, True, 5, False), (False, False, 1, False)],
)
async def test_cart_get_reports_unavailable_line(
    service: tuple[ShoppingService, _DBSession, _DBSession],
    monkeypatch: pytest.MonkeyPatch,
    inactive_variant: bool,
    inactive_product: bool,
    stock: int,
    expected: bool,
) -> None:
    instance, _, _ = service
    variant = SimpleNamespace(
        variant_id=21,
        base_price=Decimal(10),
        discount_price=None,
        kdv_rate=Decimal(0),
        color=None,
        size=None,
        sku="sku",
        stock=stock,
        is_active=not inactive_variant,
        product_id=31,
    )
    product = SimpleNamespace(
        product_id=31, name="Item", is_active=not inactive_product
    )
    monkeypatch.setattr(
        shopping_module,
        "get_cart_details",
        _async_return(
            (SimpleNamespace(cart_id=8), [(_cart_item(), variant, product, None)])
        ),
    )

    result = await instance.cart_get(TOKEN)

    assert result.items[0].is_available is expected


@pytest.mark.asyncio
async def test_cart_get_missing_and_database_failure(
    service: tuple[ShoppingService, _DBSession, _DBSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    instance, _, _ = service
    monkeypatch.setattr(shopping_module, "get_cart_details", _async_return(None))
    with pytest.raises(NotFoundException, match="Cart not found"):
        await instance.cart_get(TOKEN)

    async def fail(*_args: object) -> None:
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(shopping_module, "get_cart_details", fail)
    with pytest.raises(InternalServerException, match="Failed to retrieve cart"):
        await instance.cart_get(TOKEN)


@pytest.mark.asyncio
async def test_cart_add_success_and_stock_or_inactive_conflicts(
    service: tuple[ShoppingService, _DBSession, _DBSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    instance, main, _ = service
    monkeypatch.setattr(
        shopping_module, "get_cart_by_person", _async_return(SimpleNamespace(cart_id=8))
    )
    variant = SimpleNamespace(variant_id=21, product_id=31, is_active=True)
    monkeypatch.setattr(
        instance.main_database,
        "execute",
        _execute_one((variant, SimpleNamespace(is_active=True))),
    )
    monkeypatch.setattr(shopping_module, "add_cart_item", _async_return(_cart_item()))
    monkeypatch.setattr(instance, "_record_event", _async_return(None))

    response = await instance.cart_item_post(
        TOKEN, AddCartItemRequest(variant_id=21, quantity=2)
    )

    assert isinstance(response, CartItemEnvelope)
    assert response.cart_item.quantity == 2
    assert main.commits == 1

    monkeypatch.setattr(
        instance.main_database,
        "execute",
        _execute_one((variant, SimpleNamespace(is_active=False))),
    )
    with pytest.raises(ConflictException, match="inactive"):
        await instance.cart_item_post(
            TOKEN, AddCartItemRequest(variant_id=21, quantity=1)
        )
    assert main.rollbacks == 1

    monkeypatch.setattr(
        instance.main_database,
        "execute",
        _execute_one((variant, SimpleNamespace(is_active=True))),
    )
    monkeypatch.setattr(shopping_module, "add_cart_item", _async_return(None))
    with pytest.raises(ConflictException, match="stock"):
        await instance.cart_item_post(
            TOKEN, AddCartItemRequest(variant_id=21, quantity=99)
        )


@pytest.mark.asyncio
async def test_cart_add_missing_cart_or_variant_and_commit_failure(
    service: tuple[ShoppingService, _DBSession, _DBSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    instance, main, _ = service
    monkeypatch.setattr(shopping_module, "get_cart_by_person", _async_return(None))
    with pytest.raises(NotFoundException, match="Cart not found"):
        await instance.cart_item_post(
            TOKEN, AddCartItemRequest(variant_id=21, quantity=1)
        )
    assert main.rollbacks == 1

    monkeypatch.setattr(
        shopping_module, "get_cart_by_person", _async_return(SimpleNamespace(cart_id=8))
    )
    monkeypatch.setattr(instance.main_database, "execute", _execute_one(None))
    with pytest.raises(NotFoundException, match="variant"):
        await instance.cart_item_post(
            TOKEN, AddCartItemRequest(variant_id=21, quantity=1)
        )
    assert main.rollbacks == 2

    variant = SimpleNamespace(variant_id=21, product_id=31, is_active=True)
    monkeypatch.setattr(
        instance.main_database,
        "execute",
        _execute_one((variant, SimpleNamespace(is_active=True))),
    )
    monkeypatch.setattr(shopping_module, "add_cart_item", _async_return(_cart_item()))
    main.commit_error = RuntimeError("write failed")
    with pytest.raises(InternalServerException, match="Failed to add"):
        await instance.cart_item_post(
            TOKEN, AddCartItemRequest(variant_id=21, quantity=1)
        )
    assert main.rollbacks == 3


@pytest.mark.asyncio
async def test_cart_update_success_not_owned_stock_and_database_failure(
    service: tuple[ShoppingService, _DBSession, _DBSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    instance, main, _ = service
    item = _cart_item()
    monkeypatch.setattr(shopping_module, "get_cart_item", _async_return(item))
    monkeypatch.setattr(
        shopping_module,
        "update_cart_item_quantity",
        _async_return(_cart_item(quantity=4)),
    )
    monkeypatch.setattr(instance, "_record_event", _async_return(None))

    result = await instance.cart_item_patch(
        TOKEN, 13, UpdateCartItemRequest(quantity=4)
    )
    assert result.cart_item.quantity == 4
    assert main.commits == 1

    monkeypatch.setattr(shopping_module, "get_cart_item", _async_return(None))
    with pytest.raises(NotFoundException, match="Cart item not found"):
        await instance.cart_item_patch(TOKEN, 999, UpdateCartItemRequest(quantity=4))

    monkeypatch.setattr(shopping_module, "get_cart_item", _async_return(item))
    monkeypatch.setattr(
        shopping_module, "update_cart_item_quantity", _async_return(None)
    )
    with pytest.raises(ConflictException, match="stock"):
        await instance.cart_item_patch(TOKEN, 13, UpdateCartItemRequest(quantity=99))

    async def fail(*_args: object) -> None:
        raise RuntimeError("database failure")

    monkeypatch.setattr(shopping_module, "update_cart_item_quantity", fail)
    with pytest.raises(InternalServerException, match="Failed to update"):
        await instance.cart_item_patch(TOKEN, 13, UpdateCartItemRequest(quantity=4))
    assert main.rollbacks >= 3


@pytest.mark.asyncio
async def test_cart_remove_owned_not_found_and_database_failure(
    service: tuple[ShoppingService, _DBSession, _DBSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    instance, main, _ = service
    item = _cart_item()
    monkeypatch.setattr(shopping_module, "get_cart_item", _async_return(item))
    monkeypatch.setattr(shopping_module, "delete_cart_item", _async_return(True))
    monkeypatch.setattr(instance, "_record_event", _async_return(None))

    response = await instance.cart_item_delete(TOKEN, 13)
    assert response.message == "Item removed from cart"
    assert main.commits == 1

    monkeypatch.setattr(shopping_module, "get_cart_item", _async_return(None))
    with pytest.raises(NotFoundException):
        await instance.cart_item_delete(TOKEN, 13)

    monkeypatch.setattr(shopping_module, "get_cart_item", _async_return(item))

    async def fail(*_args: object) -> bool:
        raise RuntimeError("delete failed")

    monkeypatch.setattr(shopping_module, "delete_cart_item", fail)
    with pytest.raises(InternalServerException, match="Failed to delete"):
        await instance.cart_item_delete(TOKEN, 13)
    assert main.rollbacks >= 2


@pytest.mark.asyncio
async def test_wishlist_get_success_missing_and_failure(
    service: tuple[ShoppingService, _DBSession, _DBSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    instance, _, _ = service
    variant = SimpleNamespace(
        variant_id=21,
        base_price=Decimal("19.00"),
        discount_price=Decimal("16.00"),
        color="Red",
        size="S",
        stock=0,
        is_active=True,
    )
    product = SimpleNamespace(product_id=31, name="Shirt", is_active=True)
    monkeypatch.setattr(
        shopping_module,
        "get_wishlist_details",
        _async_return(
            (
                SimpleNamespace(wishlist_id=9),
                [
                    (
                        _wishlist_item(),
                        variant,
                        product,
                        SimpleNamespace(
                            image_url="https://images.example.test/shirt.jpg"
                        ),
                    )
                ],
            )
        ),
    )
    result = await instance.wishlist_get(TOKEN)
    assert isinstance(result, WishlistResponse)
    assert result.items[0].product_name == "Shirt"
    assert result.items[0].primary_image_url == "https://images.example.test/shirt.jpg"
    assert result.items[0].in_stock is False

    monkeypatch.setattr(shopping_module, "get_wishlist_details", _async_return(None))
    with pytest.raises(NotFoundException, match="Wishlist not found"):
        await instance.wishlist_get(TOKEN)

    async def fail(*_args: object) -> None:
        raise RuntimeError("read failed")

    monkeypatch.setattr(shopping_module, "get_wishlist_details", fail)
    with pytest.raises(InternalServerException, match="Failed to retrieve wishlist"):
        await instance.wishlist_get(TOKEN)


@pytest.mark.asyncio
async def test_wishlist_add_duplicate_missing_and_database_failure(
    service: tuple[ShoppingService, _DBSession, _DBSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    instance, main, _ = service
    payload = AddWishlistItemRequest(variant_id=21)
    monkeypatch.setattr(
        shopping_module,
        "get_wishlist_by_person",
        _async_return(SimpleNamespace(wishlist_id=9)),
    )
    monkeypatch.setattr(
        instance.main_database, "get", _async_return(SimpleNamespace(product_id=31))
    )
    monkeypatch.setattr(
        shopping_module, "add_wishlist_item", _async_return(_wishlist_item())
    )
    monkeypatch.setattr(instance, "_record_event", _async_return(None))

    result = await instance.wishlist_item_post(TOKEN, payload)
    assert isinstance(result, WishlistItemEnvelope)
    assert result.wishlist_item.variant_id == 21
    assert main.commits == 1

    monkeypatch.setattr(shopping_module, "get_wishlist_by_person", _async_return(None))
    with pytest.raises(NotFoundException, match="Wishlist not found"):
        await instance.wishlist_item_post(TOKEN, payload)

    monkeypatch.setattr(
        shopping_module,
        "get_wishlist_by_person",
        _async_return(SimpleNamespace(wishlist_id=9)),
    )
    monkeypatch.setattr(instance.main_database, "get", _async_return(None))
    with pytest.raises(NotFoundException, match="variant"):
        await instance.wishlist_item_post(TOKEN, payload)

    monkeypatch.setattr(
        instance.main_database, "get", _async_return(SimpleNamespace(product_id=31))
    )
    monkeypatch.setattr(
        shopping_module,
        "add_wishlist_item",
        _async_raise(wishlist_repository.DuplicateWishlistItemError("duplicate")),
    )
    with pytest.raises(ConflictException, match="already"):
        await instance.wishlist_item_post(TOKEN, payload)

    async def fail(*_args: object) -> None:
        raise RuntimeError("write failed")

    monkeypatch.setattr(shopping_module, "add_wishlist_item", fail)
    with pytest.raises(InternalServerException, match="Failed to add item to wishlist"):
        await instance.wishlist_item_post(TOKEN, payload)
    assert main.rollbacks >= 3


@pytest.mark.asyncio
async def test_wishlist_remove_owned_not_found_and_failure(
    service: tuple[ShoppingService, _DBSession, _DBSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    instance, main, _ = service
    monkeypatch.setattr(shopping_module, "delete_wishlist_item", _async_return(True))
    monkeypatch.setattr(instance, "_record_event", _async_return(None))
    result = await instance.wishlist_item_delete(TOKEN, 15)
    assert result.message == "Item removed from wishlist"
    assert main.commits == 1

    monkeypatch.setattr(shopping_module, "delete_wishlist_item", _async_return(False))
    with pytest.raises(NotFoundException, match="Wishlist item not found"):
        await instance.wishlist_item_delete(TOKEN, 15)

    async def fail(*_args: object) -> bool:
        raise RuntimeError("delete failed")

    monkeypatch.setattr(shopping_module, "delete_wishlist_item", fail)
    with pytest.raises(InternalServerException, match="Failed to delete"):
        await instance.wishlist_item_delete(TOKEN, 15)


@pytest.mark.asyncio
async def test_shopping_authentication_and_best_effort_telemetry(
    service: tuple[ShoppingService, _DBSession, _DBSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    instance, _, telemetry = service
    await instance._record_event(None, PERSON.person_id, "cart_add", "/cart")
    assert telemetry.commits == telemetry.rollbacks == 0
    monkeypatch.setattr(shopping_module, "get_valid_token_by_hash", _async_return(None))
    with pytest.raises(UnauthorizedException):
        await ShoppingService._get_authenticated_person(instance, TOKEN)

    session = SimpleNamespace(session_id=4, person_id=None)
    monkeypatch.setattr(shopping_module, "get_session_by_token", _async_return(session))
    monkeypatch.setattr(shopping_module, "link_session_person", _async_return(session))
    created: list[object] = []

    async def create_events(_db: object, events: list[object]) -> None:
        created.extend(events)

    monkeypatch.setattr(shopping_module, "create_events", create_events)
    monkeypatch.setattr(
        shopping_module, "update_session_last_seen", _async_return(None)
    )

    await instance._record_event(
        SESSION_TOKEN, PERSON.person_id, "cart_add", "/cart", metadata={"quantity": 2}
    )
    assert len(created) == 1
    assert created[0].person_id == PERSON.person_id
    assert telemetry.commits == 1

    created.clear()
    session.person_id = 999
    await instance._record_event(SESSION_TOKEN, PERSON.person_id, "cart_add", "/cart")
    assert created == []
    assert telemetry.rollbacks == 1

    telemetry.commit_error = RuntimeError("telemetry down")
    session.person_id = PERSON.person_id
    await instance._record_event(SESSION_TOKEN, PERSON.person_id, "cart_add", "/cart")
    assert telemetry.rollbacks == 2


@pytest.mark.asyncio
async def test_router_auth_validation_status_and_response_shapes(client) -> None:
    class RouterService:
        async def cart_get(self, _token: str) -> CartResponse:
            return CartResponse(
                cart_id=8,
                items=[],
                summary={"subtotal": 0, "variant_discount": 0, "items_total": 0},
            )

        async def cart_item_post(
            self,
            _token: str,
            payload: AddCartItemRequest,
            session_token: UUID | None = None,
        ) -> CartItemEnvelope:
            return CartItemEnvelope(
                cart_item={
                    "cart_item_id": 13,
                    "cart_id": 8,
                    "variant_id": payload.variant_id,
                    "quantity": payload.quantity,
                    "added_at": NOW,
                    "updated_at": None,
                }
            )

        async def cart_item_patch(
            self,
            _token: str,
            item_id: int,
            payload: UpdateCartItemRequest,
            session_token: UUID | None = None,
        ) -> CartItemEnvelope:
            return CartItemEnvelope(
                cart_item={
                    "cart_item_id": item_id,
                    "cart_id": 8,
                    "variant_id": 21,
                    "quantity": payload.quantity,
                    "added_at": NOW,
                    "updated_at": None,
                }
            )

        async def cart_item_delete(
            self, _token: str, _item_id: int, session_token: UUID | None = None
        ):
            return {"message": "Item removed from cart"}

        async def wishlist_get(self, _token: str) -> WishlistResponse:
            return WishlistResponse(wishlist_id=9, items=[])

        async def wishlist_item_post(
            self,
            _token: str,
            payload: AddWishlistItemRequest,
            session_token: UUID | None = None,
        ) -> WishlistItemEnvelope:
            return WishlistItemEnvelope(
                wishlist_item={
                    "wishlist_item_id": 15,
                    "wishlist_id": 9,
                    "variant_id": payload.variant_id,
                    "added_at": NOW,
                }
            )

        async def wishlist_item_delete(
            self, _token: str, _item_id: int, session_token: UUID | None = None
        ):
            return {"message": "Item removed from wishlist"}

    original = app.dependency_overrides.get(get_shopping_service)
    app.dependency_overrides[get_shopping_service] = lambda: RouterService()
    try:
        no_auth = await client.get("/api/v1/cart")
        assert no_auth.status_code == 401

        headers = {"Authorization": f"Bearer {TOKEN}"}
        cart = await client.get("/api/v1/cart", headers=headers)
        assert cart.status_code == 200
        assert cart.json() == {
            "cart_id": 8,
            "items": [],
            "summary": {"subtotal": 0.0, "variant_discount": 0.0, "items_total": 0.0},
        }
        added = await client.post(
            "/api/v1/cart/items",
            headers=headers,
            json={"variant_id": 21, "quantity": 2},
        )
        assert added.status_code == 201
        assert added.json()["cart_item"]["quantity"] == 2
        invalid = await client.post(
            "/api/v1/cart/items",
            headers=headers,
            json={"variant_id": 21, "quantity": 0},
        )
        assert invalid.status_code == 422
        updated = await client.patch(
            "/api/v1/cart/items/13", headers=headers, json={"quantity": 3}
        )
        assert updated.status_code == 200
        removed = await client.delete("/api/v1/cart/items/13", headers=headers)
        assert removed.status_code == 200
        assert removed.json() == {"message": "Item removed from cart"}
        wishlist = await client.get("/api/v1/wishlist", headers=headers)
        assert wishlist.status_code == 200
        assert wishlist.json() == {"wishlist_id": 9, "items": []}
        added_wishlist = await client.post(
            "/api/v1/wishlist/items",
            headers={**headers, "X-Session-Token": str(SESSION_TOKEN)},
            json={"variant_id": 21},
        )
        assert added_wishlist.status_code == 201
        assert added_wishlist.json()["wishlist_item"]["variant_id"] == 21
        removed_wishlist = await client.delete(
            "/api/v1/wishlist/items/15", headers=headers
        )
        assert removed_wishlist.status_code == 200
    finally:
        if original is None:
            app.dependency_overrides.pop(get_shopping_service, None)
        else:
            app.dependency_overrides[get_shopping_service] = original


@pytest.mark.asyncio
async def test_router_maps_service_errors_to_status_codes(client) -> None:
    class FailingService:
        async def cart_get(self, _token: str) -> CartResponse:
            raise NotFoundException("Cart not found")

        async def cart_item_post(
            self,
            _token: str,
            _payload: AddCartItemRequest,
            _session_token: UUID | None = None,
        ) -> CartItemEnvelope:
            raise ConflictException("Insufficient stock")

        async def wishlist_get(self, _token: str) -> WishlistResponse:
            raise UnauthorizedException("Invalid token")

    previous = app.dependency_overrides.get(get_shopping_service)
    app.dependency_overrides[get_shopping_service] = lambda: FailingService()
    try:
        headers = {"Authorization": f"Bearer {TOKEN}"}
        cart = await client.get("/api/v1/cart", headers=headers)
        conflict = await client.post(
            "/api/v1/cart/items",
            headers=headers,
            json={"variant_id": 21, "quantity": 100},
        )
        wishlist = await client.get("/api/v1/wishlist", headers=headers)
        assert cart.status_code == 404
        assert cart.json() == {"detail": "Cart not found"}
        assert conflict.status_code == 409
        assert conflict.json() == {"detail": "Insufficient stock"}
        assert wishlist.status_code == 401
    finally:
        if previous is None:
            app.dependency_overrides.pop(get_shopping_service, None)
        else:
            app.dependency_overrides[get_shopping_service] = previous


@pytest.mark.asyncio
async def test_sqlite_repositories_persist_concurrent_cart_and_wishlist_operations(
    sqlite_engine,
    sqlite_session_factory,
) -> None:
    """Exercise repository persistence; SQLite is not a SQL Server lock test."""
    ddl = [
        "CREATE TABLE Product (product_id INTEGER PRIMARY KEY, category_id INTEGER NOT NULL, name TEXT NOT NULL, slug TEXT NOT NULL, description TEXT, is_active BOOLEAN NOT NULL DEFAULT 1, created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at DATETIME)",
        "CREATE TABLE ProductVariant (variant_id INTEGER PRIMARY KEY, product_id INTEGER NOT NULL, color TEXT, size TEXT, base_price NUMERIC NOT NULL, discount_price NUMERIC, kdv_rate NUMERIC NOT NULL, sku TEXT NOT NULL, stock INTEGER NOT NULL DEFAULT 0, is_active BOOLEAN NOT NULL DEFAULT 1, created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at DATETIME)",
        "CREATE TABLE Cart (cart_id INTEGER PRIMARY KEY, person_id INTEGER NOT NULL UNIQUE, created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at DATETIME)",
        "CREATE TABLE CartItem (cart_item_id INTEGER PRIMARY KEY, cart_id INTEGER NOT NULL, variant_id INTEGER NOT NULL, quantity INTEGER NOT NULL, added_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at DATETIME, UNIQUE(cart_id, variant_id))",
        "CREATE TABLE Wishlist (wishlist_id INTEGER PRIMARY KEY, person_id INTEGER NOT NULL UNIQUE, created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at DATETIME)",
        "CREATE TABLE WishlistItem (wishlist_item_id INTEGER PRIMARY KEY, wishlist_id INTEGER NOT NULL, variant_id INTEGER NOT NULL, added_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, UNIQUE(wishlist_id, variant_id))",
        "CREATE TABLE ProductImage (image_id INTEGER PRIMARY KEY, product_id INTEGER NOT NULL, variant_id INTEGER, image_url TEXT NOT NULL, alt_text TEXT, display_order INTEGER NOT NULL DEFAULT 0, is_primary BOOLEAN NOT NULL DEFAULT 0, created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP)",
    ]
    async with sqlite_engine.begin() as connection:
        for statement in ddl:
            await connection.execute(text(statement))

    async with sqlite_session_factory() as session:
        session.add_all(
            [
                Product(
                    product_id=31,
                    category_id=1,
                    name="Product",
                    slug="product",
                    is_active=True,
                ),
                ProductVariant(
                    variant_id=21,
                    product_id=31,
                    base_price=Decimal(10),
                    discount_price=None,
                    kdv_rate=Decimal(0),
                    sku="SKU-21",
                    stock=20,
                    is_active=True,
                ),
                ProductVariant(
                    variant_id=22,
                    product_id=31,
                    base_price=Decimal(11),
                    discount_price=None,
                    kdv_rate=Decimal(0),
                    sku="SKU-22",
                    stock=20,
                    is_active=True,
                ),
                Cart(cart_id=8, person_id=71),
                Wishlist(wishlist_id=9, person_id=71),
            ]
        )
        await session.commit()

    async def add_cart(variant_id: int) -> None:
        async with sqlite_session_factory() as session:
            row = await cart_repository.add_cart_item(session, 71, variant_id, 1)
            assert row is not None
            await session.commit()

    async def add_wishlist(variant_id: int) -> None:
        async with sqlite_session_factory() as session:
            row = await wishlist_repository.add_wishlist_item(session, 71, variant_id)
            assert row is not None
            await session.commit()

    async def read_cart() -> None:
        async with sqlite_session_factory() as session:
            assert await cart_repository.get_cart_details(session, 71) is not None

    async def read_wishlist() -> None:
        async with sqlite_session_factory() as session:
            assert (
                await wishlist_repository.get_wishlist_details(session, 71) is not None
            )

    await asyncio.gather(add_cart(21), add_cart(22), add_wishlist(21), add_wishlist(22))
    async with sqlite_session_factory() as session:
        cart_item_id = await session.scalar(
            text("SELECT cart_item_id FROM CartItem WHERE variant_id = 21")
        )
    assert cart_item_id is not None

    async def update_cart(quantity: int) -> None:
        async with sqlite_session_factory() as session:
            updated = await cart_repository.update_cart_item_quantity(
                session, 71, cart_item_id, quantity
            )
            assert updated is not None
            await session.commit()

    await asyncio.gather(update_cart(3), update_cart(4))
    await asyncio.gather(
        *(read_cart() for _ in range(4)), *(read_wishlist() for _ in range(4))
    )
    async with sqlite_session_factory() as session:
        cart_rows = (
            await session.execute(
                text("SELECT variant_id, quantity FROM CartItem ORDER BY variant_id")
            )
        ).all()
        wishlist_rows = (
            await session.execute(
                text("SELECT variant_id FROM WishlistItem ORDER BY variant_id")
            )
        ).all()
    assert cart_rows[0][0] == 21
    assert cart_rows[0][1] in (3, 4)
    assert cart_rows[1] == (22, 1)
    assert wishlist_rows == [(21,), (22,)]


def _async_return(value: object):
    async def result(*_args: object, **_kwargs: object) -> object:
        return value

    return result


def _async_raise(error: Exception):
    async def raise_error(*_args: object, **_kwargs: object) -> object:
        raise error

    return raise_error


def _execute_one(value: object):
    async def execute(*_args: object, **_kwargs: object) -> SimpleNamespace:
        return SimpleNamespace(one_or_none=lambda: value)

    return execute
