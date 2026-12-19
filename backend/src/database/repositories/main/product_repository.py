"""Async persistence interfaces for products, variants, and images."""

from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Literal

from sqlalchemy import delete, exists, func, literal, or_, select, true, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.database.models.main.main_model import (
    Category,
    Comment,
    OrderItem,
    Product,
    ProductImage,
    ProductVariant,
)


async def list_products(
    session: AsyncSession,
    *,
    category_id: int | None = None,
    search: str | None = None,
    min_price: Decimal | None = None,
    max_price: Decimal | None = None,
    in_stock: bool | None = None,
    include_inactive: bool = False,
    sort: Literal["newest", "price_asc", "price_desc"] = "newest",
    page: int = 1,
    limit: int = 20,
) -> tuple[list[tuple[Product, Decimal, Decimal, str | None, float | None, int]], int]:
    """List active products with price, image, and approved-review projections.

    Args:
        session: Database session to query.
        category_id: Optional category filter.
        search: Optional match against product names or variant SKUs.
        min_price: Optional lower bound for effective variant price.
        max_price: Optional upper bound for effective variant price.
        in_stock: Optional availability filter.
        sort: Product ordering policy.
        page: One-based result page.
        limit: Maximum results per page.

    Returns:
        A tuple of product, starting price, base price, image URL, average
        approved rating, and approved review count rows, followed by the total.
    """
    effective_price = func.coalesce(
        ProductVariant.discount_price, ProductVariant.base_price
    )
    variant_filters = [] if include_inactive else [ProductVariant.is_active == true()]
    if in_stock is True:
        variant_filters.append(ProductVariant.stock > 0)
    elif in_stock is False:
        variant_filters.append(ProductVariant.stock == 0)
    if min_price is not None:
        variant_filters.append(effective_price >= min_price)
    if max_price is not None:
        variant_filters.append(effective_price <= max_price)

    price_rows = (
        select(
            ProductVariant.product_id.label("product_id"),
            func.min(effective_price).label("starting_price"),
        )
        .where(*variant_filters)
        .group_by(ProductVariant.product_id)
        .subquery()
    )
    conditions = [] if include_inactive else [Product.is_active == true()]
    if category_id is not None:
        category_tree = (
            select(Category.category_id.label("category_id"))
            .where(Category.category_id == category_id)
            .cte(name="category_tree", recursive=True)
        )
        category_tree = category_tree.union_all(
            select(Category.category_id).join(
                category_tree,
                Category.parent_id == category_tree.c.category_id,
            )
        )
        conditions.append(Product.category_id.in_(select(category_tree.c.category_id)))
    if search:
        sku_filters = [
            ProductVariant.product_id == Product.product_id,
            ProductVariant.sku.ilike(f"%{search}%"),
        ]
        if not include_inactive:
            sku_filters.append(ProductVariant.is_active == true())
        matching_sku = exists().where(*sku_filters)
        conditions.append(or_(Product.name.ilike(f"%{search}%"), matching_sku))
    count_conditions = [
        *conditions,
        exists().where(price_rows.c.product_id == Product.product_id),
    ]
    count_stmt = select(func.count()).select_from(Product).where(*count_conditions)
    total = await session.scalar(count_stmt) or 0

    review_rows = (
        select(
            ProductVariant.product_id.label("product_id"),
            func.avg(Comment.rating).label("average_rating"),
            func.count(Comment.comment_id).label("review_count"),
        )
        .join(Comment, Comment.variant_id == ProductVariant.variant_id)
        .where(Comment.status == "Approved")
        .group_by(ProductVariant.product_id)
        .subquery()
    )
    image_url = (
        select(ProductImage.image_url)
        .where(
            ProductImage.product_id == Product.product_id,
            ProductImage.variant_id.is_(None),
            ProductImage.is_primary == true(),
        )
        .limit(1)
        .correlate(Product)
        .scalar_subquery()
    )
    base_price = (
        select(ProductVariant.base_price)
        .where(
            ProductVariant.product_id == Product.product_id,
            *variant_filters,
        )
        .order_by(effective_price.asc(), ProductVariant.variant_id.asc())
        .limit(1)
        .correlate(Product)
        .scalar_subquery()
    )
    stmt = (
        select(
            Product,
            price_rows.c.starting_price,
            base_price,
            image_url,
            review_rows.c.average_rating,
            func.coalesce(review_rows.c.review_count, 0),
        )
        .join(price_rows, price_rows.c.product_id == Product.product_id)
        .outerjoin(review_rows, review_rows.c.product_id == Product.product_id)
        .where(*conditions)
    )
    if sort == "price_asc":
        stmt = stmt.order_by(
            price_rows.c.starting_price.asc(), Product.product_id.asc()
        )
    elif sort == "price_desc":
        stmt = stmt.order_by(
            price_rows.c.starting_price.desc(), Product.product_id.asc()
        )
    else:
        stmt = stmt.order_by(Product.created_at.desc(), Product.product_id.desc())
    stmt = stmt.offset(max(page - 1, 0) * limit).limit(limit)
    rows = (await session.execute(stmt)).all()
    return [
        (
            row[0],
            row[1],
            row[2],
            row[3],
            float(row[4]) if row[4] is not None else None,
            int(row[5] or 0),
        )
        for row in rows
    ], total


