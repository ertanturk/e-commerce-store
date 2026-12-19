"""Catalog service and category/product router tests.

SQLite is used only for portable persistence smoke coverage; it does not model
SQL Server locking or constraint behavior. Router tests replace the catalog
service, and service tests isolate repository operations explicitly.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
import pytest_asyncio
from sqlalchemy.exc import IntegrityError

from src.api.dependencies import get_catalog_service
from src.api.services import catalog as catalog_module
from src.api.services.catalog import CatalogService
from src.database.models.main.main_model import (
    Category,
    Comment,
    Product,
    ProductImage,
    ProductVariant,
)
from src.database.repositories.main import category_repository, product_repository
from src.main import app
from src.schemas.catalog import (
    CategoryListQuery,
    CreateCategoryRequest,
    CreateImageRequest,
    CreateProductRequest,
    CreateVariantRequest,
    ProductListQuery,
    UpdateCategoryRequest,
    UpdateProductRequest,
    UpdateVariantRequest,
)
from src.utils.exceptions.exceptions import (
    ConflictException,
    ForbiddenException,
    InternalServerException,
    NotFoundException,
    UnauthorizedException,
)

NOW = datetime(2025, 1, 2, 3, 4, 5, tzinfo=UTC)
SESSION_TOKEN = UUID("a9249d06-4049-45a6-8476-cf953117bd75")


def ns(**kwargs: object) -> SimpleNamespace:
    return SimpleNamespace(**kwargs)


def category_record(
    category_id: int, name: str, *, parent_id: int | None = None, active: bool = True
) -> Category:
    return Category(
        category_id=category_id,
        parent_id=parent_id,
        name=name,
        slug=f"category-{category_id}",
        description=None,
        is_active=active,
        created_at=NOW,
        updated_at=None,
    )


def product_record(product_id: int = 7) -> Product:
    return Product(
        product_id=product_id,
        category_id=2,
        name="Wool coat",
        slug=f"wool-coat-{product_id}",
        description="Warm coat",
        is_active=True,
        created_at=NOW,
        updated_at=None,
    )


@pytest.fixture
def service() -> CatalogService:
    main_database = ns(commit=AsyncMock(), rollback=AsyncMock(), refresh=AsyncMock())
    telemetry_database = ns(commit=AsyncMock(), rollback=AsyncMock())
    return CatalogService(
        main_database, telemetry_database, ns(hash_token=lambda token: token)
    )  # type: ignore[arg-type]


@pytest.fixture
def admin_auth(monkeypatch: pytest.MonkeyPatch) -> None:
    async def is_admin(self: CatalogService, _: str) -> SimpleNamespace:
        return ns(person_id=41, role="Admin")

    monkeypatch.setattr(CatalogService, "_get_admin_person", is_admin)


@pytest_asyncio.fixture
async def catalog_client(client):
    """Override only the service dependency, restoring any prior override."""
    missing = object()
    previous = app.dependency_overrides.get(get_catalog_service, missing)
    stub = ns()
    for method in (
        "categories_get",
        "categories_post",
        "categories_patch",
        "categories_delete",
        "products_get",
        "products_detail_get",
        "products_post",
        "products_patch",
        "products_delete",
        "variants_post",
        "variants_patch",
        "variants_delete",
        "images_post",
        "images_delete",
    ):
        setattr(stub, method, AsyncMock())

    app.dependency_overrides[get_catalog_service] = lambda: stub
    try:
        yield client, stub
    finally:
        if previous is missing:
            app.dependency_overrides.pop(get_catalog_service, None)
        else:
            app.dependency_overrides[get_catalog_service] = previous


# The response data is intentionally supplied by a service stub so these tests
# assert the routers' HTTP contracts and argument forwarding, not service logic.
CATEGORY_JSON = {
    "category_id": 3,
    "parent_id": None,
    "name": "Outerwear",
    "slug": "outerwear",
    "description": None,
    "is_active": True,
    "created_at": "2025-01-02T03:04:05Z",
    "updated_at": None,
}
PRODUCT_JSON = {
    "product_id": 7,
    "category_id": 3,
    "name": "Wool coat",
    "slug": "wool-coat",
    "description": None,
    "is_active": True,
    "created_at": "2025-01-02T03:04:05Z",
    "updated_at": None,
}
VARIANT_SUMMARY_JSON = {
    "variant_id": 9,
    "product_id": 7,
    "color": "navy",
    "size": "M",
    "base_price": 120.0,
    "discount_price": 100.0,
    "kdv_rate": 20.0,
    "sku": "COAT-NAVY-M",
    "stock": 4,
    "is_active": True,
}
VARIANT_JSON = {
    **VARIANT_SUMMARY_JSON,
    "created_at": "2025-01-02T03:04:05Z",
    "updated_at": None,
}
IMAGE_JSON = {
    "image_id": 11,
    "product_id": 7,
    "variant_id": None,
    "image_url": "https://images.test/coat.jpg",
    "alt_text": "Coat",
    "display_order": 0,
    "is_primary": True,
    "created_at": "2025-01-02T03:04:05Z",
}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "path", "params", "headers", "result", "status"),
    [
        ("get", "/api/v1/categories", {}, {}, {"categories": []}, 200),
        (
            "get",
            "/api/v1/products",
            {},
            {},
            {
                "items": [],
                "pagination": {
                    "page": 1,
                    "limit": 20,
                    "total_items": 0,
                    "total_pages": 0,
                },
            },
            200,
        ),
        (
            "get",
            "/api/v1/products/7",
            {},
            {},
            {
                "product": {**PRODUCT_JSON, "average_rating": None, "review_count": 0},
                "variants": [],
                "images": [],
            },
            200,
        ),
        (
            "post",
            "/api/v1/categories",
            {"name": "Outerwear", "slug": "outerwear"},
            {"category": CATEGORY_JSON},
            {"category": CATEGORY_JSON},
            201,
        ),
        (
            "patch",
            "/api/v1/categories/3",
            {"name": "Coats"},
            {"category": CATEGORY_JSON},
            {"category": CATEGORY_JSON},
            200,
        ),
        (
            "delete",
            "/api/v1/categories/3",
            None,
            {"message": "Category deleted"},
            {"message": "Category deleted"},
            200,
        ),
        (
            "post",
            "/api/v1/products",
            {
                "category_id": 3,
                "name": "Wool coat",
                "slug": "wool-coat",
                "variants": [
                    {
                        "base_price": "120",
                        "kdv_rate": "20",
                        "sku": "COAT-NAVY-M",
                        "stock": 4,
                    }
                ],
            },
            {"product": PRODUCT_JSON, "variants": [VARIANT_SUMMARY_JSON]},
            {"product": PRODUCT_JSON, "variants": [VARIANT_SUMMARY_JSON]},
            201,
        ),
        (
            "patch",
            "/api/v1/products/7",
            {"name": "Updated coat"},
            {"product": PRODUCT_JSON},
            {"product": PRODUCT_JSON},
            200,
        ),
        (
            "delete",
            "/api/v1/products/7",
            None,
            {"message": "Product deleted"},
            {"message": "Product deleted"},
            200,
        ),
        (
            "post",
            "/api/v1/products/7/variants",
            {"base_price": "120", "kdv_rate": "20", "sku": "COAT-NAVY-M", "stock": 4},
            {"variant": VARIANT_JSON},
            {"variant": VARIANT_JSON},
            201,
        ),
        (
            "patch",
            "/api/v1/products/7/variants/9",
            {"stock": 2},
            {"variant": VARIANT_JSON},
            {"variant": VARIANT_JSON},
            200,
        ),
        (
            "delete",
            "/api/v1/products/7/variants/9",
            None,
            {"message": "Variant deleted"},
            {"message": "Variant deleted"},
            200,
        ),
        (
            "post",
            "/api/v1/products/7/images",
            {"image_url": "https://images.test/coat.jpg", "is_primary": True},
            {"image": IMAGE_JSON},
            {"image": IMAGE_JSON},
            201,
        ),
        (
            "delete",
            "/api/v1/products/7/images/11",
            None,
            {"message": "Image deleted"},
            {"message": "Image deleted"},
            200,
        ),
    ],
)
async def test_router_success_contracts(
    catalog_client, method, path, params, headers, result, status
):
    http, stub = catalog_client
    target = path.split("/")[-1]
    if path == "/api/v1/categories":
        function = "categories_get" if method == "get" else "categories_post"
    elif path == "/api/v1/categories/3":
        function = "categories_patch" if method == "patch" else "categories_delete"
    elif path == "/api/v1/products":
        function = "products_get" if method == "get" else "products_post"
    elif path == "/api/v1/products/7":
        function = (
            "products_detail_get"
            if method == "get"
            else "products_patch"
            if method == "patch"
            else "products_delete"
        )
    elif "/variants/" in path:
        function = "variants_patch" if method == "patch" else "variants_delete"
    elif path.endswith("/variants"):
        function = "variants_post"
    elif path.endswith("/images"):
        function = "images_post"
    else:
        function = "images_delete"
    del target
    getattr(stub, function).return_value = result
    request_headers = (
        {"Authorization": "Bearer test-admin"} if method not in ("get",) else {}
    )
    response = await http.request(
        method.upper(), path, json=params, headers=request_headers
    )
    assert response.status_code == status
    assert response.json() == result
    getattr(stub, function).assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "path", "payload"),
    [
        ("post", "/api/v1/categories", {"name": "Outerwear", "slug": "outerwear"}),
        ("patch", "/api/v1/categories/3", {"name": "Outerwear"}),
        ("delete", "/api/v1/categories/3", None),
        (
            "post",
            "/api/v1/products",
            {
                "category_id": 3,
                "name": "Coat",
                "slug": "coat",
                "variants": [
                    {"base_price": 12, "kdv_rate": 20, "sku": "A", "stock": 1}
                ],
            },
        ),
        ("patch", "/api/v1/products/7", {"name": "Coat"}),
        ("delete", "/api/v1/products/7", None),
        (
            "post",
            "/api/v1/products/7/variants",
            {"base_price": 12, "kdv_rate": 20, "sku": "A", "stock": 1},
        ),
        ("patch", "/api/v1/products/7/variants/9", {"stock": 2}),
        ("delete", "/api/v1/products/7/variants/9", None),
        (
            "post",
            "/api/v1/products/7/images",
            {"image_url": "https://images.test/a.jpg"},
        ),
        ("delete", "/api/v1/products/7/images/11", None),
    ],
)
async def test_admin_routes_require_bearer_token(catalog_client, method, path, payload):
    http, stub = catalog_client
    response = await http.request(method.upper(), path, json=payload)
    assert response.status_code == 401
    assert not any(
        method.await_count
        for method in vars(stub).values()
        if isinstance(method, AsyncMock)
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path", "params"),
    [
        ("/api/v1/products?page=0", None),
        ("/api/v1/products?limit=101", None),
        ("/api/v1/products?min_price=-1", None),
        ("/api/v1/products?sort=cheapest", None),
        ("/api/v1/categories?include_inactive=perhaps", None),
        ("/api/v1/categories", {"name": "", "slug": "x"}),
        (
            "/api/v1/products",
            {"category_id": 1, "name": "X", "slug": "x", "variants": []},
        ),
        (
            "/api/v1/products/1/variants",
            {
                "base_price": 5,
                "discount_price": 5,
                "kdv_rate": 20,
                "sku": "x",
                "stock": 0,
            },
        ),
        ("/api/v1/products/1/images", {"image_url": "", "display_order": -1}),
    ],
)
async def test_router_request_validation_returns_422(catalog_client, path, params):
    http, stub = catalog_client
    response = (
        await http.post(path, json=params)
        if params is not None
        else await http.get(path)
    )
    assert response.status_code == 422
    assert not any(
        method.await_count
        for method in vars(stub).values()
        if isinstance(method, AsyncMock)
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path", ["/api/v1/categories", "/api/v1/products", "/api/v1/products/7"]
)
async def test_optional_auth_rejects_invalid_bearer_token(catalog_client, path):
    http, stub = catalog_client
    function = (
        "categories_get"
        if path.endswith("categories")
        else "products_get"
        if path.endswith("products")
        else "products_detail_get"
    )
    getattr(stub, function).side_effect = UnauthorizedException("Invalid token")
    response = await http.get(path, headers={"Authorization": "Bearer invalid"})
    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid token"


@pytest.mark.asyncio
async def test_public_read_routes_forward_optional_auth_and_session(catalog_client):
    http, stub = catalog_client
    stub.categories_get.return_value = {"categories": []}
    response = await http.get(
        "/api/v1/categories?parent_id=4",
        headers={
            "Authorization": "Bearer optional",
            "X-Session-Token": str(SESSION_TOKEN),
        },
    )
    assert response.status_code == 200
    query, token, session_token = stub.categories_get.await_args.args
    assert query.parent_id == 4
    assert token == "optional"
    assert session_token == SESSION_TOKEN


@pytest.mark.asyncio
async def test_product_router_forwards_filter_sort_pagination(catalog_client):
    http, stub = catalog_client
    stub.products_get.return_value = {
        "items": [],
        "pagination": {"page": 2, "limit": 5, "total_items": 0, "total_pages": 0},
    }
    response = await http.get(
        "/api/v1/products?category_id=8&search=coat&min_price=10&max_price=50&in_stock=true&sort=price_asc&page=2&limit=5"
    )
    assert response.status_code == 200
    query, session_token, raw_token = stub.products_get.await_args.args
    assert query.model_dump() == {
        "category_id": 8,
        "search": "coat",
        "min_price": Decimal(10),
        "max_price": Decimal(50),
        "in_stock": True,
        "include_inactive": False,
        "sort": "price_asc",
        "page": 2,
        "limit": 5,
    }
    assert session_token is None and raw_token is None


@pytest.mark.asyncio
async def test_category_tree_is_sorted_and_nests_children(service, monkeypatch):
    async def list_categories(_session, *, include_inactive=False):
        return [
            category_record(2, "zeta"),
            category_record(3, "coat", parent_id=2),
            category_record(1, "Alpha"),
        ]

    monkeypatch.setattr(catalog_module, "list_all_categories", list_categories)
    monkeypatch.setattr(service, "_record_event", AsyncMock())
    result = await service.categories_get(CategoryListQuery())
    assert [item.name for item in result.categories] == ["Alpha", "zeta"]
    assert [item.name for item in result.categories[1].children] == ["coat"]


@pytest.mark.asyncio
async def test_category_parent_filter_and_inactive_authorization(service, monkeypatch):
    categories = [category_record(2, "child", parent_id=1)]
    repository = AsyncMock(return_value=categories)
    monkeypatch.setattr(catalog_module, "list_all_categories", repository)
    monkeypatch.setattr(service, "_record_event", AsyncMock())
    response = await service.categories_get(CategoryListQuery(parent_id=1))
    assert [item.category_id for item in response.categories] == [2]
    repository.assert_awaited_once_with(service.main_database, include_inactive=False)
    with pytest.raises(UnauthorizedException):
        await service.categories_get(CategoryListQuery(include_inactive=True))
    monkeypatch.setattr(
        service, "_get_person", AsyncMock(return_value=ns(role="Customer"))
    )
    with pytest.raises(ForbiddenException):
        await service.categories_get(
            CategoryListQuery(include_inactive=True), "customer-token"
        )


@pytest.mark.asyncio
async def test_category_repository_failure_is_internal_error(service, monkeypatch):
    monkeypatch.setattr(
        catalog_module, "list_all_categories", AsyncMock(side_effect=RuntimeError("db"))
    )
    with pytest.raises(InternalServerException, match="Failed to retrieve categories"):
        await service.categories_get(CategoryListQuery())


@pytest.mark.asyncio
async def test_include_inactive_products_requires_admin(service, monkeypatch):
    with pytest.raises(UnauthorizedException):
        await service.products_get(ProductListQuery(include_inactive=True))

    monkeypatch.setattr(
        service, "_get_person", AsyncMock(return_value=ns(role="Customer"))
    )
    with pytest.raises(ForbiddenException):
        await service.products_get(
            ProductListQuery(include_inactive=True), raw_token="customer"
        )

    monkeypatch.setattr(
        service, "_get_person", AsyncMock(return_value=ns(role="Admin", person_id=1))
    )
    monkeypatch.setattr(
        catalog_module, "list_products", AsyncMock(return_value=([], 0))
    )
    monkeypatch.setattr(service, "_record_event", AsyncMock())
    await service.products_get(
        ProductListQuery(include_inactive=True), raw_token="admin"
    )
    assert catalog_module.list_products.await_args.kwargs["include_inactive"] is True


@pytest.mark.asyncio
async def test_products_get_forwards_filters_and_creates_search_telemetry(
    service, monkeypatch
):
    row = (
        product_record(),
        Decimal("99.00"),
        Decimal("120.00"),
        "https://img.test/p.jpg",
        4.5,
        3,
    )
    listing = AsyncMock(return_value=([row], 21))
    telemetry = AsyncMock()
    monkeypatch.setattr(catalog_module, "list_products", listing)
    monkeypatch.setattr(service, "_record_event", telemetry)
    query = ProductListQuery(
        category_id=2,
        search="coat",
        min_price=Decimal(50),
        max_price=Decimal(150),
        in_stock=True,
        sort="price_desc",
        page=2,
        limit=10,
    )
    response = await service.products_get(query, SESSION_TOKEN)
    kwargs = listing.await_args.kwargs
    assert kwargs == {
        "category_id": 2,
        "search": "coat",
        "min_price": Decimal(50),
        "max_price": Decimal(150),
        "in_stock": True,
        "include_inactive": False,
        "sort": "price_desc",
        "page": 2,
        "limit": 10,
    }
    assert response.items[0].starting_price == Decimal("99.00")
    assert response.items[0].primary_image_url == "https://img.test/p.jpg"
    assert response.items[0].average_rating == 4.5
    assert response.items[0].review_count == 3
    assert response.pagination.total_pages == 3
    assert telemetry.await_args.args[:3] == (SESSION_TOKEN, "search", "/products")
    assert telemetry.await_args.kwargs["search_query"] == "coat"


@pytest.mark.asyncio
async def test_products_price_range_and_invalid_range(service, monkeypatch):
    listing = AsyncMock(return_value=([], 0))
    telemetry = AsyncMock()
    monkeypatch.setattr(catalog_module, "list_products", listing)
    monkeypatch.setattr(service, "_record_event", telemetry)
    with pytest.raises(ConflictException, match="min_price"):
        await service.products_get(ProductListQuery(min_price=20, max_price=10))
    listing.assert_not_awaited()
    await service.products_get(
        ProductListQuery(min_price=10, max_price=20, in_stock=False)
    )
    assert telemetry.await_args.args[1] == "filter_apply"


@pytest.mark.asyncio
async def test_product_detail_success_not_found_and_repository_error(
    service, monkeypatch
):
    product = product_record()
    monkeypatch.setattr(
        catalog_module,
        "get_product_details",
        AsyncMock(return_value=(product, [], [], 4.5, 3)),
    )
    telemetry = AsyncMock()
    monkeypatch.setattr(service, "_record_event", telemetry)
    detail = await service.products_detail_get(7)
    assert detail.product.average_rating == 4.5
    assert detail.product.review_count == 3
    assert telemetry.await_args.kwargs["product_id"] == 7
    monkeypatch.setattr(
        service,
        "_get_person",
        AsyncMock(return_value=ns(role="Admin", person_id=4)),
    )
    await service.products_detail_get(7, raw_token="admin-token")
    assert (
        catalog_module.get_product_details.await_args.kwargs["include_inactive"] is True
    )
    monkeypatch.setattr(
        catalog_module, "get_product_details", AsyncMock(return_value=None)
    )
    with pytest.raises(NotFoundException):
        await service.products_detail_get(99)
    monkeypatch.setattr(
        catalog_module, "get_product_details", AsyncMock(side_effect=RuntimeError("db"))
    )
    with pytest.raises(InternalServerException):
        await service.products_detail_get(7)


@pytest.mark.asyncio
async def test_admin_create_category_success_conflict_not_found_and_db_error(
    service, admin_auth, monkeypatch
):
    monkeypatch.setattr(
        catalog_module,
        "get_category_by_id",
        AsyncMock(return_value=category_record(1, "parent")),
    )
    monkeypatch.setattr(
        catalog_module, "get_category_by_slug", AsyncMock(return_value=None)
    )

    async def persist(_session, category):
        category.category_id = 5
        category.created_at = NOW
        category.updated_at = None
        return category

    monkeypatch.setattr(catalog_module, "create_category", persist)
    result = await service.categories_post(
        "admin", CreateCategoryRequest(parent_id=1, name="Hats", slug="hats")
    )
    assert result.category.category_id == 5
    assert service.main_database.commit.await_count == 1

    monkeypatch.setattr(
        catalog_module,
        "get_category_by_slug",
        AsyncMock(return_value=category_record(9, "existing")),
    )
    with pytest.raises(ConflictException):
        await service.categories_post(
            "admin", CreateCategoryRequest(name="Existing", slug="exists")
        )
    assert service.main_database.rollback.await_count == 1
    monkeypatch.setattr(
        catalog_module, "get_category_by_id", AsyncMock(return_value=None)
    )
    with pytest.raises(NotFoundException):
        await service.categories_post(
            "admin", CreateCategoryRequest(parent_id=77, name="Child", slug="child")
        )
    monkeypatch.setattr(
        catalog_module, "get_category_by_id", AsyncMock(side_effect=RuntimeError("db"))
    )
    with pytest.raises(InternalServerException):
        await service.categories_post(
            "admin", CreateCategoryRequest(parent_id=1, name="Bad", slug="bad")
        )


@pytest.mark.asyncio
async def test_admin_category_patch_delete(service, admin_auth, monkeypatch):
    category = category_record(2, "old")
    monkeypatch.setattr(
        catalog_module, "get_category_by_id", AsyncMock(return_value=category)
    )
    update = AsyncMock(return_value=category)
    monkeypatch.setattr(catalog_module, "update_category", update)
    monkeypatch.setattr(service.main_database, "refresh", AsyncMock())
    result = await service.categories_patch(
        "admin", 2, UpdateCategoryRequest(name="new")
    )
    assert result.category.name == "old"
    assert update.await_args.args[2] == {"name": "new"}
    monkeypatch.setattr(
        catalog_module, "delete_category", AsyncMock(return_value=False)
    )
    with pytest.raises(ConflictException):
        await service.categories_delete("admin", 2)
    monkeypatch.setattr(catalog_module, "delete_category", AsyncMock(return_value=True))
    assert (await service.categories_delete("admin", 2)).message == "Category deleted"
    monkeypatch.setattr(
        catalog_module, "get_category_by_id", AsyncMock(return_value=None)
    )
    with pytest.raises(NotFoundException):
        await service.categories_patch("admin", 404, UpdateCategoryRequest(name="x"))


@pytest.mark.asyncio
async def test_admin_product_create_update_delete(service, admin_auth, monkeypatch):
    monkeypatch.setattr(
        catalog_module,
        "get_category_by_id",
        AsyncMock(return_value=category_record(2, "coats")),
    )
    monkeypatch.setattr(
        catalog_module, "get_product_by_slug", AsyncMock(return_value=None)
    )

    async def create_product(_session, product, variants):
        product.product_id = 12
        product.created_at = NOW
        product.updated_at = None
        for index, variant in enumerate(variants, start=20):
            variant.variant_id = index
            variant.product_id = 12
            variant.created_at = NOW
            variant.updated_at = None
        return product, variants

    monkeypatch.setattr(catalog_module, "create_product_with_variants", create_product)
    payload = CreateProductRequest(
        category_id=2,
        name="Coat",
        slug="coat",
        variants=[
            CreateVariantRequest(base_price=100, kdv_rate=20, sku="COAT-1", stock=2)
        ],
    )
    created = await service.products_post("admin", payload)
    assert created.product.product_id == 12
    assert created.variants[0].variant_id == 20

    product = product_record(12)
    monkeypatch.setattr(
        catalog_module, "get_product_by_id", AsyncMock(return_value=product)
    )
    update = AsyncMock(return_value=product)
    monkeypatch.setattr(catalog_module, "update_product", update)
    monkeypatch.setattr(service.main_database, "refresh", AsyncMock())
    await service.products_patch("admin", 12, UpdateProductRequest(name="Updated"))
    assert update.await_args.args[2] == {"name": "Updated"}
    monkeypatch.setattr(catalog_module, "delete_product", AsyncMock(return_value=False))
    with pytest.raises(ConflictException):
        await service.products_delete("admin", 12)
    monkeypatch.setattr(catalog_module, "delete_product", AsyncMock(return_value=True))
    assert (await service.products_delete("admin", 12)).message == "Product deleted"
    monkeypatch.setattr(
        catalog_module, "get_product_by_id", AsyncMock(return_value=None)
    )
    with pytest.raises(NotFoundException):
        await service.products_patch("admin", 99, UpdateProductRequest(name="missing"))


@pytest.mark.asyncio
async def test_product_integrity_error_maps_to_conflict(
    service, admin_auth, monkeypatch
):
    monkeypatch.setattr(
        catalog_module,
        "get_category_by_id",
        AsyncMock(return_value=category_record(2, "coats")),
    )
    monkeypatch.setattr(
        catalog_module, "get_product_by_slug", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(
        catalog_module,
        "create_product_with_variants",
        AsyncMock(side_effect=IntegrityError("insert", {}, RuntimeError("duplicate"))),
    )
    request = CreateProductRequest(
        category_id=2,
        name="Coat",
        slug="coat",
        variants=[
            CreateVariantRequest(base_price=100, kdv_rate=20, sku="DUP", stock=0)
        ],
    )
    with pytest.raises(ConflictException, match="SKU"):
        await service.products_post("admin", request)
    assert service.main_database.rollback.await_count == 1


@pytest.mark.asyncio
async def test_admin_variant_create_update_delete_and_conflicts(
    service, admin_auth, monkeypatch
):
    monkeypatch.setattr(
        catalog_module, "get_product_by_id", AsyncMock(return_value=product_record())
    )

    async def create_variant(_session, variant):
        variant.variant_id = 8
        variant.created_at = NOW
        variant.updated_at = None

    monkeypatch.setattr(catalog_module, "create_product_variant", create_variant)
    created = await service.variants_post(
        "admin",
        7,
        CreateVariantRequest(base_price=100, kdv_rate=20, sku="SKU-8", stock=1),
    )
    assert created.variant.variant_id == 8
    variant = ns(base_price=Decimal(100), discount_price=Decimal(80))
    monkeypatch.setattr(
        catalog_module, "get_variant_for_product", AsyncMock(return_value=variant)
    )
    monkeypatch.setattr(
        catalog_module,
        "update_product_variant",
        AsyncMock(
            return_value=ns(
                variant_id=8,
                product_id=7,
                color=None,
                size=None,
                base_price=Decimal(100),
                discount_price=Decimal(80),
                kdv_rate=Decimal(20),
                sku="SKU-8",
                stock=1,
                is_active=True,
                created_at=NOW,
                updated_at=None,
            )
        ),
    )
    monkeypatch.setattr(service.main_database, "refresh", AsyncMock())
    with pytest.raises(ConflictException, match="discount_price"):
        await service.variants_patch("admin", 7, 8, UpdateVariantRequest(base_price=70))
    with pytest.raises(ConflictException, match="cannot be null"):
        await service.variants_patch("admin", 7, 8, UpdateVariantRequest(stock=None))
    updated = await service.variants_patch("admin", 7, 8, UpdateVariantRequest(stock=4))
    assert updated.variant.stock == 1
    monkeypatch.setattr(
        catalog_module, "delete_product_variant", AsyncMock(return_value=False)
    )
    with pytest.raises(ConflictException):
        await service.variants_delete("admin", 7, 8)
    monkeypatch.setattr(
        catalog_module, "delete_product_variant", AsyncMock(return_value=True)
    )
    assert (await service.variants_delete("admin", 7, 8)).message == "Variant deleted"
    monkeypatch.setattr(
        catalog_module, "get_variant_for_product", AsyncMock(return_value=None)
    )
    with pytest.raises(NotFoundException):
        await service.variants_patch("admin", 7, 404, UpdateVariantRequest(stock=1))


@pytest.mark.asyncio
async def test_admin_images_create_delete_and_ownership_conflict(
    service, admin_auth, monkeypatch
):
    monkeypatch.setattr(
        catalog_module, "get_product_by_id", AsyncMock(return_value=product_record())
    )
    monkeypatch.setattr(
        catalog_module, "get_variant_for_product", AsyncMock(return_value=None)
    )
    with pytest.raises(ConflictException, match="does not belong"):
        await service.images_post(
            "admin",
            7,
            CreateImageRequest(variant_id=99, image_url="https://images.test/x.jpg"),
        )

    async def create_image(_session, image):
        image.image_id = 4
        image.created_at = NOW

    monkeypatch.setattr(catalog_module, "create_product_image", create_image)
    created = await service.images_post(
        "admin", 7, CreateImageRequest(image_url="https://images.test/x.jpg")
    )
    assert created.image.image_id == 4
    monkeypatch.setattr(
        catalog_module, "delete_product_image", AsyncMock(return_value=False)
    )
    with pytest.raises(NotFoundException):
        await service.images_delete("admin", 7, 404)
    monkeypatch.setattr(
        catalog_module, "delete_product_image", AsyncMock(return_value=True)
    )
    assert (await service.images_delete("admin", 7, 4)).message == "Image deleted"


@pytest.mark.asyncio
async def test_admin_authorization_is_checked_before_repository_access(
    service, monkeypatch
):
    monkeypatch.setattr(
        service,
        "_get_admin_person",
        AsyncMock(side_effect=ForbiddenException("Admin role required")),
    )
    repository = AsyncMock()
    monkeypatch.setattr(catalog_module, "delete_product", repository)
    with pytest.raises(ForbiddenException):
        await service.products_delete("customer", 7)
    repository.assert_not_awaited()


@pytest.mark.asyncio
async def test_telemetry_records_owned_event_and_links_anonymous_session(
    service, monkeypatch
):
    session = ns(session_id=3, person_id=None)
    monkeypatch.setattr(
        catalog_module, "get_session_by_token", AsyncMock(return_value=session)
    )
    monkeypatch.setattr(
        catalog_module, "link_session_person", AsyncMock(return_value=session)
    )
    create = AsyncMock()
    last_seen = AsyncMock()
    monkeypatch.setattr(catalog_module, "create_events", create)
    monkeypatch.setattr(catalog_module, "update_session_last_seen", last_seen)
    await service._record_event(
        SESSION_TOKEN, "search", "/products", search_query="coat", person_id=41
    )
    assert create.await_args.args[1][0].person_id == 41
    assert create.await_args.args[1][0].search_query == "coat"
    assert service.telemetry_database.commit.await_count == 1
    assert last_seen.await_args.args[1] == 3


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("session", "person_id", "link_result"),
    [
        (None, None, None),
        (ns(session_id=1, person_id=7), None, None),
        (ns(session_id=1, person_id=None), 41, None),
    ],
)
async def test_telemetry_does_not_write_for_missing_mismatched_or_unlinkable_session(
    service, monkeypatch, session, person_id, link_result
):
    monkeypatch.setattr(
        catalog_module, "get_session_by_token", AsyncMock(return_value=session)
    )
    link = AsyncMock(return_value=link_result)
    monkeypatch.setattr(catalog_module, "link_session_person", link)
    create = AsyncMock()
    monkeypatch.setattr(catalog_module, "create_events", create)
    await service._record_event(
        SESSION_TOKEN, "page_view", "/products", person_id=person_id
    )
    create.assert_not_awaited()
    assert service.telemetry_database.rollback.await_count == 1


@pytest.mark.asyncio
async def test_telemetry_failure_is_best_effort(service, monkeypatch):
    monkeypatch.setattr(
        catalog_module,
        "get_session_by_token",
        AsyncMock(side_effect=RuntimeError("telemetry unavailable")),
    )
    await service._record_event(SESSION_TOKEN, "page_view", "/products")
    assert service.telemetry_database.rollback.await_count == 1
    service.telemetry_database.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_sqlite_category_persistence_with_concurrent_browse_and_write(
    sqlite_engine, sqlite_session_factory
):
    """Exercise portable persistence only; this is not a SQL Server lock test."""
    async with sqlite_engine.begin() as connection:
        await connection.run_sync(
            lambda sync_connection: Category.__table__.create(sync_connection)
        )

    async def browse():
        async with sqlite_session_factory() as session:
            rows = await category_repository.list_all_categories(session)
            return [row.name for row in rows]

    async def write():
        async with sqlite_session_factory() as session:
            row = category_record(1, "Persisted")
            await category_repository.create_category(session, row)
            await session.commit()
            return row.category_id

    initial, inserted_id = await asyncio.gather(browse(), write())
    assert initial in ([], ["Persisted"])
    assert inserted_id == 1
    assert await browse() == ["Persisted"]


@pytest.mark.asyncio
async def test_product_listing_includes_nested_category_products(
    sqlite_engine, sqlite_session_factory
):
    tables = (
        Category.__table__,
        Product.__table__,
        ProductVariant.__table__,
        ProductImage.__table__,
    )
    async with sqlite_engine.begin() as connection:
        for table in tables:
            await connection.run_sync(table.create)
        await connection.exec_driver_sql(
            "CREATE TABLE Comment (comment_id INTEGER PRIMARY KEY, "
            "person_id INTEGER NOT NULL, variant_id INTEGER NOT NULL, "
            "rating INTEGER NOT NULL, text TEXT, status VARCHAR(15) NOT NULL, "
            "created_at DATETIME NOT NULL, updated_at DATETIME)"
        )

    categories = [
        category_record(1, "Parent"),
        category_record(2, "Child", parent_id=1),
        category_record(3, "Grandchild", parent_id=2),
        category_record(4, "Separate"),
    ]
    products = [
        Product(
            product_id=product_id,
            category_id=category_id,
            name=f"Product {product_id}",
            slug=f"product-{product_id}",
            description=None,
            is_active=True,
            created_at=NOW,
            updated_at=None,
        )
        for product_id, category_id in ((1, 1), (2, 2), (3, 3), (4, 4))
    ]
    variants = [
        ProductVariant(
            variant_id=product.product_id,
            product_id=product.product_id,
            color=None,
            size=None,
            base_price=Decimal("10.00"),
            discount_price=None,
            kdv_rate=Decimal("20.00"),
            sku=f"SKU-{product.product_id}",
            stock=1,
            is_active=True,
            created_at=NOW,
            updated_at=None,
        )
        for product in products
    ]

    async with sqlite_session_factory() as session:
        session.add_all([*categories, *products, *variants])
        await session.flush()
        await session.execute(
            Comment.__table__.insert(),
            [
                {
                    "comment_id": comment_id,
                    "person_id": 1,
                    "variant_id": variant_id,
                    "rating": rating,
                    "text": "Review",
                    "status": status,
                    "created_at": NOW,
                    "updated_at": None,
                }
                for comment_id, variant_id, rating, status in (
                    (1, 1, 5, "Approved"),
                    (2, 1, 4, "Approved"),
                    (3, 1, 1, "Pending"),
                    (4, 2, 3, "Approved"),
                )
            ],
        )
        await session.commit()
        items, total = await product_repository.list_products(session, category_id=1)

    assert {item[0].product_id for item in items} == {1, 2, 3}
    ratings = {item[0].product_id: item[4:] for item in items}
    assert ratings == {1: (4.5, 2), 2: (3.0, 1), 3: (None, 0)}
    assert total == 3


@pytest.mark.asyncio
async def test_service_maps_category_integrity_and_unexpected_write_errors(
    service, admin_auth, monkeypatch
):
    monkeypatch.setattr(
        catalog_module, "get_category_by_id", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(
        catalog_module, "get_category_by_slug", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(
        catalog_module,
        "create_category",
        AsyncMock(side_effect=IntegrityError("insert", {}, RuntimeError("duplicate"))),
    )
    with pytest.raises(ConflictException):
        await service.categories_post(
            "admin", CreateCategoryRequest(name="A", slug="a")
        )
    monkeypatch.setattr(
        catalog_module, "create_category", AsyncMock(side_effect=RuntimeError("db"))
    )
    with pytest.raises(InternalServerException):
        await service.categories_post(
            "admin", CreateCategoryRequest(name="B", slug="b")
        )


@pytest.mark.asyncio
async def test_service_product_list_repository_failure_is_internal_error(
    service, monkeypatch
):
    monkeypatch.setattr(
        catalog_module, "list_products", AsyncMock(side_effect=RuntimeError("db"))
    )
    with pytest.raises(InternalServerException):
        await service.products_get(ProductListQuery())


@pytest.mark.asyncio
async def test_category_patch_rejects_cycles_duplicate_slugs_and_database_errors(
    service, admin_auth, monkeypatch
):
    current = category_record(2, "Coats")
    monkeypatch.setattr(
        catalog_module, "get_category_by_id", AsyncMock(return_value=current)
    )
    with pytest.raises(ConflictException, match="cycle"):
        await service.categories_patch("admin", 2, UpdateCategoryRequest(parent_id=2))

    monkeypatch.setattr(
        catalog_module,
        "get_category_by_slug",
        AsyncMock(return_value=category_record(3, "Other")),
    )
    with pytest.raises(ConflictException, match="slug"):
        await service.categories_patch("admin", 2, UpdateCategoryRequest(slug="other"))

    monkeypatch.setattr(
        catalog_module, "get_category_by_slug", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(
        catalog_module, "update_category", AsyncMock(side_effect=RuntimeError("db"))
    )
    with pytest.raises(InternalServerException):
        await service.categories_patch("admin", 2, UpdateCategoryRequest(name="New"))


@pytest.mark.asyncio
async def test_product_patch_rejects_duplicate_slug_and_missing_category(
    service, admin_auth, monkeypatch
):
    current = product_record(7)
    monkeypatch.setattr(
        catalog_module, "get_product_by_id", AsyncMock(return_value=current)
    )
    monkeypatch.setattr(
        catalog_module,
        "get_product_by_slug",
        AsyncMock(return_value=product_record(8)),
    )
    with pytest.raises(ConflictException, match="slug"):
        await service.products_patch("admin", 7, UpdateProductRequest(slug="taken"))

    monkeypatch.setattr(
        catalog_module, "get_category_by_id", AsyncMock(return_value=None)
    )
    with pytest.raises(NotFoundException, match="Category"):
        await service.products_patch("admin", 7, UpdateProductRequest(category_id=404))


@pytest.mark.asyncio
async def test_variant_and_image_integrity_errors_map_to_conflicts(
    service, admin_auth, monkeypatch
):
    integrity_error = IntegrityError("insert", {}, RuntimeError("duplicate"))
    monkeypatch.setattr(
        catalog_module, "get_product_by_id", AsyncMock(return_value=product_record())
    )
    monkeypatch.setattr(
        catalog_module,
        "create_product_variant",
        AsyncMock(side_effect=integrity_error),
    )
    with pytest.raises(ConflictException, match="SKU"):
        await service.variants_post(
            "admin",
            7,
            CreateVariantRequest(base_price=10, kdv_rate=20, sku="dup", stock=1),
        )

    monkeypatch.setattr(
        catalog_module, "get_variant_for_product", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(
        catalog_module,
        "create_product_image",
        AsyncMock(side_effect=integrity_error),
    )
    with pytest.raises(ConflictException, match="Image conflicts"):
        await service.images_post(
            "admin", 7, CreateImageRequest(image_url="https://images.test/x.jpg")
        )

    monkeypatch.setattr(
        catalog_module,
        "delete_product_image",
        AsyncMock(side_effect=RuntimeError("db")),
    )
    with pytest.raises(InternalServerException):
        await service.images_delete("admin", 7, 4)
