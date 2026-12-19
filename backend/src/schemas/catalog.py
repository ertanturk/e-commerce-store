from decimal import Decimal
from typing import Literal, Self

from pydantic import BaseModel, Field, model_validator

from src.schemas.common import Money, ORMModel, PaginationResponse, UTCDatetime


class CategoryTreeResponse(ORMModel):
    category_id: int
    parent_id: int | None
    name: str
    slug: str
    description: str | None
    is_active: bool
    children: list[CategoryTreeResponse] = []  # noqa: RUF012


class CategoryListResponse(BaseModel):
    categories: list[CategoryTreeResponse]


class CategoryListQuery(BaseModel):
    include_inactive: bool = False
    parent_id: int | None = None


class CategoryResponse(ORMModel):
    category_id: int
    parent_id: int | None
    name: str
    slug: str
    description: str | None
    is_active: bool
    created_at: UTCDatetime
    updated_at: UTCDatetime | None


class CategoryDetailResponse(BaseModel):
    category: CategoryResponse


class CreateCategoryRequest(BaseModel):
    parent_id: int | None = None
    name: str = Field(min_length=1, max_length=150)
    slug: str = Field(min_length=1, max_length=180)
    description: str | None = None
    is_active: bool = True


class UpdateCategoryRequest(BaseModel):
    parent_id: int | None = None
    name: str | None = Field(default=None, min_length=1, max_length=150)
    slug: str | None = Field(default=None, min_length=1, max_length=180)
    description: str | None = None
    is_active: bool | None = None


class ProductListQuery(BaseModel):
    category_id: int | None = None
    search: str | None = None
    min_price: Decimal | None = Field(default=None, ge=0)
    max_price: Decimal | None = Field(default=None, ge=0)
    in_stock: bool | None = None
    include_inactive: bool = False
    sort: Literal["newest", "price_asc", "price_desc"] = "newest"
    page: int = Field(default=1, ge=1)
    limit: int = Field(default=20, ge=1, le=100)


class ProductListItemResponse(ORMModel):
    product_id: int
    category_id: int
    name: str
    slug: str
    is_active: bool
    starting_price: Money
    base_price: Money
    primary_image_url: str | None
    average_rating: float | None
    review_count: int
    created_at: UTCDatetime


class ProductListResponse(BaseModel):
    items: list[ProductListItemResponse]
    pagination: PaginationResponse


class ProductResponse(ORMModel):
    product_id: int
    category_id: int
    name: str
    slug: str
    description: str | None
    is_active: bool
    created_at: UTCDatetime
    updated_at: UTCDatetime | None


class ProductWithRatingResponse(ProductResponse):
    average_rating: float | None
    review_count: int


class VariantSummaryResponse(ORMModel):
    variant_id: int
    product_id: int
    color: str | None
    size: str | None
    base_price: Money
    discount_price: Money | None
    kdv_rate: Money
    sku: str
    stock: int
    is_active: bool


class VariantResponse(VariantSummaryResponse):
    created_at: UTCDatetime
    updated_at: UTCDatetime | None


class ImageSummaryResponse(ORMModel):
    image_id: int
    product_id: int
    variant_id: int | None
    image_url: str
    alt_text: str | None
    display_order: int
    is_primary: bool


class ImageResponse(ImageSummaryResponse):
    created_at: UTCDatetime


class ProductDetailResponse(BaseModel):
    product: ProductWithRatingResponse
    variants: list[VariantSummaryResponse]
    images: list[ImageSummaryResponse]


class CreateVariantRequest(BaseModel):
    color: str | None = Field(default=None, max_length=50)
    size: str | None = Field(default=None, max_length=50)
    base_price: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    discount_price: Decimal | None = Field(
        default=None, gt=0, max_digits=12, decimal_places=2
    )
    kdv_rate: Decimal = Field(ge=0, max_digits=5, decimal_places=2)
    sku: str = Field(min_length=1, max_length=100)
    stock: int = Field(ge=0)
    is_active: bool = True

    @model_validator(mode="after")
    def _discount_below_base(self) -> Self:
        if self.discount_price is not None and self.discount_price >= self.base_price:
            raise ValueError("discount_price must be less than base_price")
        return self


class UpdateVariantRequest(BaseModel):
    color: str | None = Field(default=None, max_length=50)
    size: str | None = Field(default=None, max_length=50)
    base_price: Decimal | None = Field(
        default=None, gt=0, max_digits=12, decimal_places=2
    )
    discount_price: Decimal | None = Field(
        default=None, gt=0, max_digits=12, decimal_places=2
    )
    kdv_rate: Decimal | None = Field(default=None, ge=0, max_digits=5, decimal_places=2)
    sku: str | None = Field(default=None, min_length=1, max_length=100)
    stock: int | None = Field(default=None, ge=0)
    is_active: bool | None = None

    @model_validator(mode="after")
    def _discount_below_base(self) -> Self:
        if (
            self.discount_price is not None
            and self.base_price is not None
            and self.discount_price >= self.base_price
        ):
            raise ValueError("discount_price must be less than base_price")
        return self


class VariantDetailResponse(BaseModel):
    variant: VariantResponse


class CreateProductRequest(BaseModel):
    category_id: int
    name: str = Field(min_length=1, max_length=255)
    slug: str = Field(min_length=1, max_length=255)
    description: str | None = None
    is_active: bool = True
    variants: list[CreateVariantRequest] = Field(min_length=1)


class CreateProductResponse(BaseModel):
    product: ProductResponse
    variants: list[VariantSummaryResponse]


class UpdateProductRequest(BaseModel):
    category_id: int | None = None
    name: str | None = Field(default=None, min_length=1, max_length=255)
    slug: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None
    is_active: bool | None = None


class UpdateProductResponse(BaseModel):
    product: ProductResponse


class CreateImageRequest(BaseModel):
    variant_id: int | None = None
    image_url: str = Field(min_length=1, max_length=500)
    alt_text: str | None = Field(default=None, max_length=255)
    display_order: int = Field(default=0, ge=0)
    is_primary: bool = False


class ImageDetailResponse(BaseModel):
    image: ImageResponse
