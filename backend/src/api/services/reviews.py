"""Review listing, submission, moderation, and deletion workflows."""

import json
import logging
from datetime import UTC, datetime
from math import ceil
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ...database.models.main.main_model import (
    Comment,
    Order,
    OrderItem,
    Person,
    ProductVariant,
)
from ...database.models.telemetry.telemetry_model import Event
from ...database.repositories.main.comment_repository import (
    create_comment,
    delete_comment,
    get_comment_by_id,
    list_comments,
    update_comment,
)
from ...database.repositories.main.person_repository import get_valid_token_by_hash
from ...database.repositories.telemetry.session_repository import (
    create_events,
    get_session_by_token,
    link_session_person,
    update_session_last_seen,
)
from ...schemas.comment import (
    CommentDetailResponse,
    CommentListItemResponse,
    CommentListQuery,
    CommentListResponse,
    CommentResponse,
    CreateCommentRequest,
    UpdateCommentRequest,
)
from ...schemas.common import PaginationResponse
from ...utils.exceptions.exceptions import (
    ConflictException,
    ForbiddenException,
    InternalServerException,
    NotFoundException,
    UnauthorizedException,
)
from ...utils.security.jwt import JWTTokenProvider

logger = logging.getLogger(__name__)


class ReviewsService:
    """Apply review access rules and delegate persistence to repositories."""

    def __init__(
        self,
        main_database: AsyncSession,
        telemetry_database: AsyncSession,
        jwt: JWTTokenProvider,
    ) -> None:
        self.main_database = main_database
        self.telemetry_database = telemetry_database
        self.jwt = jwt

    async def list(
        self,
        query: CommentListQuery,
        raw_token: str | None = None,
        session_token: UUID | None = None,
    ) -> CommentListResponse:
        """List approved public reviews or admin-selected moderation queues."""
        person = await self._get_person(raw_token) if raw_token else None
        if query.status != "Approved" and (person is None or person.role != "Admin"):
            raise ForbiddenException("Admin role required to view unapproved reviews")
        try:
            rows, total = await list_comments(
                self.main_database,
                product_id=query.product_id,
                variant_id=query.variant_id,
                status=query.status,
                page=query.page,
                limit=query.limit,
            )
            items = [
                CommentListItemResponse(
                    comment_id=comment.comment_id,
                    person_id=comment.person_id,
                    author_name=f"{author.first_name} {author.last_name[:1]}.",
                    variant_id=comment.variant_id,
                    variant_color=variant.color,
                    variant_size=variant.size,
                    verified_purchase=verified,
                    rating=comment.rating,
                    text=comment.text,
                    status=comment.status,  # ty: ignore
                    created_at=comment.created_at,
                    updated_at=comment.updated_at,
                )
                for comment, author, variant, verified in rows
            ]
            response = CommentListResponse(
                items=items,
                pagination=PaginationResponse(
                    page=query.page,
                    limit=query.limit,
                    total_items=total,
                    total_pages=ceil(total / query.limit) if total else 0,
                ),
            )
            await self._record_review_read(
                session_token,
                person.person_id if person is not None else None,
                query.product_id,
                query.variant_id,
                query.status,
            )
            return response
        except ForbiddenException:
            raise
        except Exception as exc:
            logger.exception("Failed to list reviews")
            raise InternalServerException("Failed to list reviews") from exc

    async def create(
        self, raw_token: str, payload: CreateCommentRequest
    ) -> CommentDetailResponse:
        """Submit a new review for moderation."""
        person = await self._get_person(raw_token)
        try:
            variant_exists = await self.main_database.scalar(
                select(ProductVariant.variant_id).where(
                    ProductVariant.variant_id == payload.variant_id
                )
            )
            if variant_exists is None:
                raise NotFoundException("Product variant not found")
            order_item_id = payload.order_item_id
            if order_item_id is None:
                order_item = await self.main_database.scalar(
                    select(OrderItem)
                    .join(Order, Order.order_id == OrderItem.order_id)
                    .where(
                        OrderItem.variant_id == payload.variant_id,
                        Order.person_id == person.person_id,
                        Order.status == "Delivered",
                    )
                    .order_by(Order.created_at.desc(), OrderItem.order_item_id.desc())
                    .limit(1)
                )
                if order_item is None:
                    raise ConflictException(
                        "A delivered purchase is required to review this product."
                    )
                order_item_id = order_item.order_item_id
            else:
                order_item = await self.main_database.scalar(
                    select(OrderItem)
                    .join(Order, Order.order_id == OrderItem.order_id)
                    .where(OrderItem.order_item_id == order_item_id)
                )
                if order_item is None:
                    raise NotFoundException("Order item not found")
                if (
                    order_item.variant_id != payload.variant_id
                    or (
                        await self.main_database.scalar(
                            select(Order.order_id).where(
                                Order.order_id == order_item.order_id,
                                Order.person_id == person.person_id,
                                Order.status == "Delivered",
                            )
                        )
                    )
                    is None
                ):
                    raise ConflictException(
                        "Review must reference your delivered purchase"
                    )
            comment = await create_comment(
                self.main_database,
                Comment(
                    person_id=person.person_id,
                    variant_id=payload.variant_id,
                    order_item_id=order_item_id,
                    rating=payload.rating,
                    text=payload.text,
                    status="Pending",
                ),
            )
            await self.main_database.commit()
            logger.info(
                "Review submitted",
                extra={"comment_id": comment.comment_id, "person_id": person.person_id},
            )
            return CommentDetailResponse(
                comment=CommentResponse.model_validate(comment)
            )
        except ConflictException, NotFoundException:
            await self.main_database.rollback()
            raise
        except IntegrityError as exc:
            await self.main_database.rollback()
            logger.info("Review submission conflicted with an existing review")
            raise ConflictException(
                "Review already exists or purchase is not eligible"
            ) from exc
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception("Failed to submit review")
            raise InternalServerException("Failed to submit review") from exc

    async def update(
        self, raw_token: str, comment_id: int, payload: UpdateCommentRequest
    ) -> CommentDetailResponse:
        """Edit an author's review or update its moderation status as admin."""
        person = await self._get_person(raw_token)
        is_admin = person.role == "Admin"
        fields = payload.model_dump(exclude_unset=True)
        if is_admin:
            if set(fields) != {"status"} or fields["status"] is None:
                raise ConflictException("Admins must provide a review status")
        elif "status" in fields:
            raise ForbiddenException("Only admins may moderate reviews")

        try:
            comment = await get_comment_by_id(self.main_database, comment_id)
            if comment is None:
                raise NotFoundException("Review not found")
            if not is_admin and comment.person_id != person.person_id:
                raise ForbiddenException("Review does not belong to this account")
            updated = await update_comment(
                self.main_database,
                comment_id,
                person.person_id,
                is_admin,
                fields,
            )
            if updated is None:
                raise ConflictException("Review could not be updated")
            await self.main_database.commit()
            logger.info(
                "Review updated",
                extra={"comment_id": comment_id, "moderated": is_admin},
            )
            return CommentDetailResponse(
                comment=CommentResponse.model_validate(updated)
            )
        except ConflictException, ForbiddenException, NotFoundException:
            await self.main_database.rollback()
            raise
        except IntegrityError as exc:
            await self.main_database.rollback()
            raise ConflictException(
                "Review update conflicts with existing data"
            ) from exc
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception(
                "Failed to update review", extra={"comment_id": comment_id}
            )
            raise InternalServerException("Failed to update review") from exc

    async def delete(self, raw_token: str, comment_id: int) -> None:
        """Delete a review owned by the caller or selected by an admin."""
        person = await self._get_person(raw_token)
        is_admin = person.role == "Admin"
        try:
            comment = await get_comment_by_id(self.main_database, comment_id)
            if comment is None:
                raise NotFoundException("Review not found")
            if not is_admin and comment.person_id != person.person_id:
                raise ForbiddenException("Review does not belong to this account")
            deleted = await delete_comment(
                self.main_database, comment_id, person.person_id, is_admin
            )
            if not deleted:
                raise NotFoundException("Review not found")
            await self.main_database.commit()
            logger.info("Review deleted", extra={"comment_id": comment_id})
        except ForbiddenException, NotFoundException:
            await self.main_database.rollback()
            raise
        except Exception as exc:
            await self.main_database.rollback()
            logger.exception(
                "Failed to delete review", extra={"comment_id": comment_id}
            )
            raise InternalServerException("Failed to delete review") from exc

    async def _record_review_read(
        self,
        session_token: UUID | None,
        person_id: int | None,
        product_id: int | None,
        variant_id: int | None,
        status: str,
    ) -> None:
        """Persist a review-read event for an active, correctly owned session."""
        if session_token is None:
            return
        try:
            session = await get_session_by_token(self.telemetry_database, session_token)
            if session is None or (
                session.person_id is not None
                and (person_id is None or session.person_id != person_id)
            ):
                await self.telemetry_database.rollback()
                return
            if (
                person_id is not None
                and session.person_id is None
                and (
                    await link_session_person(
                        self.telemetry_database, session.session_id, person_id
                    )
                    is None
                )
            ):
                await self.telemetry_database.rollback()
                return
            event_time = datetime.now(UTC).replace(tzinfo=None)
            await create_events(
                self.telemetry_database,
                [
                    Event(
                        session_id=session.session_id,
                        person_id=person_id or session.person_id,
                        event_type="review_read",
                        page_url=(
                            f"/products/{product_id}/reviews"
                            if product_id is not None
                            else "/comments"
                        ),
                        product_id=product_id,
                        variant_id=variant_id,
                        metadata_json=json.dumps({"status": status}),
                        occurred_at=event_time,
                    )
                ],
            )
            await update_session_last_seen(
                self.telemetry_database, session.session_id, event_time
            )
            await self.telemetry_database.commit()
            logger.debug("Review-read telemetry recorded")
        except Exception:
            await self.telemetry_database.rollback()
            logger.exception("Failed to record review-read telemetry")

    async def _get_person(self, raw_token: str) -> Person:
        try:
            token_person = await get_valid_token_by_hash(
                self.main_database, self.jwt.hash_token(raw_token)
            )
        except Exception as exc:
            logger.exception("Failed to validate review access token")
            raise InternalServerException("Failed to validate access token") from exc
        if token_person is None:
            raise UnauthorizedException("Invalid token")
        return token_person[1]
