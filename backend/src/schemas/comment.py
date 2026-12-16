from typing import Self

from pydantic import BaseModel, Field, field_validator, model_validator

from src.schemas.common import CommentStatus, ORMModel, PaginationResponse, UTCDatetime


def _require_non_blank(value: str | None) -> str | None:
    if value is not None and not value.strip():
        raise ValueError("text must contain non-whitespace characters")
    return value


class CommentListQuery(BaseModel):
    product_id: int | None = None
    variant_id: int | None = None
    status: CommentStatus = "Approved"
    page: int = Field(default=1, ge=1)
    limit: int = Field(default=20, ge=1, le=100)


class CommentListItemResponse(ORMModel):
    comment_id: int
    person_id: int
    author_name: str
    variant_id: int
    variant_color: str | None
    variant_size: str | None
    verified_purchase: bool
    rating: int
    text: str | None
    status: CommentStatus
    created_at: UTCDatetime
    updated_at: UTCDatetime | None


class CommentListResponse(BaseModel):
    items: list[CommentListItemResponse]
    pagination: PaginationResponse


class CreateCommentRequest(BaseModel):
    variant_id: int
    order_item_id: int | None = None
    rating: int = Field(ge=1, le=5)
    text: str | None = None

    _check_text = field_validator("text")(_require_non_blank)


class CommentResponse(ORMModel):
    comment_id: int
    person_id: int
    variant_id: int
    order_item_id: int | None
    rating: int
    text: str | None
    status: CommentStatus
    created_at: UTCDatetime
    updated_at: UTCDatetime | None


class CommentDetailResponse(BaseModel):
    comment: CommentResponse


class UpdateCommentRequest(BaseModel):
    rating: int | None = Field(default=None, ge=1, le=5)
    text: str | None = None
    status: CommentStatus | None = None

    _check_text = field_validator("text")(_require_non_blank)

    @model_validator(mode="after")
    def _at_least_one_field(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("at least one field must be provided")
        return self