async def get_product_details(
    session: AsyncSession, product_id: int, *, include_inactive: bool = False
) -> tuple[Product, list[ProductVariant], list[ProductImage], float | None, int] | None:
    """Load a product, its variants, images, and approved review summary.

    Args:
        session: Database session to query.
        product_id: Product identifier.

    Returns:
        Product details and rating aggregates, or ``None`` when unavailable.
    """
    product = await session.scalar(
        select(Product).where(
            Product.product_id == product_id,
            *([] if include_inactive else [Product.is_active == true()]),
        )
    )
    if product is None:
        return None
    variants = list(
        (
            await session.scalars(
                select(ProductVariant)
                .where(
                    ProductVariant.product_id == product_id,
                    *([] if include_inactive else [ProductVariant.is_active == true()]),
                )
                .order_by(ProductVariant.variant_id.asc())
            )
        ).all()
    )
    images = list(
        (
            await session.scalars(
                select(ProductImage)
                .where(ProductImage.product_id == product_id)
                .order_by(ProductImage.display_order.asc(), ProductImage.image_id.asc())
            )
        ).all()
    )
    rating_stmt = select(
        func.avg(Comment.rating), func.count(Comment.comment_id)
    ).where(
        Comment.variant_id.in_(
            select(ProductVariant.variant_id).where(
                ProductVariant.product_id == product_id
            )
        ),
        Comment.status == "Approved",
    )
    average_rating, review_count = (await session.execute(rating_stmt)).one()
    rating = float(average_rating) if average_rating is not None else None
    return product, variants, images, rating, int(review_count or 0)


async def get_product_by_slug(session: AsyncSession, slug: str) -> Product | None:
    """Find a product by its unique slug.

    Args:
        session: Database session to query.
        slug: Product slug.

    Returns:
        The product record, or ``None`` when it does not exist.
    """
    return await session.scalar(select(Product).where(Product.slug == slug))


async def get_product_by_id(session: AsyncSession, product_id: int) -> Product | None:
    """Find a product by primary key.

    Args:
        session: Database session to query.
        product_id: Product identifier.

    Returns:
        The product record, or ``None`` when it does not exist.
    """
    return await session.get(Product, product_id)


async def create_product_with_variants(
    session: AsyncSession,
    product: Product,
    variants: Sequence[ProductVariant],
) -> tuple[Product, list[ProductVariant]]:
    """Create a product and its initial variants in the caller's transaction.

    Args:
        session: Database session for the atomic insert.
        product: Product values to persist.
        variants: At least one initial variant for the product.

    Returns:
        The persisted product and its persisted variants.
    """
    if not variants:
        raise ValueError("A product must have at least one variant.")
    session.add(product)
    await session.flush()
    for variant in variants:
        variant.product_id = product.product_id
    session.add_all(variants)
    await session.flush()
    return product, list(variants)


async def update_product(
    session: AsyncSession, product_id: int, changes: Mapping[str, object]
) -> Product | None:
    """Update product fields and its modification timestamp.

    Args:
        session: Database session for the update.
        product_id: Product to update.
        changes: Fields explicitly supplied by the update request.

    Returns:
        The updated product, or ``None`` when it does not exist.
    """
    product = await get_product_by_id(session, product_id)
    if product is None:
        return None
    allowed_fields = {"category_id", "name", "slug", "description", "is_active"}
    for field, value in changes.items():
        if field in allowed_fields:
            setattr(product, field, value)
    product.updated_at = func.sysutcdatetime()
    await session.flush()
    return product


async def delete_product(session: AsyncSession, product_id: int) -> bool:
    """Delete a product when its variants have no historical order items.

    Args:
        session: Database session for the deletion.
        product_id: Product to delete.

    Returns:
        Whether the product was deleted.
    """
    product = await get_product_by_id(session, product_id)
    if product is None:
        return False
    has_order_history = exists(
        select(OrderItem.order_item_id)
        .join(ProductVariant, ProductVariant.variant_id == OrderItem.variant_id)
        .where(ProductVariant.product_id == product_id)
    )
    if await session.scalar(select(literal(True)).where(has_order_history)):
        return False
    await session.execute(
        delete(ProductImage).where(ProductImage.product_id == product_id)
    )
    await session.delete(product)
    await session.flush()
    return True


