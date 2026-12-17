"""Shopping cart and wishlist operations."""

import json
import logging
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ...database.models.main.main_model import (
    Person,
    Product,
    ProductVariant,
)
from ...database.models.telemetry.telemetry_model import Event
from ...database.repositories.main.cart_repository import (
    add_cart_item,
    delete_cart_item,
    get_cart_by_person,
    get_cart_details,
    get_cart_item,
    update_cart_item_quantity,
)
from ...database.repositories.main.person_repository import get_valid_token_by_hash
from ...database.repositories.main.wishlist_repository import (
    DuplicateWishlistItemError,
    add_wishlist_item,
    delete_wishlist_item,
    get_wishlist_by_person,
    get_wishlist_details,
)
from ...database.repositories.telemetry.session_repository import (
    create_events,
    get_session_by_token,
    link_session_person,
    update_session_last_seen,
)
from ...schemas.common import MessageResponse
from ...schemas.shopping import (
    AddCartItemRequest,
    AddWishlistItemRequest,
    CartItemDetailResponse,
    CartItemEnvelope,
    CartItemResponse,
    CartResponse,
    CartSummaryResponse,
    UpdateCartItemRequest,
    WishlistItemDetailResponse,
    WishlistItemEnvelope,
    WishlistItemResponse,
    WishlistResponse,
)
from ...utils.exceptions.exceptions import (
    ConflictException,
    InternalServerException,
    NotFoundException,
    UnauthorizedException,
)
from ...utils.security.jwt import JWTTokenProvider

logger = logging.getLogger(__name__)


