from decimal import Decimal
from typing import Self

from pydantic import BaseModel, Field, field_validator, model_validator

from src.schemas.common import (
    DiscountType,
    Money,
    ORMModel,
    PaginationResponse,
    UTCDatetime,
)


class ValidateCouponRequest(BaseModel):
    code: str = Field(min_length=1, max_length=50)

    @field_validator("code")
    @classmethod
    def _normalize_code(cls, value: str) -> str:
        return value.upper()


class ValidateCouponResponse(BaseModel):
    valid: bool
    code: str
    discount_type: DiscountType
    discount_value: Money
    estimated_discount: Money
    final_items_total: Money


class CouponListQuery(BaseModel):
    is_active: bool | None = None
    page: int = Field(default=1, ge=1)
    limit: int = Field(default=20, ge=1, le=100)


class CouponListItemResponse(ORMModel):
    coupon_id: int
    code: str
    name: str
    description: str | None
    discount_type: DiscountType
    discount_value: Money
    max_discount: Money | None
    min_order_amount: Money
    usage_limit_total: int | None
    usage_limit_per_person: int
    valid_from: UTCDatetime
    valid_until: UTCDatetime
    is_active: bool
    times_used: int


class CouponListResponse(BaseModel):
    items: list[CouponListItemResponse]
    pagination: PaginationResponse


class CouponResponse(ORMModel):
    coupon_id: int
    code: str
    name: str
    description: str | None
    discount_type: DiscountType
    discount_value: Money
    max_discount: Money | None
    min_order_amount: Money
    usage_limit_total: int | None
    usage_limit_per_person: int
    valid_from: UTCDatetime
    valid_until: UTCDatetime
    is_active: bool
    created_at: UTCDatetime
    updated_at: UTCDatetime | None


class CouponDetailResponse(BaseModel):
    coupon: CouponResponse


class CreateCouponRequest(BaseModel):
    code: str = Field(min_length=1, max_length=50)
    name: str = Field(min_length=1, max_length=150)
    description: str | None = None
    discount_type: DiscountType
    discount_value: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    max_discount: Decimal | None = Field(
        default=None, gt=0, max_digits=12, decimal_places=2
    )
    min_order_amount: Decimal = Field(
        default=Decimal(0), ge=0, max_digits=12, decimal_places=2
    )
    usage_limit_total: int | None = Field(default=None, ge=1)
    usage_limit_per_person: int = Field(default=1, ge=1)
    valid_from: UTCDatetime
    valid_until: UTCDatetime

    @field_validator("code")
    @classmethod
    def _normalize_code(cls, value: str) -> str:
        return value.upper()

    @model_validator(mode="after")
    def _check_bounds(self) -> Self:
        if self.discount_type == "Percentage" and self.discount_value > 100:
            raise ValueError("Percentage discount_value must be <= 100")
        if self.valid_until <= self.valid_from:
            raise ValueError("valid_until must be greater than valid_from")
        return self


class UpdateCouponRequest(BaseModel):
    code: str | None = Field(default=None, min_length=1, max_length=50)
    name: str | None = Field(default=None, min_length=1, max_length=150)
    description: str | None = None
    discount_type: DiscountType | None = None
    discount_value: Decimal | None = Field(
        default=None, gt=0, max_digits=12, decimal_places=2
    )
    max_discount: Decimal | None = Field(
        default=None, gt=0, max_digits=12, decimal_places=2
    )
    min_order_amount: Decimal | None = Field(
        default=None, ge=0, max_digits=12, decimal_places=2
    )
    usage_limit_total: int | None = Field(default=None, ge=1)
    usage_limit_per_person: int | None = Field(default=None, ge=1)
    valid_from: UTCDatetime | None = None
    valid_until: UTCDatetime | None = None
    is_active: bool | None = None

    @field_validator("code")
    @classmethod
    def _normalize_code(cls, value: str | None) -> str | None:
        return value.upper() if value is not None else None

    @model_validator(mode="after")
    def _check_bounds(self) -> Self:
        if (
            self.discount_type == "Percentage"
            and self.discount_value is not None
            and self.discount_value > 100
        ):
            raise ValueError("Percentage discount_value must be <= 100")
        if (
            self.valid_from is not None
            and self.valid_until is not None
            and self.valid_until <= self.valid_from
        ):
            raise ValueError("valid_until must be greater than valid_from")
        return self
