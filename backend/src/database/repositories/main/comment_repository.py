"""Async persistence interfaces for customer product comments."""

from collections.abc import Mapping

from sqlalchemy import case, delete, exists, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.database.models.main.main_model import (
    Comment,
    Order,
    OrderItem,
    Person,
    ProductVariant,
)


async def list_comments(
    session: AsyncSession,
    *,
    product_id: int | None = None,
    variant_id: int | None = None,
    status: str = "Approved",
    page: int = 1,
    limit: int = 20,
) -> tuple[list[tuple[Comment, Person, ProductVariant, bool]], int]:
    """List comments with author, variant, and verified-purchase data.

    Args:
        session: Database session to query.
        product_id: Optional product-wide filter across its variants.
        variant_id: Optional variant filter.
        status: Comment moderation status to include.
        page: One-based result page.
        limit: Maximum results per page.

    Returns:
        Comment projection rows and the total number of matches.
    """
    filters = [Comment.status == status]
    if product_id is not None:
        filters.append(ProductVariant.product_id == product_id)
    if variant_id is not None:
        filters.append(Comment.variant_id == variant_id)

    count_stmt = (
        select(func.count(Comment.comment_id))
        .join(ProductVariant, Comment.variant_id == ProductVariant.variant_id)
        .where(*filters)
    )
    total = await session.scalar(count_stmt) or 0
    if total == 0:
        return [], 0

    is_verified_purchase = case(
        (
            exists().where(
                Order.person_id == Comment.person_id,
                OrderItem.order_id == Order.order_id,
                OrderItem.variant_id == Comment.variant_id,
                Order.status == "Delivered",
            ),
            1,
        ),
        else_=0,
    ).label("is_verified_purchase")

    offset = (page - 1) * limit
    stmt = (
        select(Comment, Person, ProductVariant, is_verified_purchase)
        .join(Person, Comment.person_id == Person.person_id)
        .join(ProductVariant, Comment.variant_id == ProductVariant.variant_id)
        .where(*filters)
        .order_by(Comment.created_at.desc(), Comment.comment_id.desc())
        .offset(offset)
        .limit(limit)
    )

    result = await session.execute(stmt)
    rows = [(row[0], row[1], row[2], bool(row[3])) for row in result.all()]
    return rows, total


async def get_comment_by_id(session: AsyncSession, comment_id: int) -> Comment | None:
    """Find a comment by primary key.

    Args:
        session: Database session to query.
        comment_id: Comment identifier.

    Returns:
        The comment record, or ``None`` when it does not exist.
    """
    stmt = select(Comment).where(Comment.comment_id == comment_id)
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def create_comment(session: AsyncSession, comment: Comment) -> Comment:
    """Create a comment in pending moderation status.

    Args:
        session: Database session for the insert.
        comment: Comment values to persist.

    Returns:
        The persisted comment.
    """
    comment.status = "Pending"
    session.add(comment)
    await session.flush()
    await session.refresh(comment)
    return comment


async def update_comment(
    session: AsyncSession,
    comment_id: int,
    person_id: int,
    is_admin: bool,
    changes: Mapping[str, object],
) -> Comment | None:
    """Update an author's comment or apply an administrator moderation action.

    Args:
        session: Database session for the update.
        comment_id: Comment to update.
        person_id: Requesting person's identifier.
        is_admin: Whether the requester has moderator privileges.
        changes: Fields explicitly supplied by the update request.

    Returns:
        The updated comment, or ``None`` when it is unavailable to the caller.
    """
    allowed_fields = {"status"} if is_admin else {"rating", "text"}
    update_data = {
        field: value for field, value in changes.items() if field in allowed_fields
    }
    if not update_data:
        return None
    if not is_admin:
        update_data["status"] = "Pending"
    update_data["updated_at"] = func.sysutcdatetime()
    filters = [Comment.comment_id == comment_id]
    if not is_admin:
        filters.append(Comment.person_id == person_id)
    stmt = (
        update(Comment)
        .where(*filters)
        .values(**update_data)
        .execution_options(synchronize_session=False)
    )
    updated_stmt = (
        select(Comment).where(*filters).execution_options(populate_existing=True)
    )
    try:
        async with session.begin_nested():
            await session.execute(stmt)
            updated = await session.scalar(updated_stmt)
            await session.flush()
        return updated
    except IntegrityError:
        return None


async def delete_comment(
    session: AsyncSession, comment_id: int, person_id: int, is_admin: bool
) -> bool:
    """Delete a comment owned by the requester or selected by an administrator.

    Args:
        session: Database session for the deletion.
        comment_id: Comment to delete.
        person_id: Requesting person's identifier.
        is_admin: Whether the requester has administrator privileges.

    Returns:
        Whether a comment was deleted.
    """
    stmt = (
        delete(Comment)
        .where(Comment.comment_id == comment_id)
        .returning(Comment.comment_id)
    )
    if not is_admin:
        stmt = stmt.where(Comment.person_id == person_id)
    result = await session.scalar(stmt)
    await session.flush()
    return result is not None
