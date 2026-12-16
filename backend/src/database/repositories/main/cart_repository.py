"""Async persistence interfaces for customer carts."""

from sqlalchemy import (
    case,
    delete,
    exists,
    func,
    insert,
    literal,
    or_,
    select,
    true,
    update,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.database.models.main.main_model import (
    Cart,
    CartItem,
    Product,
    ProductImage,
    ProductVariant,
)


async def get_cart_by_person(session: AsyncSession, person_id: int) -> Cart | None:
    """Find the one-to-one cart owned by a person.

    Args:
        session: Database session to query.
        person_id: Cart owner.

    Returns:
        The cart record, or ``None`` when it does not exist.
    """
    stmt = select(Cart).where(Cart.person_id == person_id)
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def create_cart(session: AsyncSession, cart: Cart) -> Cart:
    """Create a person's cart, typically during registration.

    Args:
        session: Database session for the insert.
        cart: Cart values to persist.

    Returns:
        The persisted cart record.
    """
    session.add(cart)
    await session.flush()
    return cart


async def get_cart_details(
    session: AsyncSession, person_id: int
) -> (
    tuple[Cart, list[tuple[CartItem, ProductVariant, Product, ProductImage | None]]]
    | None
):
    """Load cart items with live product, variant, and primary-image data.

    Args:
        session: Database session to query.
        person_id: Owner of the cart.

    Returns:
        The cart and its joined item rows, or ``None`` when no cart exists.
    """
    primary_image_id = (
        select(ProductImage.image_id)
        .where(
            ProductImage.product_id == Product.product_id,
            ProductImage.is_primary == true(),
            or_(
                ProductImage.variant_id == ProductVariant.variant_id,
                ProductImage.variant_id.is_(None),
            ),
        )
        .order_by(
            case((ProductImage.variant_id == ProductVariant.variant_id, 0), else_=1)
        )
        .limit(1)
        .correlate(Product, ProductVariant)
        .scalar_subquery()
    )
    stmt = (
        select(Cart, CartItem, ProductVariant, Product, ProductImage)
        .outerjoin(CartItem, Cart.cart_id == CartItem.cart_id)
        .outerjoin(ProductVariant, CartItem.variant_id == ProductVariant.variant_id)
        .outerjoin(Product, ProductVariant.product_id == Product.product_id)
        .outerjoin(ProductImage, ProductImage.image_id == primary_image_id)
        .where(Cart.person_id == person_id)
        .order_by(CartItem.cart_item_id.asc())
    )

    result = await session.execute(stmt)
    rows = result.all()
    if not rows:
        return None

    cart: Cart = rows[0][0]
    items: list[tuple[CartItem, ProductVariant, Product, ProductImage | None]] = []
    for _, cart_item, variant, product, image in rows:
        if cart_item is not None:
            items.append((cart_item, variant, product, image))

    return cart, items


async def get_cart_item(
    session: AsyncSession, person_id: int, cart_item_id: int
) -> CartItem | None:
    """Find a cart item after verifying cart ownership.

    Args:
        session: Database session to query.
        person_id: Expected owner of the cart item.
        cart_item_id: Cart item identifier.

    Returns:
        The owned item, or ``None`` when it is not found.
    """
    stmt = (
        select(CartItem)
        .where(CartItem.cart_item_id == cart_item_id)
        .join(Cart, Cart.cart_id == CartItem.cart_id)
        .where(Cart.person_id == person_id)
    )
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def add_cart_item(
    session: AsyncSession, person_id: int, variant_id: int, quantity: int
) -> CartItem | None:
    """Add a variant to a cart or increment its existing quantity.

    Args:
        session: Database session for the insert or update.
        person_id: Owner of the cart.
        variant_id: Variant to add.
        quantity: Quantity to add to the cart.

    Returns:
        The inserted or updated cart item, or ``None`` when the cart or
        variant is unavailable.
    """
    if quantity < 1:
        return None
    cart_id_sq = (
        select(Cart.cart_id).where(Cart.person_id == person_id).scalar_subquery()
    )
    existing_variant_available = exists(
        select(ProductVariant.variant_id)
        .join(Product, Product.product_id == ProductVariant.product_id)
        .where(
            ProductVariant.variant_id == CartItem.variant_id,
            ProductVariant.is_active == true(),
            Product.is_active == true(),
            ProductVariant.stock >= CartItem.quantity + quantity,
        )
    )
    update_stmt = (
        update(CartItem)
        .where(
            CartItem.cart_id == cart_id_sq,
            CartItem.variant_id == variant_id,
            existing_variant_available,
        )
        .values(quantity=CartItem.quantity + quantity, updated_at=func.sysutcdatetime())
        .returning(CartItem)
    )
    existing_item = await session.scalar(update_stmt)
    if existing_item is not None:
        await session.flush()
        return existing_item

    variant_available = exists(
        select(ProductVariant.variant_id)
        .join(Product, Product.product_id == ProductVariant.product_id)
        .where(
            ProductVariant.variant_id == variant_id,
            ProductVariant.is_active == true(),
            Product.is_active == true(),
            ProductVariant.stock >= quantity,
        )
    )
    insert_stmt = (
        insert(CartItem)
        .from_select(
            ["cart_id", "variant_id", "quantity"],
            select(Cart.cart_id, literal(variant_id), literal(quantity)).where(
                Cart.person_id == person_id,
                variant_available,
            ),
        )
        .returning(CartItem)
    )
    try:
        async with session.begin_nested():
            inserted_item = await session.scalar(insert_stmt)
            await session.flush()
        if inserted_item is not None:
            return inserted_item
    except IntegrityError:
        # Another request may have inserted this variant after the first UPDATE.
        return await session.scalar(update_stmt)
    return None


async def update_cart_item_quantity(
    session: AsyncSession, person_id: int, cart_item_id: int, quantity: int
) -> CartItem | None:
    """Set an owned cart item's quantity.

    Args:
        session: Database session for the update.
        person_id: Expected owner of the cart item.
        cart_item_id: Cart item to update.
        quantity: New quantity, which must meet current stock rules.

    Returns:
        The updated item, or ``None`` when it is not found or unavailable.
    """
    if quantity < 1:
        return None
    cart_id_sq = (
        select(Cart.cart_id).where(Cart.person_id == person_id).scalar_subquery()
    )
    available_variant = exists(
        select(ProductVariant.variant_id)
        .join(Product, Product.product_id == ProductVariant.product_id)
        .where(
            ProductVariant.variant_id == CartItem.variant_id,
            ProductVariant.is_active == true(),
            Product.is_active == true(),
            ProductVariant.stock >= quantity,
        )
    )
    update_stmt = (
        update(CartItem)
        .where(
            CartItem.cart_id == cart_id_sq,
            CartItem.cart_item_id == cart_item_id,
            available_variant,
        )
        .values(quantity=quantity, updated_at=func.sysutcdatetime())
        .returning(CartItem)
    )
    result = await session.scalar(update_stmt)
    await session.flush()
    return result


async def delete_cart_item(
    session: AsyncSession, person_id: int, cart_item_id: int
) -> bool:
    """Remove an owned item from a cart.

    Args:
        session: Database session for the deletion.
        person_id: Expected owner of the cart item.
        cart_item_id: Cart item to remove.

    Returns:
        Whether a cart item was deleted.
    """
    cart_id_sq = (
        select(Cart.cart_id).where(Cart.person_id == person_id).scalar_subquery()
    )
    delete_stmt = (
        delete(CartItem)
        .where(
            CartItem.cart_id == cart_id_sq,
            CartItem.cart_item_id == cart_item_id,
        )
        .returning(CartItem.cart_item_id)
    )
    result = await session.scalar(delete_stmt)
    await session.flush()
    return result is not None