class ShoppingService:
    """Manage the authenticated customer's cart and wishlist.

    Args:
        main_database: Request-scoped database session.
        jwt: Provider used to validate bearer tokens.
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

    async def cart_get(self, raw_token: str) -> CartResponse:
        """Return cart contents with current price and inventory data."""
        person = await self._get_authenticated_person(raw_token)
        try:
            result = await get_cart_details(self.main_database, person.person_id)
            if result is None:
                raise NotFoundException("Cart not found")
            cart, rows = result
            items: list[CartItemDetailResponse] = []
            subtotal = Decimal("0.00")
            items_total = Decimal("0.00")
            for cart_item, variant, product, image in rows:
                if variant is None or product is None:
                    continue
                base_price = Decimal(variant.base_price)
                effective_price = Decimal(variant.discount_price or variant.base_price)
                line_subtotal = base_price * cart_item.quantity
                line_total = effective_price * cart_item.quantity
                subtotal += line_subtotal
                items_total += line_total
                available = (
                    variant.is_active
                    and product.is_active
                    and variant.stock >= cart_item.quantity
                )
                items.append(
                    CartItemDetailResponse(
                        cart_item_id=cart_item.cart_item_id,
                        variant_id=variant.variant_id,
                        product_id=product.product_id,
                        product_name=product.name,
                        primary_image_url=image.image_url if image else None,
                        color=variant.color,
                        size=variant.size,
                        sku=variant.sku,
                        quantity=cart_item.quantity,
                        base_unit_price=base_price,
                        effective_unit_price=effective_price,
                        kdv_rate=variant.kdv_rate,
                        line_total=line_total,
                        available_stock=variant.stock,
                        is_available=available,
                    )
                )
            return CartResponse(
                cart_id=cart.cart_id,
                items=items,
                summary=CartSummaryResponse(
                    subtotal=subtotal,
                    variant_discount=subtotal - items_total,
                    items_total=items_total,
                ),
            )
        except NotFoundException:
            raise
        except Exception as exc:
            logger.exception("Failed to retrieve shopping cart")
            raise InternalServerException("Failed to retrieve cart") from exc

    async def cart_item_post(
        self,
        raw_token: str,
        payload: AddCartItemRequest,
        session_token: UUID | None = None,
    ) -> CartItemEnvelope:
        """Add a variant or increase its quantity within current stock limits."""
        person = await self._get_authenticated_person(raw_token)
        try:
            if await get_cart_by_person(self.main_database, person.person_id) is None:
                raise NotFoundException("Cart not found")
            variant_product = (
                await self.main_database.execute(
                    select(ProductVariant, Product)
                    .join(Product, Product.product_id == ProductVariant.product_id)
                    .where(ProductVariant.variant_id == payload.variant_id)
                )
            ).one_or_none()
            if variant_product is None:
                raise NotFoundException("Product variant not found")
            variant, product = variant_product
            if not variant.is_active or not product.is_active:
                raise ConflictException("Product variant is inactive")
            item = await add_cart_item(
                self.main_database,
                person.person_id,
                payload.variant_id,
                payload.quantity,
            )
            if item is None:
                raise ConflictException("Requested quantity exceeds available stock")
            await self.main_database.commit()
        except ConflictException, NotFoundException:
            await self.main_database.rollback()
            raise
        except IntegrityError as exc:
            await self.main_database.rollback()
            logger.warning("Cart item insert conflicted with a database constraint")
            raise ConflictException("Cart item could not be added") from exc
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to add item to cart")
            raise InternalServerException("Failed to add item to cart") from exc
        await self._record_event(
            session_token,
            person.person_id,
            "cart_add",
            "/cart",
            variant_id=item.variant_id,
            product_id=variant.product_id,
            metadata={"quantity": payload.quantity},
        )
        logger.info(
            "Cart item added",
            extra={"person_id": person.person_id, "variant_id": item.variant_id},
        )
        return CartItemEnvelope(cart_item=CartItemResponse.model_validate(item))

    async def cart_item_patch(
        self,
        raw_token: str,
        cart_item_id: int,
        payload: UpdateCartItemRequest,
        session_token: UUID | None = None,
    ) -> CartItemEnvelope:
        """Set the quantity of an owned cart item, respecting current stock."""
        person = await self._get_authenticated_person(raw_token)
        try:
            existing = await get_cart_item(
                self.main_database, person.person_id, cart_item_id
            )
            if existing is None:
                raise NotFoundException("Cart item not found")
            updated = await update_cart_item_quantity(
                self.main_database,
                person.person_id,
                cart_item_id,
                payload.quantity,
            )
            if updated is None:
                raise ConflictException("Requested quantity exceeds available stock")
            await self.main_database.commit()
        except ConflictException, NotFoundException:
            await self.main_database.rollback()
            raise
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to update cart item")
            raise InternalServerException("Failed to update cart item") from exc
        await self._record_event(
            session_token,
            person.person_id,
            "cart_update",
            "/cart",
            variant_id=existing.variant_id,
            metadata={"quantity": payload.quantity},
        )
        logger.info(
            "Cart item quantity updated",
            extra={"person_id": person.person_id, "cart_item_id": cart_item_id},
        )
        return CartItemEnvelope(cart_item=CartItemResponse.model_validate(updated))

    async def cart_item_delete(
        self,
        raw_token: str,
        cart_item_id: int,
        session_token: UUID | None = None,
    ) -> MessageResponse:
        """Remove an item from the authenticated customer's cart."""
        person = await self._get_authenticated_person(raw_token)
        try:
            existing = await get_cart_item(
                self.main_database, person.person_id, cart_item_id
            )
            if existing is None:
                raise NotFoundException("Cart item not found")
            deleted = await delete_cart_item(
                self.main_database, person.person_id, cart_item_id
            )
            if not deleted:
                raise NotFoundException("Cart item not found")
            await self.main_database.commit()
        except NotFoundException:
            await self.main_database.rollback()
            raise
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to delete cart item")
            raise InternalServerException("Failed to delete cart item") from exc
        await self._record_event(
            session_token,
            person.person_id,
            "cart_remove",
            "/cart",
            variant_id=existing.variant_id,
        )
        logger.info(
            "Cart item removed",
            extra={"person_id": person.person_id, "cart_item_id": cart_item_id},
        )
        return MessageResponse(message="Item removed from cart")

    async def wishlist_get(self, raw_token: str) -> WishlistResponse:
        """Return wishlist contents and current stock availability."""
        person = await self._get_authenticated_person(raw_token)
        try:
            result = await get_wishlist_details(self.main_database, person.person_id)
            if result is None:
                raise NotFoundException("Wishlist not found")
            wishlist, rows = result
            items = [
                WishlistItemDetailResponse(
                    wishlist_item_id=item.wishlist_item_id,
                    variant_id=variant.variant_id,
                    product_id=product.product_id,
                    product_name=product.name,
                    primary_image_url=image.image_url if image else None,
                    color=variant.color,
                    size=variant.size,
                    base_price=variant.base_price,
                    discount_price=variant.discount_price,
                    in_stock=(
                        variant.stock > 0 and variant.is_active and product.is_active
                    ),
                    added_at=item.added_at,
                )
                for item, variant, product, image in rows
            ]
            return WishlistResponse(wishlist_id=wishlist.wishlist_id, items=items)
        except NotFoundException:
            raise
        except Exception as exc:
            logger.exception("Failed to retrieve wishlist")
            raise InternalServerException("Failed to retrieve wishlist") from exc

    async def wishlist_item_post(
        self,
        raw_token: str,
        payload: AddWishlistItemRequest,
        session_token: UUID | None = None,
    ) -> WishlistItemEnvelope:
        """Add an existing product variant to the authenticated wishlist."""
        person = await self._get_authenticated_person(raw_token)
        try:
            if (
                await get_wishlist_by_person(self.main_database, person.person_id)
                is None
            ):
                raise NotFoundException("Wishlist not found")
            variant = await self.main_database.get(ProductVariant, payload.variant_id)
            if variant is None:
                raise NotFoundException("Product variant not found")
            item = await add_wishlist_item(
                self.main_database, person.person_id, payload.variant_id
            )
            if item is None:
                raise NotFoundException("Wishlist or product variant not found")
            await self.main_database.commit()
        except NotFoundException:
            await self.main_database.rollback()
            raise
        except DuplicateWishlistItemError as exc:
            await self.main_database.rollback()
            raise ConflictException("Variant is already in the wishlist") from exc
        except IntegrityError as exc:
            await self.main_database.rollback()
            raise ConflictException("Variant is already in the wishlist") from exc
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to add item to wishlist")
            raise InternalServerException("Failed to add item to wishlist") from exc
        await self._record_event(
            session_token,
            person.person_id,
            "wishlist_add",
            "/wishlist",
            variant_id=payload.variant_id,
            product_id=variant.product_id,
        )
        logger.info(
            "Wishlist item added",
            extra={"person_id": person.person_id, "variant_id": payload.variant_id},
        )
        return WishlistItemEnvelope(
            wishlist_item=WishlistItemResponse.model_validate(item)
        )

    async def wishlist_item_delete(
        self,
        raw_token: str,
        wishlist_item_id: int,
        session_token: UUID | None = None,
    ) -> MessageResponse:
        """Remove an item from the authenticated customer's wishlist."""
        person = await self._get_authenticated_person(raw_token)
        try:
            deleted = await delete_wishlist_item(
                self.main_database, person.person_id, wishlist_item_id
            )
            if not deleted:
                raise NotFoundException("Wishlist item not found")
            await self.main_database.commit()
        except NotFoundException:
            await self.main_database.rollback()
            raise
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to delete wishlist item")
            raise InternalServerException("Failed to delete wishlist item") from exc
        await self._record_event(
            session_token,
            person.person_id,
            "wishlist_remove",
            "/wishlist",
            metadata={"wishlist_item_id": wishlist_item_id},
        )
        logger.info(
            "Wishlist item removed",
            extra={"person_id": person.person_id, "wishlist_item_id": wishlist_item_id},
        )
        return MessageResponse(message="Item removed from wishlist")

    async def _record_event(
        self,
        session_token: UUID | None,
        person_id: int,
        event_type: str,
        page_url: str,
        *,
        variant_id: int | None = None,
        product_id: int | None = None,
        metadata: dict[str, object] | None = None,
    ) -> None:
        """Persist shopping telemetry best-effort for an owned active session."""
        if session_token is None:
            return
        try:
            telemetry_session = await get_session_by_token(
                self.telemetry_database, session_token
            )
            if telemetry_session is None or telemetry_session.person_id not in (
                None,
                person_id,
            ):
                await self.telemetry_database.rollback()
                return
            if telemetry_session.person_id is None:
                linked = await link_session_person(
                    self.telemetry_database, telemetry_session.session_id, person_id
                )
                if linked is None:
                    await self.telemetry_database.rollback()
                    return
            event_time = datetime.now(UTC).replace(tzinfo=None)
            await create_events(
                self.telemetry_database,
                [
                    Event(
                        session_id=telemetry_session.session_id,
                        person_id=person_id,
                        event_type=event_type,
                        page_url=page_url,
                        variant_id=variant_id,
                        product_id=product_id,
                        metadata_json=json.dumps(
                            metadata, ensure_ascii=False, default=str
                        )
                        if metadata is not None
                        else None,
                        occurred_at=event_time,
                    )
                ],
            )
            await update_session_last_seen(
                self.telemetry_database, telemetry_session.session_id, event_time
            )
            await self.telemetry_database.commit()
            logger.debug(
                "Shopping telemetry recorded", extra={"event_type": event_type}
            )
        except Exception:
            await self.telemetry_database.rollback()
            logger.exception("Failed to record shopping telemetry")

    async def _get_authenticated_person(self, raw_token: str) -> Person:
        """Resolve an unexpired bearer token to its active account."""
        try:
            token_person = await get_valid_token_by_hash(
                self.main_database, self.jwt.hash_token(raw_token)
            )
        except Exception as exc:
            logger.exception("Failed to validate shopping access token")
            raise InternalServerException("Failed to validate access token") from exc
        if token_person is None:
            raise UnauthorizedException("Invalid token")
        return token_person[1]
