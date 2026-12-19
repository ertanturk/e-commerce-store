"""Business operations for public catalog browsing and catalog administration."""

import logging
from datetime import UTC, datetime
from math import ceil
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ...database.models.main.main_model import (
    Category,
    Person,
    Product,
    ProductImage,
    ProductVariant,
)
from ...database.models.telemetry.telemetry_model import Event
from ...database.repositories.main.category_repository import (
    create_category,
    delete_category,
    get_category_by_id,
    get_category_by_slug,
    list_all_categories,
    list_category_ancestors,
    update_category,
)
from ...database.repositories.main.person_repository import get_valid_token_by_hash
from ...database.repositories.main.product_repository import (
    create_product_image,
    create_product_variant,
    create_product_with_variants,
    delete_product,
    delete_product_image,
    delete_product_variant,
    get_product_by_id,
    get_product_by_slug,
    get_product_details,
    get_variant_for_product,
    list_products,
    update_product,
    update_product_variant,
)
from ...database.repositories.telemetry.session_repository import (
    create_events,
    get_session_by_token,
    link_session_person,
    update_session_last_seen,
)
from ...schemas.catalog import (
    CategoryDetailResponse,
    CategoryListQuery,
    CategoryListResponse,
    CategoryResponse,
    CategoryTreeResponse,
    CreateCategoryRequest,
    CreateImageRequest,
    CreateProductRequest,
    CreateProductResponse,
    CreateVariantRequest,
    ImageDetailResponse,
    ImageResponse,
    ImageSummaryResponse,
    ProductDetailResponse,
    ProductListItemResponse,
    ProductListQuery,
    ProductListResponse,
    ProductResponse,
    ProductWithRatingResponse,
    UpdateCategoryRequest,
    UpdateProductRequest,
    UpdateProductResponse,
    UpdateVariantRequest,
    VariantDetailResponse,
    VariantResponse,
    VariantSummaryResponse,
)
from ...schemas.common import MessageResponse
from ...utils.exceptions.exceptions import (
    ConflictException,
    ForbiddenException,
    InternalServerException,
    NotFoundException,
    UnauthorizedException,
)
from ...utils.security.jwt import JWTTokenProvider

logger = logging.getLogger(__name__)