async def get_variant_for_product(
    session: AsyncSession, product_id: int, variant_id: int
) -> ProductVariant | None:
    """Find a variant and verify that it belongs to a product.

    Args:
        session: Database session to query.
        product_id: Expected parent product.
        variant_id: Variant identifier.

    Returns:
        The matching variant, or ``None`` when it is not associated.
    """
    stmt = select(ProductVariant).where(
        ProductVariant.product_id == product_id,
        ProductVariant.variant_id == variant_id,
    )
    return await session.scalar(stmt)


async def create_product_variant(
    session: AsyncSession, variant: ProductVariant
) -> ProductVariant:
    """Create a product variant.

    Args:
        session: Database session for the insert.
        variant: Variant values to persist.

    Returns:
        The persisted variant.
    """
    session.add(variant)
    await session.flush()
    return variant


async def update_product_variant(
    session: AsyncSession,
    product_id: int,
    variant_id: int,
    changes: Mapping[str, object],
) -> ProductVariant | None:
    """Update a variant belonging to a product.

    Args:
        session: Database session for the update.
        product_id: Expected parent product.
        variant_id: Variant to update.
        changes: Fields explicitly supplied by the update request.

    Returns:
        The updated variant, or ``None`` when it is not associated.
    """
    variant = await get_variant_for_product(session, product_id, variant_id)
    if variant is None:
        return None
    allowed_fields = {
        "color",
        "size",
        "base_price",
        "discount_price",
        "kdv_rate",
        "sku",
        "stock",
        "is_active",
    }
    for field, value in changes.items():
        if field in allowed_fields:
            setattr(variant, field, value)
    variant.updated_at = func.sysutcdatetime()
    await session.flush()
    return variant


async def delete_product_variant(
    session: AsyncSession, product_id: int, variant_id: int
) -> bool:
    """Delete a variant when it is neither the last variant nor historically ordered.

    Args:
        session: Database session for the deletion.
        product_id: Expected parent product.
        variant_id: Variant to delete.

    Returns:
        Whether the variant was deleted.
    """
    variant = await get_variant_for_product(session, product_id, variant_id)
    if variant is None:
        return False
    variant_count = await session.scalar(
        select(func.count())
        .select_from(ProductVariant)
        .where(ProductVariant.product_id == product_id)
    )
    has_order_history = await session.scalar(
        select(literal(True)).where(exists().where(OrderItem.variant_id == variant_id))
    )
    if (variant_count or 0) <= 1 or has_order_history:
        return False
    await session.execute(
        delete(ProductImage).where(ProductImage.variant_id == variant_id)
    )
    await session.delete(variant)
    await session.flush()
    return True


async def create_product_image(
    session: AsyncSession, image: ProductImage
) -> ProductImage:
    """Create an image after validating its optional product variant.

    Args:
        session: Database session for the insert.
        image: Image values to persist.

    Returns:
        The persisted image.
    """
    if await session.get(Product, image.product_id) is None:
        raise ValueError("Product does not exist.")
    if (
        image.variant_id is not None
        and await get_variant_for_product(session, image.product_id, image.variant_id)
        is None
    ):
        raise ValueError("Image variant does not belong to the product.")
    if image.is_primary:
        await session.execute(
            update(ProductImage)
            .where(
                ProductImage.product_id == image.product_id,
                ProductImage.variant_id == image.variant_id,
                ProductImage.is_primary == true(),
            )
            .values(is_primary=False)
        )
    session.add(image)
    await session.flush()
    return image


async def get_product_image(
    session: AsyncSession, product_id: int, image_id: int
) -> ProductImage | None:
    """Find an image belonging to a product.

    Args:
        session: Database session to query.
        product_id: Expected parent product.
        image_id: Image identifier.

    Returns:
        The matching image, or ``None`` when it is not associated.
    """
    stmt = select(ProductImage).where(
        ProductImage.product_id == product_id,
        ProductImage.image_id == image_id,
    )
    return await session.scalar(stmt)


async def delete_product_image(
    session: AsyncSession, product_id: int, image_id: int
) -> bool:
    """Delete an image belonging to a product.

    Args:
        session: Database session for the deletion.
        product_id: Expected parent product.
        image_id: Image to delete.

    Returns:
        Whether the image was deleted.
    """
    image = await get_product_image(session, product_id, image_id)
    if image is None:
        return False
    await session.delete(image)
    await session.flush()
    return True
