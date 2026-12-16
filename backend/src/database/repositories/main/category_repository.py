"""Async persistence interfaces for product categories."""

from collections.abc import Mapping

from sqlalchemy import delete, exists, func, literal, select, true, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from src.database.models.main.main_model import Category, Product


async def list_categories(
    session: AsyncSession,
    include_inactive: bool = False,
    parent_id: int | None = None,
) -> list[Category]:
    """List categories for public or administrative navigation.

    Args:
        session: Database session to query.
        include_inactive: Whether inactive categories are included.
        parent_id: Optional parent category filter; ``None`` selects roots.

    Returns:
        Matching category records for the API layer to arrange as a tree.
    """
    stmt = select(Category)
    if not include_inactive:
        stmt = stmt.where(Category.is_active == true())
    if parent_id is not None:
        stmt = stmt.where(Category.parent_id == parent_id)
    else:
        stmt = stmt.where(Category.parent_id.is_(None))

    result = await session.execute(stmt)
    return list(result.scalars().all())


async def list_all_categories(
    session: AsyncSession, include_inactive: bool = False
) -> list[Category]:
    """Load all categories in stable hierarchy-friendly order.

    Args:
        session: Database session to query.
        include_inactive: Whether inactive categories are included.

    Returns:
        Category records ordered by parent and identifier.
    """
    stmt = select(Category)
    if not include_inactive:
        stmt = stmt.where(Category.is_active == true())
    stmt = stmt.order_by(Category.parent_id.asc(), Category.category_id.asc())
    return list((await session.scalars(stmt)).all())


async def get_category_by_id(
    session: AsyncSession, category_id: int
) -> Category | None:
    """Find a category by primary key.

    Args:
        session: Database session to query.
        category_id: Category identifier.

    Returns:
        The category record, or ``None`` when it does not exist.
    """
    stmt = select(Category).where(Category.category_id == category_id)
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def get_category_by_slug(session: AsyncSession, slug: str) -> Category | None:
    """Find a category by its unique slug.

    Args:
        session: Database session to query.
        slug: Category slug.

    Returns:
        The category record, or ``None`` when it does not exist.
    """
    stmt = select(Category).where(Category.slug == slug)
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def list_category_ancestors(
    session: AsyncSession, category_id: int
) -> list[Category]:
    """Load a category's ancestor chain for hierarchy validation.

    Args:
        session: Database session to query.
        category_id: Category whose parent chain is requested.

    Returns:
        Ancestor records ordered from the immediate parent to the root.
    """
    parent = aliased(Category)
    cte_ancestors = (
        select(
            parent.category_id.label("category_id"),
            parent.parent_id.label("parent_id"),
            literal(1).label("level"),
        )
        .join(Category, Category.parent_id == parent.category_id)
        .where(Category.category_id == category_id)
        .cte(name="ancestors", recursive=True)
    )
    cte_ancestors = cte_ancestors.union_all(
        select(
            Category.category_id,
            Category.parent_id,
            (cte_ancestors.c.level + 1).label("level"),
        ).join(cte_ancestors, Category.category_id == cte_ancestors.c.parent_id)
    )
    stmt = (
        select(Category)
        .join(cte_ancestors, Category.category_id == cte_ancestors.c.category_id)
        .order_by(cte_ancestors.c.level.asc())
    )
    result = await session.scalars(stmt)
    return list(result.all())


async def create_category(session: AsyncSession, category: Category) -> Category:
    """Create a category after its parent and slug have been validated.

    Args:
        session: Database session for the insert.
        category: Category values to persist.

    Returns:
        The persisted category record.
    """
    session.add(category)
    await session.flush()
    return category


async def update_category(
    session: AsyncSession, category_id: int, changes: Mapping[str, object]
) -> Category | None:
    """Update category fields and its modification timestamp.

    Args:
        session: Database session for the update.
        category_id: Category to update.
        changes: Fields explicitly supplied by the update request.

    Returns:
        The updated category, or ``None`` when it does not exist.
    """
    if not changes:
        return await get_category_by_id(session, category_id)
    stmt = (
        update(Category)
        .where(Category.category_id == category_id)
        .values(**changes, updated_at=func.sysutcdatetime())
        .returning(Category)
    )
    result = await session.scalar(stmt)
    await session.flush()
    return result


async def delete_category(session: AsyncSession, category_id: int) -> bool:
    """Delete a category that has no child categories or products.

    Args:
        session: Database session for the deletion.
        category_id: Category to delete.

    Returns:
        Whether a category was deleted.
    """
    child = aliased(Category)
    has_children = exists().where(child.parent_id == Category.category_id)
    has_products = exists().where(Product.category_id == Category.category_id)

    stmt = (
        delete(Category)
        .where(
            Category.category_id == category_id,
            ~has_children,
            ~has_products,
        )
        .returning(Category.category_id)
    )
    result = await session.scalar(stmt)
    await session.flush()
    return result is not None
