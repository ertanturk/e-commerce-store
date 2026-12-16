"""Coupon validation and administrator coupon management."""

import logging
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from math import ceil
from typing import cast

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ...database.models.main.main_model import Coupon, Person
from ...database.repositories.main.cart_repository import get_cart_details
from ...database.repositories.main.coupon_repository import (
    create_coupon,
    get_coupon_by_code,
    get_coupon_by_id,
    get_coupon_usage_counts,
    list_coupons,
    update_coupon,
    validate_coupon_for_cart,
)
from ...database.repositories.main.person_repository import get_valid_token_by_hash
from ...schemas.common import DiscountType, PaginationResponse
from ...schemas.coupon import (
    CouponDetailResponse,
    CouponListItemResponse,
    CouponListQuery,
    CouponListResponse,
    CouponResponse,
    CreateCouponRequest,
    UpdateCouponRequest,
    ValidateCouponRequest,
    ValidateCouponResponse,
)
from ...utils.exceptions.exceptions import (
    ConflictException,
    ForbiddenException,
    InternalServerException,
    NotFoundException,
    UnauthorizedException,
)
from ...utils.security.jwt import JWTTokenProvider

logger = logging.getLogger(__name__)
_MONEY_QUANTUM = Decimal("0.01")


class PromotionsService:
    """Validate coupons against carts and manage coupon definitions.

    Args:
        main_database: Request-scoped session for shopping and coupon data.
        jwt: Provider used to validate bearer tokens.
    """

    def __init__(
        self,
        main_database: AsyncSession,
        jwt: JWTTokenProvider,
    ) -> None:
        self.main_database = main_database
        self.jwt = jwt

    async def coupon_validate(
        self,
        raw_token: str,
        payload: ValidateCouponRequest,
    ) -> ValidateCouponResponse:
        """Preview coupon eligibility and discount without redeeming the coupon."""
        person = await self._get_authenticated_person(raw_token)
        try:
            coupon = await get_coupon_by_code(self.main_database, payload.code)
            if coupon is None:
                raise NotFoundException("Coupon code not found")
            cart_details = await get_cart_details(self.main_database, person.person_id)
            if cart_details is None:
                raise NotFoundException("Cart not found")
            _, rows = cart_details
            items_total = sum(
                (
                    Decimal(variant.discount_price or variant.base_price)
                    * item.quantity
                    for item, variant, product, _image in rows
                    if variant is not None and product is not None
                ),
                Decimal("0.00"),
            )
            if items_total <= 0:
                raise ConflictException("Coupon cannot be applied to an empty cart")
            validated = await validate_coupon_for_cart(
                self.main_database,
                person.person_id,
                payload.code,
                items_total,
            )
            if validated is None:
                raise ConflictException("Coupon is not valid for the current cart")
            coupon, discount, _final_total = validated
            rounded_discount = discount.quantize(_MONEY_QUANTUM, rounding=ROUND_HALF_UP)
            final_total = max(items_total - rounded_discount, Decimal("0.00"))
            response = ValidateCouponResponse(
                valid=True,
                code=coupon.code,
                discount_type=cast(DiscountType, coupon.discount_type),
                discount_value=coupon.discount_value,
                estimated_discount=rounded_discount,
                final_items_total=final_total.quantize(
                    _MONEY_QUANTUM, rounding=ROUND_HALF_UP
                ),
            )

            logger.info("Coupon validated", extra={"person_id": person.person_id})
            return response
        except ConflictException, NotFoundException:
            await self.main_database.rollback()
            raise
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to validate coupon")
            raise InternalServerException("Failed to validate coupon") from exc

    async def coupons_get(
        self, raw_token: str, query: CouponListQuery
    ) -> CouponListResponse:
        """List coupons with usage counts and pagination for administrators."""
        await self._get_admin_person(raw_token)
        try:
            rows, total = await list_coupons(
                self.main_database,
                is_active=query.is_active,
                page=query.page,
                limit=query.limit,
            )
            items = [
                CouponListItemResponse.model_validate(
                    {
                        **CouponResponse.model_validate(coupon).model_dump(),
                        "times_used": usage_count,
                    }
                )
                for coupon, usage_count in rows
            ]
            pages = ceil(total / query.limit) if total else 0
            return CouponListResponse(
                items=items,
                pagination=PaginationResponse(
                    page=query.page,
                    limit=query.limit,
                    total_items=total,
                    total_pages=pages,
                ),
            )
        except Exception as exc:
            logger.exception("Failed to list coupons")
            raise InternalServerException("Failed to list coupons") from exc

    async def coupons_post(
        self, raw_token: str, payload: CreateCouponRequest
    ) -> CouponDetailResponse:
        """Create an administrator-defined coupon."""
        await self._get_admin_person(raw_token)
        try:
            if await get_coupon_by_code(self.main_database, payload.code) is not None:
                raise ConflictException("Coupon code is already in use")
            coupon_data = payload.model_dump()
            coupon_data["valid_from"] = self._utc_naive(coupon_data["valid_from"])
            coupon_data["valid_until"] = self._utc_naive(coupon_data["valid_until"])
            coupon = Coupon(**coupon_data)
            await create_coupon(self.main_database, coupon)
            await self.main_database.refresh(coupon)
            await self.main_database.commit()
        except ConflictException:
            await self.main_database.rollback()
            raise
        except IntegrityError as exc:
            await self.main_database.rollback()
            logger.warning("Coupon creation violated a uniqueness or check constraint")
            raise ConflictException("Coupon code or constraints are invalid") from exc
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to create coupon")
            raise InternalServerException("Failed to create coupon") from exc
        logger.info("Promotion coupon created")
        return CouponDetailResponse(coupon=CouponResponse.model_validate(coupon))

    async def coupons_patch(
        self,
        raw_token: str,
        coupon_id: int,
        payload: UpdateCouponRequest,
    ) -> CouponDetailResponse:
        """Update a coupon while enforcing merged bounds and code immutability."""
        admin = await self._get_admin_person(raw_token)
        try:
            coupon = await get_coupon_by_id(self.main_database, coupon_id)
            if coupon is None:
                raise NotFoundException("Coupon not found")
            changes = payload.model_dump(exclude_unset=True)
            required_fields = {
                "code",
                "name",
                "discount_type",
                "discount_value",
                "min_order_amount",
                "usage_limit_per_person",
                "valid_from",
                "valid_until",
                "is_active",
            }
            for field in required_fields:
                if field in changes and changes[field] is None:
                    raise ConflictException(f"{field} cannot be null")

            new_code = changes.get("code")
            if isinstance(new_code, str) and new_code != coupon.code:
                total_usage, _ = await get_coupon_usage_counts(
                    self.main_database, coupon_id, admin.person_id
                )
                if total_usage > 0:
                    raise ConflictException(
                        "Coupon code cannot change after redemption"
                    )
                existing = await get_coupon_by_code(self.main_database, new_code)
                if existing is not None and existing.coupon_id != coupon_id:
                    raise ConflictException("Coupon code is already in use")

            merged_type = changes.get("discount_type", coupon.discount_type)
            merged_value = changes.get("discount_value", coupon.discount_value)
            if merged_type == "Percentage" and merged_value > 100:
                raise ConflictException("Percentage discount cannot exceed 100")
            valid_from = self._utc_naive(changes.get("valid_from", coupon.valid_from))
            valid_until = self._utc_naive(
                changes.get("valid_until", coupon.valid_until)
            )
            if valid_until <= valid_from:
                raise ConflictException("valid_until must be later than valid_from")
            for field in ("valid_from", "valid_until"):
                if field in changes:
                    changes[field] = self._utc_naive(changes[field])

            updated = await update_coupon(self.main_database, coupon_id, changes)
            if updated is None:
                raise NotFoundException("Coupon not found")
            await self.main_database.refresh(updated)
            await self.main_database.commit()
        except ConflictException, NotFoundException:
            await self.main_database.rollback()
            raise
        except IntegrityError as exc:
            await self.main_database.rollback()
            logger.warning("Coupon update violated a uniqueness or database constraint")
            raise ConflictException(
                "Coupon update conflicts with usage or coupon rules"
            ) from exc
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to update coupon")
            raise InternalServerException("Failed to update coupon") from exc
        logger.info("Promotion coupon updated")
        return CouponDetailResponse(coupon=CouponResponse.model_validate(updated))

    async def _get_authenticated_person(self, raw_token: str) -> Person:
        """Resolve a valid bearer token to an active person."""
        try:
            token_person = await get_valid_token_by_hash(
                self.main_database, self.jwt.hash_token(raw_token)
            )
        except Exception as exc:
            logger.exception("Failed to validate promotion access token")
            raise InternalServerException("Failed to validate access token") from exc
        if token_person is None:
            raise UnauthorizedException("Invalid token")
        return token_person[1]

    async def _get_admin_person(self, raw_token: str) -> Person:
        """Require an active administrator bearer token."""
        person = await self._get_authenticated_person(raw_token)
        if person.role != "Admin":
            raise ForbiddenException("Admin role required")
        return person

    @staticmethod
    def _utc_naive(value: datetime) -> datetime:
        """Normalize date values for SQL Server DATETIME2 columns."""
        if value.tzinfo is not None:
            return value.astimezone(UTC).replace(tzinfo=None)
        return value
