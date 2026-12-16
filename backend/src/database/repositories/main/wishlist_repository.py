"""Async persistence interfaces for customer wishlists."""

from sqlalchemy import delete, insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.database.models.main.main_model import (
    Product,
    ProductVariant,
    Wishlist,
    WishlistItem,
)


class DuplicateWishlistItemError(Exception):
    """Raised when a variant is already present in a wishlist."""


async def get_wishlist_by_person(
    session: AsyncSession, person_id: int
) -> Wishlist | None:
    """Find the one-to-one wishlist owned by a person.

    Args:
        session: Database session to query.
        person_id: Wishlist owner.

    Returns:
        The wishlist record, or ``None`` when it does not exist.
    """
    stmt = select(Wishlist).where(
        Wishlist.person_id == person_id,
    )
    return await session.scalar(stmt)


async def create_wishlist(session: AsyncSession, wishlist: Wishlist) -> Wishlist:
    """Create a person's wishlist, typically during registration.

    Args:
        session: Database session for the insert.
        wishlist: Wishlist values to persist.

    Returns:
        The persisted wishlist record.
    """
    session.add(wishlist)
    await session.flush()
    return wishlist


async def get_wishlist_details(
    session: AsyncSession, person_id: int
) -> tuple[Wishlist, list[tuple[WishlistItem, ProductVariant, Product]]] | None:
    """Load wishlist items with their product and variant data.

    Args:
        session: Database session to query.
        person_id: Owner of the wishlist.

    Returns:
        The wishlist and joined item rows, or ``None`` when no wishlist exists.
    """
    stmt = (
        select(Wishlist, WishlistItem, ProductVariant, Product)
        .outerjoin(WishlistItem, WishlistItem.wishlist_id == Wishlist.wishlist_id)
        .outerjoin(ProductVariant, ProductVariant.variant_id == WishlistItem.variant_id)
        .outerjoin(Product, Product.product_id == ProductVariant.product_id)
        .where(Wishlist.person_id == person_id)
        .order_by(WishlistItem.wishlist_item_id.desc())
    )

    rows = (await session.execute(stmt)).all()
    if not rows:
        return None

    wishlist = rows[0][0]
    items = [
        (item, variant, product)
        for _, item, variant, product in rows
        if item is not None and variant is not None and product is not None
    ]
    return wishlist, items


async def add_wishlist_item(
    session: AsyncSession, person_id: int, variant_id: int
) -> WishlistItem | None:
    """Add a variant to a person's wishlist.

    Args:
        session: Database session for the insert.
        person_id: Owner of the wishlist.
        variant_id: Product variant to add.

    Returns:
        The persisted wishlist item, or ``None`` when the wishlist or
        variant does not exist.

    Raises:
        DuplicateWishlistItemError: If the variant is already in the wishlist.
    """
    source_select = (
        select(
            Wishlist.wishlist_id,
            ProductVariant.variant_id,
        )
        .join(ProductVariant, ProductVariant.variant_id == variant_id)
        .where(Wishlist.person_id == person_id)
    )

    stmt = (
        insert(WishlistItem)
        .from_select(["wishlist_id", "variant_id"], source_select)
        .returning(WishlistItem)
    )
    try:
        async with session.begin_nested():
            result = await session.scalar(stmt)
            await session.flush()
        return result
    except IntegrityError as error:
        raise DuplicateWishlistItemError(
            "Variant is already present in the wishlist."
        ) from error


async def get_wishlist_item(
    session: AsyncSession, person_id: int, wishlist_item_id: int
) -> WishlistItem | None:
    """Find a wishlist item after verifying wishlist ownership.

    Args:
        session: Database session to query.
        person_id: Expected owner of the item.
        wishlist_item_id: Wishlist item identifier.

    Returns:
        The owned item, or ``None`` when it is not found.
    """
    stmt = (
        select(WishlistItem)
        .join(Wishlist, Wishlist.wishlist_id == WishlistItem.wishlist_id)
        .where(
            Wishlist.person_id == person_id,
            WishlistItem.wishlist_item_id == wishlist_item_id,
        )
    )
    return await session.scalar(stmt)


async def delete_wishlist_item(
    session: AsyncSession, person_id: int, wishlist_item_id: int
) -> bool:
    """Remove an owned item from a wishlist.

    Args:
        session: Database session for the deletion.
        person_id: Expected owner of the item.
        wishlist_item_id: Wishlist item to remove.

    Returns:
        Whether a wishlist item was deleted.
    """
    stmt = (
        delete(WishlistItem)
        .where(
            WishlistItem.wishlist_item_id == wishlist_item_id,
            WishlistItem.wishlist_id.in_(
                select(Wishlist.wishlist_id).where(Wishlist.person_id == person_id)
            ),
        )
        .returning(WishlistItem.wishlist_item_id)
    )
    deleted_id = await session.scalar(stmt)
    await session.flush()
    return deleted_id is not None