class CatalogService:
    """Coordinate catalog reads, validation, authorization, and writes.

    Args:
        main_database: Request-scoped session for catalog data.
        jwt: Provider used to hash and validate admin bearer tokens.
    """

    def __init__(
        self,
        main_database: AsyncSession,
        telemetry_database: AsyncSession,
        jwt: JWTTokenProvider,
    ) -> None:
        self.main_database = main_database
        self.telemetry_database = telemetry_database
        self.jwt = jwt

    async def categories_get(
        self,
        query: CategoryListQuery,
        raw_token: str | None = None,
        session_token: UUID | None = None,
    ) -> CategoryListResponse:
        """Return a nested category tree, optionally including inactive entries.

        Supplying ``include_inactive`` is an administrative operation and requires
        an admin bearer token.
        """
        person = await self._get_person(raw_token) if raw_token else None
        if query.include_inactive:
            if person is None:
                raise UnauthorizedException("Bearer token is required")
            if person.role != "Admin":
                raise ForbiddenException("Admin role required")
        try:
            categories = await list_all_categories(
                self.main_database, include_inactive=query.include_inactive
            )
            nodes = {
                category.category_id: CategoryTreeResponse.model_validate(category)
                for category in categories
            }
            roots: list[CategoryTreeResponse] = []
            for category in categories:
                node = nodes[category.category_id]
                if category.parent_id in nodes:
                    nodes[category.parent_id].children.append(node)
                elif (
                    category.parent_id == query.parent_id
                    or query.parent_id is None
                    and category.parent_id is None
                ):
                    roots.append(node)

            if query.parent_id is not None:
                roots = [
                    nodes[category.category_id]
                    for category in categories
                    if category.parent_id == query.parent_id
                ]
            self._sort_category_tree(roots)
            response = CategoryListResponse(categories=roots)
            if not query.include_inactive:
                await self._record_event(
                    session_token,
                    "category_view",
                    f"/categories/{query.parent_id}"
                    if query.parent_id
                    else "/categories",
                    category_id=query.parent_id,
                    person_id=person.person_id if person is not None else None,
                )
            return response
        except Exception as exc:
            logger.exception("Failed to retrieve category tree")
            raise InternalServerException("Failed to retrieve categories") from exc

    async def categories_post(
        self, raw_token: str, payload: CreateCategoryRequest
    ) -> CategoryDetailResponse:
        """Create a category after checking admin access and slug/parent rules."""
        await self._get_admin_person(raw_token)
        try:
            if (
                payload.parent_id is not None
                and await get_category_by_id(self.main_database, payload.parent_id)
                is None
            ):
                raise NotFoundException("Parent category not found")
            if await get_category_by_slug(self.main_database, payload.slug) is not None:
                raise ConflictException("Category slug is already in use")
            category = Category(**payload.model_dump())
            await create_category(self.main_database, category)
            await self.main_database.commit()
        except ConflictException, NotFoundException:
            await self.main_database.rollback()
            raise
        except IntegrityError as exc:
            await self.main_database.rollback()
            logger.warning(
                "Category creation violated a uniqueness or hierarchy constraint"
            )
            raise ConflictException("Category slug is already in use") from exc
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to create category")
            raise InternalServerException("Failed to create category") from exc
        logger.info("Catalog category created")
        return CategoryDetailResponse(
            category=CategoryResponse.model_validate(category)
        )

    async def categories_patch(
        self,
        raw_token: str,
        category_id: int,
        payload: UpdateCategoryRequest,
    ) -> CategoryDetailResponse:
        """Update category attributes while preventing parent cycles."""
        await self._get_admin_person(raw_token)
        try:
            category = await get_category_by_id(self.main_database, category_id)
            if category is None:
                raise NotFoundException("Category not found")
            changes = payload.model_dump(exclude_unset=True)
            for field in ("name", "slug", "is_active"):
                if changes.get(field) is None:
                    changes.pop(field, None)

            if "parent_id" in changes and changes["parent_id"] is not None:
                parent_id = int(changes["parent_id"])
                if await get_category_by_id(self.main_database, parent_id) is None:
                    raise NotFoundException("Parent category not found")
                if parent_id == category_id or any(
                    ancestor.category_id == category_id
                    for ancestor in await list_category_ancestors(
                        self.main_database, parent_id
                    )
                ):
                    raise ConflictException("Category parent would create a cycle")
            new_slug = changes.get("slug")
            if isinstance(new_slug, str) and new_slug != category.slug:
                existing = await get_category_by_slug(self.main_database, new_slug)
                if existing is not None and existing.category_id != category_id:
                    raise ConflictException("Category slug is already in use")

            updated = await update_category(self.main_database, category_id, changes)
            if updated is None:
                raise NotFoundException("Category not found")
            await self.main_database.refresh(updated)
            await self.main_database.commit()
        except ConflictException, NotFoundException:
            await self.main_database.rollback()
            raise
        except IntegrityError as exc:
            await self.main_database.rollback()
            logger.warning("Category update violated a uniqueness constraint")
            raise ConflictException(
                "Category update conflicts with existing data"
            ) from exc
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to update category")
            raise InternalServerException("Failed to update category") from exc
        return CategoryDetailResponse(category=CategoryResponse.model_validate(updated))

    async def categories_delete(
        self, raw_token: str, category_id: int
    ) -> MessageResponse:
        """Delete a category only when no products or child categories depend on it."""
        await self._get_admin_person(raw_token)
        try:
            if await get_category_by_id(self.main_database, category_id) is None:
                raise NotFoundException("Category not found")
            deleted = await delete_category(self.main_database, category_id)
            if not deleted:
                raise ConflictException(
                    "Category has subcategories or products attached"
                )
            await self.main_database.commit()
        except ConflictException, NotFoundException:
            await self.main_database.rollback()
            raise
        except IntegrityError as exc:
            await self.main_database.rollback()
            raise ConflictException("Category has dependent catalog records") from exc
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to delete category")
            raise InternalServerException("Failed to delete category") from exc
        logger.info("Catalog category deleted")
        return MessageResponse(message="Category deleted")

    async def products_get(
        self,
        query: ProductListQuery,
        session_token: UUID | None = None,
        raw_token: str | None = None,
    ) -> ProductListResponse:
        """Return active products matching filters, price ranges, and pagination."""
        person = await self._get_person(raw_token) if raw_token else None
        if query.include_inactive:
            if person is None:
                raise UnauthorizedException("Bearer token is required")
            if person.role != "Admin":
                raise ForbiddenException("Admin role required")
        if (
            query.min_price is not None
            and query.max_price is not None
            and query.min_price > query.max_price
        ):
            raise ConflictException("min_price cannot exceed max_price")
        try:
            rows, total = await list_products(
                self.main_database,
                category_id=query.category_id,
                search=query.search,
                min_price=query.min_price,
                max_price=query.max_price,
                in_stock=query.in_stock,
                include_inactive=query.include_inactive,
                sort=query.sort,
                page=query.page,
                limit=query.limit,
            )
            items = [
                ProductListItemResponse.model_validate(
                    {
                        **ProductResponse.model_validate(product).model_dump(),
                        "starting_price": starting_price,
                        "base_price": base_price,
                        "primary_image_url": image_url,
                        "average_rating": average_rating,
                        "review_count": review_count,
                    }
                )
                for (
                    product,
                    starting_price,
                    base_price,
                    image_url,
                    average_rating,
                    review_count,
                ) in rows
            ]
            response = ProductListResponse(
                items=items,
                pagination=self._pagination(query.page, query.limit, total),
            )
            has_filters = any(
                value is not None
                for value in (
                    query.category_id,
                    query.min_price,
                    query.max_price,
                    query.in_stock,
                )
            )
            event_type = (
                "search"
                if query.search
                else "filter_apply"
                if has_filters
                else "page_view"
            )
            await self._record_event(
                session_token,
                event_type,
                "/products",
                category_id=query.category_id,
                search_query=query.search if event_type == "search" else None,
                person_id=person.person_id if person is not None else None,
            )
            return response
        except ConflictException:
            raise
        except Exception as exc:
            logger.exception("Failed to retrieve product list")
            raise InternalServerException("Failed to retrieve products") from exc

    async def products_detail_get(
        self,
        product_id: int,
        session_token: UUID | None = None,
        raw_token: str | None = None,
    ) -> ProductDetailResponse:
        """Return product details, active variants, ordered images, and ratings."""
        person = await self._get_person(raw_token) if raw_token else None
        try:
            details = await get_product_details(
                self.main_database,
                product_id,
                include_inactive=person is not None and person.role == "Admin",
            )
            if details is None:
                raise NotFoundException("Product not found")
            product, variants, images, average_rating, review_count = details
            product_data = ProductResponse.model_validate(product).model_dump()
            product_data.update(
                average_rating=average_rating,
                review_count=review_count,
            )
            response = ProductDetailResponse(
                product=ProductWithRatingResponse.model_validate(product_data),
                variants=[
                    VariantSummaryResponse.model_validate(item) for item in variants
                ],
                images=[ImageSummaryResponse.model_validate(item) for item in images],
            )
            await self._record_event(
                session_token,
                "product_view",
                f"/products/{product.slug}",
                category_id=product.category_id,
                product_id=product.product_id,
                person_id=person.person_id if person is not None else None,
            )
            logger.info(
                "Catalog product detail retrieved", extra={"product_id": product_id}
            )
            return response
        except NotFoundException:
            raise
        except Exception as exc:
            logger.exception("Failed to retrieve product detail")
            raise InternalServerException("Failed to retrieve product") from exc

    async def products_post(
        self, raw_token: str, payload: CreateProductRequest
    ) -> CreateProductResponse:
        """Atomically create a product and its initial variants."""
        await self._get_admin_person(raw_token)
        try:
            if (
                await get_category_by_id(self.main_database, payload.category_id)
                is None
            ):
                raise NotFoundException("Category not found")
            if await get_product_by_slug(self.main_database, payload.slug) is not None:
                raise ConflictException("Product slug is already in use")
            product = Product(
                category_id=payload.category_id,
                name=payload.name,
                slug=payload.slug,
                description=payload.description,
                is_active=payload.is_active,
            )
            variants = [
                ProductVariant(**variant.model_dump()) for variant in payload.variants
            ]
            product, variants = await create_product_with_variants(
                self.main_database, product, variants
            )
            await self.main_database.commit()
        except ConflictException, NotFoundException:
            await self.main_database.rollback()
            raise
        except IntegrityError as exc:
            await self.main_database.rollback()
            logger.warning("Product creation violated a uniqueness constraint")
            raise ConflictException(
                "Product slug, SKU, or variant already exists"
            ) from exc
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to create product")
            raise InternalServerException("Failed to create product") from exc
        return CreateProductResponse(
            product=ProductResponse.model_validate(product),
            variants=[VariantSummaryResponse.model_validate(item) for item in variants],
        )

    async def products_patch(
        self,
        raw_token: str,
        product_id: int,
        payload: UpdateProductRequest,
    ) -> UpdateProductResponse:
        """Update product metadata and validate the target category and slug."""
        await self._get_admin_person(raw_token)
        try:
            product = await get_product_by_id(self.main_database, product_id)
            if product is None:
                raise NotFoundException("Product not found")
            changes = payload.model_dump(exclude_unset=True)
            for field in ("category_id", "name", "slug", "is_active"):
                if changes.get(field) is None:
                    changes.pop(field, None)
            category_id = changes.get("category_id")
            if (
                isinstance(category_id, int)
                and await get_category_by_id(self.main_database, category_id) is None
            ):
                raise NotFoundException("Category not found")
            new_slug = changes.get("slug")
            if isinstance(new_slug, str) and new_slug != product.slug:
                existing = await get_product_by_slug(self.main_database, new_slug)
                if existing is not None and existing.product_id != product_id:
                    raise ConflictException("Product slug is already in use")
            updated = await update_product(self.main_database, product_id, changes)
            if updated is None:
                raise NotFoundException("Product not found")
            await self.main_database.refresh(updated)
            await self.main_database.commit()
        except ConflictException, NotFoundException:
            await self.main_database.rollback()
            raise
        except IntegrityError as exc:
            await self.main_database.rollback()
            logger.warning("Product update violated a uniqueness constraint")
            raise ConflictException("Product slug is already in use") from exc
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to update product")
            raise InternalServerException("Failed to update product") from exc
        return UpdateProductResponse(product=ProductResponse.model_validate(updated))

    async def products_delete(self, raw_token: str, product_id: int) -> MessageResponse:
        """Delete a product only if no historical order references its variants."""
        await self._get_admin_person(raw_token)
        try:
            if await get_product_by_id(self.main_database, product_id) is None:
                raise NotFoundException("Product not found")
            if not await delete_product(self.main_database, product_id):
                raise ConflictException(
                    "Product has historical orders and cannot be deleted"
                )
            await self.main_database.commit()
        except ConflictException, NotFoundException:
            await self.main_database.rollback()
            raise
        except IntegrityError as exc:
            await self.main_database.rollback()
            raise ConflictException(
                "Product has historical orders and cannot be deleted"
            ) from exc
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to delete product")
            raise InternalServerException("Failed to delete product") from exc
        return MessageResponse(message="Product deleted")

    async def variants_post(
        self,
        raw_token: str,
        product_id: int,
        payload: CreateVariantRequest,
    ) -> VariantDetailResponse:
        """Add a variant to an existing product."""
        await self._get_admin_person(raw_token)
        try:
            if await get_product_by_id(self.main_database, product_id) is None:
                raise NotFoundException("Product not found")
            variant = ProductVariant(product_id=product_id, **payload.model_dump())
            await create_product_variant(self.main_database, variant)
            await self.main_database.commit()
        except NotFoundException:
            await self.main_database.rollback()
            raise
        except IntegrityError as exc:
            await self.main_database.rollback()
            logger.warning("Variant creation violated a uniqueness constraint")
            raise ConflictException(
                "Variant SKU or product options already exist"
            ) from exc
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to create product variant")
            raise InternalServerException("Failed to create variant") from exc
        return VariantDetailResponse(variant=VariantResponse.model_validate(variant))

    async def variants_patch(
        self,
        raw_token: str,
        product_id: int,
        variant_id: int,
        payload: UpdateVariantRequest,
    ) -> VariantDetailResponse:
        """Update a variant while checking merged base/discount price rules."""
        await self._get_admin_person(raw_token)
        try:
            variant = await get_variant_for_product(
                self.main_database, product_id, variant_id
            )
            if variant is None:
                raise NotFoundException("Variant not found")
            changes = payload.model_dump(exclude_unset=True)
            non_nullable = {"base_price", "kdv_rate", "sku", "stock", "is_active"}
            for field in non_nullable:
                if field in changes and changes[field] is None:
                    raise ConflictException(f"{field} cannot be null")
            base_price = changes.get("base_price", variant.base_price)
            discount_price = changes.get("discount_price", variant.discount_price)
            if discount_price is not None and discount_price >= base_price:
                raise ConflictException("discount_price must be less than base_price")
            updated = await update_product_variant(
                self.main_database, product_id, variant_id, changes
            )
            if updated is None:
                raise NotFoundException("Variant not found")
            await self.main_database.refresh(updated)
            await self.main_database.commit()
        except ConflictException, NotFoundException:
            await self.main_database.rollback()
            raise
        except IntegrityError as exc:
            await self.main_database.rollback()
            logger.warning("Variant update violated a uniqueness constraint")
            raise ConflictException(
                "Variant SKU or product options already exist"
            ) from exc
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to update product variant")
            raise InternalServerException("Failed to update variant") from exc
        return VariantDetailResponse(variant=VariantResponse.model_validate(updated))

    async def variants_delete(
        self, raw_token: str, product_id: int, variant_id: int
    ) -> MessageResponse:
        """Delete a variant unless it is the last variant or has order history."""
        await self._get_admin_person(raw_token)
        try:
            if (
                await get_variant_for_product(
                    self.main_database, product_id, variant_id
                )
                is None
            ):
                raise NotFoundException("Variant not found")
            if not await delete_product_variant(
                self.main_database, product_id, variant_id
            ):
                raise ConflictException(
                    "Cannot delete the last variant or a variant with existing orders"
                )
            await self.main_database.commit()
        except ConflictException, NotFoundException:
            await self.main_database.rollback()
            raise
        except IntegrityError as exc:
            await self.main_database.rollback()
            raise ConflictException("Variant has existing orders") from exc
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to delete product variant")
            raise InternalServerException("Failed to delete variant") from exc
        return MessageResponse(message="Variant deleted")

    async def images_post(
        self,
        raw_token: str,
        product_id: int,
        payload: CreateImageRequest,
    ) -> ImageDetailResponse:
        """Add a product image, optionally scoped to a product variant."""
        await self._get_admin_person(raw_token)
        try:
            if await get_product_by_id(self.main_database, product_id) is None:
                raise NotFoundException("Product not found")
            if (
                payload.variant_id is not None
                and await get_variant_for_product(
                    self.main_database, product_id, payload.variant_id
                )
                is None
            ):
                raise ConflictException("Image variant does not belong to the product")
            image = ProductImage(product_id=product_id, **payload.model_dump())
            await create_product_image(self.main_database, image)
            await self.main_database.commit()
        except ConflictException, NotFoundException:
            await self.main_database.rollback()
            raise
        except IntegrityError as exc:
            await self.main_database.rollback()
            raise ConflictException(
                "Image conflicts with a product constraint"
            ) from exc
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to create product image")
            raise InternalServerException("Failed to create product image") from exc
        return ImageDetailResponse(image=ImageResponse.model_validate(image))

    async def images_delete(
        self, raw_token: str, product_id: int, image_id: int
    ) -> MessageResponse:
        """Delete an image belonging to a product."""
        await self._get_admin_person(raw_token)
        try:
            deleted = await delete_product_image(
                self.main_database, product_id, image_id
            )
            if not deleted:
                raise NotFoundException("Image not found")
            await self.main_database.commit()
        except NotFoundException:
            await self.main_database.rollback()
            raise
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to delete product image")
            raise InternalServerException("Failed to delete product image") from exc
        return MessageResponse(message="Image deleted")

    async def _record_event(
        self,
        session_token: UUID | None,
        event_type: str,
        page_url: str,
        *,
        category_id: int | None = None,
        product_id: int | None = None,
        search_query: str | None = None,
        person_id: int | None = None,
    ) -> None:
        """Record an event for an active session without affecting catalog reads."""
        if session_token is None:
            return
        try:
            session = await get_session_by_token(self.telemetry_database, session_token)
            if session is None or (
                session.person_id is not None
                and (person_id is None or session.person_id != person_id)
            ):
                await self.telemetry_database.rollback()
                return
            if session.person_id is None and person_id is not None:
                linked = await link_session_person(
                    self.telemetry_database, session.session_id, person_id
                )
                if linked is None:
                    await self.telemetry_database.rollback()
                    return
            event_time = datetime.now(UTC).replace(tzinfo=None)
            await create_events(
                self.telemetry_database,
                [
                    Event(
                        session_id=session.session_id,
                        person_id=person_id or session.person_id,
                        event_type=event_type,
                        page_url=page_url,
                        category_id=category_id,
                        product_id=product_id,
                        search_query=search_query,
                        occurred_at=event_time,
                    )
                ],
            )
            await update_session_last_seen(
                self.telemetry_database, session.session_id, event_time
            )
            await self.telemetry_database.commit()
            logger.debug("Catalog telemetry recorded", extra={"event_type": event_type})
        except Exception:
            await self.telemetry_database.rollback()
            logger.exception("Failed to record catalog telemetry")

    async def _get_person(self, raw_token: str) -> Person:
        """Validate a bearer token for optional authenticated browsing."""
        try:
            token_person = await get_valid_token_by_hash(
                self.main_database, self.jwt.hash_token(raw_token)
            )
        except Exception as exc:
            logger.exception("Failed to validate catalog access token")
            raise InternalServerException("Failed to validate access token") from exc
        if token_person is None:
            raise UnauthorizedException("Invalid token")
        return token_person[1]

    async def _get_admin_person(self, raw_token: str) -> Person:
        """Validate bearer token and require the Admin role."""
        person = await self._get_person(raw_token)
        if person.role != "Admin":
            raise ForbiddenException("Admin role required")
        return person

    @staticmethod
    def _pagination(page: int, limit: int, total: int) -> dict[str, int]:
        return {
            "page": page,
            "limit": limit,
            "total_items": total,
            "total_pages": ceil(total / limit) if total else 0,
        }

    @classmethod
    def _sort_category_tree(cls, categories: list[CategoryTreeResponse]) -> None:
        categories.sort(
            key=lambda category: (category.name.casefold(), category.category_id)
        )
        for category in categories:
            cls._sort_category_tree(category.children)
