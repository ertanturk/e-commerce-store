from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy import Column, DateTime, Integer, MetaData, String, Table, Text, text
from sqlalchemy.exc import IntegrityError

from src.api.dependencies import get_reviews_service
from src.api.services import reviews as reviews_module
from src.api.services.reviews import ReviewsService
from src.database.models.main.main_model import Comment
from src.database.repositories.main import comment_repository
from src.main import app
from src.schemas.comment import (
    CommentDetailResponse,
    CommentListQuery,
    CommentListResponse,
    CommentResponse,
    CreateCommentRequest,
    UpdateCommentRequest,
)
from src.schemas.common import PaginationResponse
from src.utils.exceptions.exceptions import (
    ConflictException,
    ForbiddenException,
    InternalServerException,
    NotFoundException,
    UnauthorizedException,
)


@pytest.fixture
def person() -> SimpleNamespace:
    return SimpleNamespace(
        person_id=17,
        role="Customer",
        first_name="Ada",
        last_name="Lovelace",
    )


@pytest.fixture
def service() -> ReviewsService:
    jwt = SimpleNamespace(hash_token=lambda token: f"hash:{token}")
    return ReviewsService(AsyncMock(), AsyncMock(), jwt)  # type: ignore[arg-type]


@pytest.fixture
def repo_mocks(monkeypatch: pytest.MonkeyPatch) -> dict[str, AsyncMock]:
    names = (
        "list_comments",
        "create_comment",
        "get_comment_by_id",
        "update_comment",
        "delete_comment",
        "get_valid_token_by_hash",
        "get_session_by_token",
        "link_session_person",
        "create_events",
        "update_session_last_seen",
    )
    mocks = {name: AsyncMock() for name in names}
    for name, mock in mocks.items():
        monkeypatch.setattr(reviews_module, name, mock)
    return mocks


@pytest.fixture
def install_reviews_service():
    previous = app.dependency_overrides.get(get_reviews_service)

    def install(service: object) -> None:
        async def override() -> object:
            return service

        app.dependency_overrides[get_reviews_service] = override

    yield install
    if previous is None:
        app.dependency_overrides.pop(get_reviews_service, None)
    else:
        app.dependency_overrides[get_reviews_service] = previous


def _comment(
    *,
    comment_id: int = 21,
    person_id: int = 17,
    variant_id: int = 8,
    status: str = "Pending",
    rating: int = 5,
    text: str | None = "Excellent",
) -> Comment:
    return Comment(
        comment_id=comment_id,
        person_id=person_id,
        variant_id=variant_id,
        order_item_id=None,
        rating=rating,
        text=text,
        status=status,
        created_at=datetime(2025, 1, 1),
        updated_at=None,
    )


def _list_response() -> CommentListResponse:
    return CommentListResponse(
        items=[],
        pagination=PaginationResponse(page=1, limit=20, total_items=0, total_pages=0),
    )


def _detail(comment: Comment | None = None) -> CommentDetailResponse:
    comment = comment or _comment()
    return CommentDetailResponse.model_validate({"comment": comment})


def _auth(repo_mocks: dict[str, AsyncMock], person: object) -> None:
    repo_mocks["get_valid_token_by_hash"].return_value = (object(), person)


# Service listing and moderation access


@pytest.mark.asyncio
async def test_list_returns_formatted_page_and_records_anonymous_read(
    service: ReviewsService,
    repo_mocks: dict[str, AsyncMock],
) -> None:
    comment = _comment(status="Approved")
    author = SimpleNamespace(first_name="Ada", last_name="Lovelace")
    variant = SimpleNamespace(color="Blue", size="M")
    repo_mocks["list_comments"].return_value = ([(comment, author, variant, True)], 3)

    response = await service.list(CommentListQuery(product_id=4, page=2, limit=2))

    assert response.pagination.model_dump() == {
        "page": 2,
        "limit": 2,
        "total_items": 3,
        "total_pages": 2,
    }
    assert response.items[0].author_name == "Ada L."
    assert response.items[0].verified_purchase is True
    assert response.items[0].variant_color == "Blue"
    repo_mocks["list_comments"].assert_awaited_once_with(
        service.main_database,
        product_id=4,
        variant_id=None,
        status="Approved",
        page=2,
        limit=2,
    )
    repo_mocks["get_session_by_token"].assert_not_awaited()


@pytest.mark.asyncio
async def test_list_rejects_unapproved_queue_without_admin(
    service: ReviewsService,
    repo_mocks: dict[str, AsyncMock],
) -> None:
    with pytest.raises(ForbiddenException):
        await service.list(CommentListQuery(status="Pending"))

    repo_mocks["list_comments"].assert_not_awaited()


@pytest.mark.asyncio
async def test_list_rejects_unapproved_queue_for_customer(
    service: ReviewsService,
    repo_mocks: dict[str, AsyncMock],
    person: SimpleNamespace,
) -> None:
    _auth(repo_mocks, person)

    with pytest.raises(ForbiddenException):
        await service.list(CommentListQuery(status="Rejected"), "valid")


@pytest.mark.asyncio
async def test_admin_can_list_moderation_queue(
    service: ReviewsService,
    repo_mocks: dict[str, AsyncMock],
    person: SimpleNamespace,
) -> None:
    person.role = "Admin"
    _auth(repo_mocks, person)
    repo_mocks["list_comments"].return_value = ([], 0)

    await service.list(CommentListQuery(status="Pending"), "admin-token")

    repo_mocks["list_comments"].assert_awaited_once()


@pytest.mark.asyncio
async def test_list_rejects_invalid_optional_bearer_token(
    service: ReviewsService,
    repo_mocks: dict[str, AsyncMock],
) -> None:
    repo_mocks["get_valid_token_by_hash"].return_value = None

    with pytest.raises(UnauthorizedException):
        await service.list(CommentListQuery(), "expired")


@pytest.mark.asyncio
async def test_list_repository_failure_becomes_internal_error(
    service: ReviewsService,
    repo_mocks: dict[str, AsyncMock],
) -> None:
    repo_mocks["list_comments"].side_effect = RuntimeError("database unavailable")

    with pytest.raises(InternalServerException, match="Failed to list reviews"):
        await service.list(CommentListQuery())


# Service review submission


@pytest.mark.asyncio
async def test_create_automatically_links_matching_delivered_purchase(
    service: ReviewsService,
    repo_mocks: dict[str, AsyncMock],
    person: SimpleNamespace,
) -> None:
    _auth(repo_mocks, person)
    order_item = SimpleNamespace(order_item_id=91, variant_id=8, order_id=12)
    service.main_database.scalar = AsyncMock(  # type: ignore[attr-defined]
        side_effect=[8, order_item]
    )

    async def create_record(_session: object, comment: Comment) -> Comment:
        comment.comment_id = 21
        comment.created_at = datetime(2025, 1, 1)
        return comment

    repo_mocks["create_comment"].side_effect = create_record
    response = await service.create(
        "valid", CreateCommentRequest(variant_id=8, rating=4, text="Good")
    )

    assert response.comment.person_id == person.person_id
    assert response.comment.order_item_id == 91
    assert response.comment.status == "Pending"
    assert response.comment.rating == 4
    repo_mocks["create_comment"].assert_awaited_once()
    service.main_database.commit.assert_awaited_once()  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_create_rejects_review_without_delivered_purchase(
    service: ReviewsService,
    repo_mocks: dict[str, AsyncMock],
    person: SimpleNamespace,
) -> None:
    _auth(repo_mocks, person)
    service.main_database.scalar = AsyncMock(  # type: ignore[attr-defined]
        side_effect=[8, None]
    )

    with pytest.raises(ConflictException, match="delivered purchase is required"):
        await service.create("valid", CreateCommentRequest(variant_id=8, rating=5))

    repo_mocks["create_comment"].assert_not_awaited()
    service.main_database.rollback.assert_awaited_once()  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_create_accepts_matching_delivered_purchase(
    service: ReviewsService,
    repo_mocks: dict[str, AsyncMock],
    person: SimpleNamespace,
) -> None:
    _auth(repo_mocks, person)
    order_item = SimpleNamespace(order_item_id=91, variant_id=8, order_id=12)
    service.main_database.scalar = AsyncMock(  # type: ignore[attr-defined]
        side_effect=[8, order_item, 12]
    )

    async def create_record(_session: object, comment: Comment) -> Comment:
        comment.comment_id = 21
        comment.created_at = datetime(2025, 1, 1)
        return comment

    repo_mocks["create_comment"].side_effect = create_record
    response = await service.create(
        "valid",
        CreateCommentRequest(variant_id=8, order_item_id=91, rating=5),
    )

    assert response.comment.order_item_id == 91
    assert response.comment.status == "Pending"


@pytest.mark.asyncio
async def test_create_requires_existing_variant(
    service: ReviewsService,
    repo_mocks: dict[str, AsyncMock],
    person: SimpleNamespace,
) -> None:
    _auth(repo_mocks, person)
    service.main_database.scalar = AsyncMock(return_value=None)  # type: ignore[attr-defined]

    with pytest.raises(NotFoundException, match="Product variant not found"):
        await service.create("valid", CreateCommentRequest(variant_id=99, rating=5))
    service.main_database.rollback.assert_awaited_once()  # type: ignore[attr-defined]
    repo_mocks["create_comment"].assert_not_awaited()


@pytest.mark.asyncio
async def test_create_requires_existing_order_item(
    service: ReviewsService,
    repo_mocks: dict[str, AsyncMock],
    person: SimpleNamespace,
) -> None:
    _auth(repo_mocks, person)
    service.main_database.scalar = AsyncMock(side_effect=[8, None])  # type: ignore[attr-defined]

    with pytest.raises(NotFoundException, match="Order item not found"):
        await service.create(
            "valid",
            CreateCommentRequest(variant_id=8, order_item_id=91, rating=5),
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "order_item",
    [
        SimpleNamespace(order_item_id=91, variant_id=9, order_id=12),
        SimpleNamespace(order_item_id=91, variant_id=8, order_id=12),
    ],
    ids=["different-variant", "not-delivered-or-not-owned"],
)
async def test_create_rejects_ineligible_purchase(
    service: ReviewsService,
    repo_mocks: dict[str, AsyncMock],
    person: SimpleNamespace,
    order_item: SimpleNamespace,
) -> None:
    _auth(repo_mocks, person)
    service.main_database.scalar = AsyncMock(  # type: ignore[attr-defined]
        side_effect=[8, order_item, None]
    )

    with pytest.raises(ConflictException, match="delivered purchase"):
        await service.create(
            "valid",
            CreateCommentRequest(variant_id=8, order_item_id=91, rating=5),
        )
    repo_mocks["create_comment"].assert_not_awaited()


@pytest.mark.asyncio
async def test_create_converts_duplicate_integrity_failure_to_conflict(
    service: ReviewsService,
    repo_mocks: dict[str, AsyncMock],
    person: SimpleNamespace,
) -> None:
    _auth(repo_mocks, person)
    order_item = SimpleNamespace(order_item_id=91, variant_id=8, order_id=12)
    service.main_database.scalar = AsyncMock(  # type: ignore[attr-defined]
        side_effect=[8, order_item]
    )
    repo_mocks["create_comment"].side_effect = IntegrityError("insert", {}, Exception())

    with pytest.raises(ConflictException, match="Review already exists"):
        await service.create("valid", CreateCommentRequest(variant_id=8, rating=5))
    service.main_database.rollback.assert_awaited_once()  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_create_maps_unexpected_database_error_to_internal_error(
    service: ReviewsService,
    repo_mocks: dict[str, AsyncMock],
    person: SimpleNamespace,
) -> None:
    _auth(repo_mocks, person)
    service.main_database.scalar = AsyncMock(side_effect=RuntimeError("offline"))  # type: ignore[attr-defined]

    with pytest.raises(InternalServerException, match="Failed to submit review"):
        await service.create("valid", CreateCommentRequest(variant_id=8, rating=5))
    service.main_database.rollback.assert_awaited_once()  # type: ignore[attr-defined]


# Service updates and deletion


@pytest.mark.asyncio
async def test_author_update_resets_moderation_status_to_pending(
    service: ReviewsService,
    repo_mocks: dict[str, AsyncMock],
    person: SimpleNamespace,
) -> None:
    _auth(repo_mocks, person)
    repo_mocks["get_comment_by_id"].return_value = _comment(status="Approved")
    updated = _comment(status="Pending", rating=3, text="Updated")
    repo_mocks["update_comment"].return_value = updated

    response = await service.update(
        "valid", 21, UpdateCommentRequest(rating=3, text="Updated")
    )

    assert response.comment.status == "Pending"
    assert response.comment.rating == 3
    repo_mocks["update_comment"].assert_awaited_once_with(
        service.main_database,
        21,
        person.person_id,
        False,
        {"rating": 3, "text": "Updated"},
    )
    service.main_database.commit.assert_awaited_once()  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_author_cannot_edit_another_persons_review(
    service: ReviewsService,
    repo_mocks: dict[str, AsyncMock],
    person: SimpleNamespace,
) -> None:
    _auth(repo_mocks, person)
    repo_mocks["get_comment_by_id"].return_value = _comment(person_id=88)

    with pytest.raises(ForbiddenException):
        await service.update("valid", 21, UpdateCommentRequest(text="Mine"))
    repo_mocks["update_comment"].assert_not_awaited()


@pytest.mark.asyncio
async def test_update_not_found_and_admin_moderation_rules(
    service: ReviewsService,
    repo_mocks: dict[str, AsyncMock],
    person: SimpleNamespace,
) -> None:
    _auth(repo_mocks, person)
    repo_mocks["get_comment_by_id"].return_value = None
    with pytest.raises(NotFoundException):
        await service.update("valid", 404, UpdateCommentRequest(text="Edit"))

    person.role = "Admin"
    with pytest.raises(ConflictException, match="must provide a review status"):
        await service.update("valid", 21, UpdateCommentRequest(rating=3))
    with pytest.raises(ConflictException, match="must provide a review status"):
        await service.update("valid", 21, UpdateCommentRequest(status=None))


@pytest.mark.asyncio
async def test_admin_cannot_edit_review_content_and_can_moderate_status(
    service: ReviewsService,
    repo_mocks: dict[str, AsyncMock],
    person: SimpleNamespace,
) -> None:
    person.role = "Admin"
    _auth(repo_mocks, person)

    with pytest.raises(ConflictException):
        await service.update(
            "valid", 21, UpdateCommentRequest(rating=2, status="Approved")
        )

    repo_mocks["get_comment_by_id"].return_value = _comment()
    repo_mocks["update_comment"].return_value = _comment(status="Approved")
    result = await service.update("valid", 21, UpdateCommentRequest(status="Approved"))

    assert result.comment.status == "Approved"
    repo_mocks["update_comment"].assert_awaited_once_with(
        service.main_database, 21, person.person_id, True, {"status": "Approved"}
    )


@pytest.mark.asyncio
async def test_non_admin_cannot_set_status(
    service: ReviewsService,
    repo_mocks: dict[str, AsyncMock],
    person: SimpleNamespace,
) -> None:
    _auth(repo_mocks, person)

    with pytest.raises(ForbiddenException, match="Only admins"):
        await service.update("valid", 21, UpdateCommentRequest(status="Approved"))


@pytest.mark.asyncio
async def test_update_handles_unavailable_row_and_database_errors(
    service: ReviewsService,
    repo_mocks: dict[str, AsyncMock],
    person: SimpleNamespace,
) -> None:
    _auth(repo_mocks, person)
    repo_mocks["get_comment_by_id"].return_value = _comment()
    repo_mocks["update_comment"].return_value = None
    with pytest.raises(ConflictException, match="could not be updated"):
        await service.update("valid", 21, UpdateCommentRequest(text="Changed"))

    repo_mocks["update_comment"].side_effect = RuntimeError("write failed")
    with pytest.raises(InternalServerException, match="Failed to update review"):
        await service.update("valid", 21, UpdateCommentRequest(text="Changed"))


@pytest.mark.asyncio
async def test_delete_allows_owner_and_admin_but_forbids_other_author(
    service: ReviewsService,
    repo_mocks: dict[str, AsyncMock],
    person: SimpleNamespace,
) -> None:
    _auth(repo_mocks, person)
    repo_mocks["get_comment_by_id"].return_value = _comment()
    repo_mocks["delete_comment"].return_value = True
    await service.delete("valid", 21)
    repo_mocks["delete_comment"].assert_awaited_with(
        service.main_database, 21, person.person_id, False
    )

    repo_mocks["get_comment_by_id"].return_value = _comment(person_id=88)
    with pytest.raises(ForbiddenException):
        await service.delete("valid", 21)

    person.role = "Admin"
    await service.delete("valid", 21)
    repo_mocks["delete_comment"].assert_awaited_with(
        service.main_database, 21, person.person_id, True
    )


@pytest.mark.asyncio
async def test_delete_missing_review_and_database_failure(
    service: ReviewsService,
    repo_mocks: dict[str, AsyncMock],
    person: SimpleNamespace,
) -> None:
    _auth(repo_mocks, person)
    repo_mocks["get_comment_by_id"].return_value = None
    with pytest.raises(NotFoundException):
        await service.delete("valid", 404)

    repo_mocks["get_comment_by_id"].return_value = _comment()
    repo_mocks["delete_comment"].side_effect = RuntimeError("write failed")
    with pytest.raises(InternalServerException, match="Failed to delete review"):
        await service.delete("valid", 21)


# Review-read telemetry


@pytest.mark.asyncio
async def test_review_read_event_records_filters_and_links_anonymous_owner(
    service: ReviewsService,
    repo_mocks: dict[str, AsyncMock],
    person: SimpleNamespace,
) -> None:
    session = SimpleNamespace(session_id=51, person_id=None)
    repo_mocks["get_session_by_token"].return_value = session
    repo_mocks["link_session_person"].return_value = session
    repo_mocks["list_comments"].return_value = ([], 0)

    await service.list(
        CommentListQuery(product_id=4, variant_id=8, status="Approved"),
        session_token="c47695d4-824e-4b6d-b492-cc598864ba2b",
    )

    repo_mocks["link_session_person"].assert_not_awaited()
    events = repo_mocks["create_events"].await_args.args[1]
    assert len(events) == 1
    assert events[0].event_type == "review_read"
    assert events[0].page_url == "/products/4/reviews"
    assert events[0].product_id == 4
    assert events[0].variant_id == 8
    assert events[0].metadata_json == '{"status": "Approved"}'
    assert events[0].person_id is None
    repo_mocks["update_session_last_seen"].assert_awaited_once()
    service.telemetry_database.commit.assert_awaited_once()  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_review_read_skips_session_owned_by_another_person(
    service: ReviewsService,
    repo_mocks: dict[str, AsyncMock],
    person: SimpleNamespace,
) -> None:
    _auth(repo_mocks, person)
    repo_mocks["list_comments"].return_value = ([], 0)
    repo_mocks["get_session_by_token"].return_value = SimpleNamespace(
        session_id=51, person_id=999
    )

    await service.list(
        CommentListQuery(), "valid", "c47695d4-824e-4b6d-b492-cc598864ba2b"
    )

    repo_mocks["create_events"].assert_not_awaited()
    service.telemetry_database.rollback.assert_awaited_once()  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_review_read_failure_is_best_effort(
    service: ReviewsService,
    repo_mocks: dict[str, AsyncMock],
) -> None:
    repo_mocks["list_comments"].return_value = ([], 0)
    repo_mocks["get_session_by_token"].side_effect = RuntimeError("telemetry down")

    response = await service.list(
        CommentListQuery(), session_token="c47695d4-824e-4b6d-b492-cc598864ba2b"
    )

    assert response.items == []
    service.telemetry_database.rollback.assert_awaited_once()  # type: ignore[attr-defined]


# Router contract (service behavior is tested separately above)


@pytest.mark.asyncio
async def test_router_lists_public_reviews_and_forwards_optional_credentials(
    client: AsyncClient,
    install_reviews_service,
) -> None:
    fake = SimpleNamespace(list=AsyncMock(return_value=_list_response()))
    install_reviews_service(fake)

    public = await client.get("/api/v1/comments?product_id=4&limit=5")
    assert public.status_code == 200
    fake.list.assert_awaited_once()
    args = fake.list.await_args.args
    assert args[0].product_id == 4
    assert args[0].limit == 5
    assert args[1:] == (None, None)

    authenticated = await client.get(
        "/api/v1/comments?status=Pending",
        headers={
            "Authorization": "Bearer admin-token",
            "X-Session-Token": "c47695d4-824e-4b6d-b492-cc598864ba2b",
        },
    )
    assert authenticated.status_code == 200
    assert fake.list.await_args.args[1:] == (
        "admin-token",
        UUID("c47695d4-824e-4b6d-b492-cc598864ba2b"),
    )


@pytest.mark.asyncio
async def test_router_requires_bearer_for_mutations_and_forwards_payload(
    client: AsyncClient,
    install_reviews_service,
) -> None:
    fake = SimpleNamespace(
        create=AsyncMock(return_value=_detail()),
        update=AsyncMock(return_value=_detail()),
        delete=AsyncMock(return_value=None),
    )
    install_reviews_service(fake)

    no_auth = await client.post("/api/v1/comments", json={"variant_id": 8, "rating": 5})
    assert no_auth.status_code == 401

    created = await client.post(
        "/api/v1/comments",
        headers={"Authorization": "Bearer customer-token"},
        json={"variant_id": 8, "rating": 4, "text": "Good"},
    )
    assert created.status_code == 201
    assert fake.create.await_args.args[0] == "customer-token"
    assert fake.create.await_args.args[1].variant_id == 8

    updated = await client.patch(
        "/api/v1/comments/21",
        headers={"Authorization": "Bearer customer-token"},
        json={"text": "Edited"},
    )
    assert updated.status_code == 200
    assert fake.update.await_args.args[1] == 21
    assert fake.update.await_args.args[2].text == "Edited"

    deleted = await client.delete(
        "/api/v1/comments/21",
        headers={"Authorization": "Bearer customer-token"},
    )
    assert deleted.status_code == 200
    assert deleted.json() == {"message": "Comment deleted"}
    fake.delete.assert_awaited_once_with("customer-token", 21)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        {"variant_id": 8, "rating": 0},
        {"variant_id": 8, "rating": 6},
        {"variant_id": 8, "rating": 5, "text": "   "},
    ],
    ids=["rating-too-low", "rating-too-high", "blank-text"],
)
async def test_router_rejects_invalid_create_payload(
    client: AsyncClient,
    install_reviews_service,
    payload: dict[str, object],
) -> None:
    fake = SimpleNamespace(create=AsyncMock(return_value=_detail()))
    install_reviews_service(fake)

    response = await client.post(
        "/api/v1/comments",
        headers={"Authorization": "Bearer customer-token"},
        json=payload,
    )

    assert response.status_code == 422
    fake.create.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "path", "payload", "error", "expected_status"),
    [
        ("get", "/api/v1/comments", None, ForbiddenException("Admin only"), 403),
        (
            "post",
            "/api/v1/comments",
            {"variant_id": 8, "rating": 5},
            ConflictException("duplicate"),
            409,
        ),
        (
            "patch",
            "/api/v1/comments/21",
            {"text": "Edit"},
            NotFoundException("missing"),
            404,
        ),
        ("delete", "/api/v1/comments/21", None, ForbiddenException("not owner"), 403),
        (
            "post",
            "/api/v1/comments",
            {"variant_id": 8, "rating": 5},
            InternalServerException("database failed"),
            500,
        ),
    ],
)
async def test_router_serializes_service_errors(
    client: AsyncClient,
    install_reviews_service,
    method: str,
    path: str,
    payload: dict[str, object] | None,
    error: Exception,
    expected_status: int,
) -> None:
    method_mock = AsyncMock(side_effect=error)
    fake = SimpleNamespace(
        list=method_mock,
        create=method_mock,
        update=method_mock,
        delete=method_mock,
    )
    install_reviews_service(fake)
    headers = {"Authorization": "Bearer token"} if method != "get" else {}

    response = await client.request(method, path, json=payload, headers=headers)

    assert response.status_code == expected_status
    assert response.json()["detail"] == error.detail  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_router_validates_comment_query_pagination(
    client: AsyncClient,
    install_reviews_service,
) -> None:
    fake = SimpleNamespace(list=AsyncMock(return_value=_list_response()))
    install_reviews_service(fake)

    response = await client.get("/api/v1/comments?page=0&limit=101")

    assert response.status_code == 422
    fake.list.assert_not_awaited()


# Explicit SQLite schema: conftest intentionally does not create ORM tables.


@pytest.mark.asyncio
async def test_sqlite_comment_repository_persists_update_and_delete(
    sqlite_engine,
    sqlite_session_factory,
) -> None:
    metadata = MetaData()
    comment_table = Table(
        "Comment",
        metadata,
        Column("comment_id", Integer, primary_key=True, autoincrement=True),
        Column("person_id", Integer, nullable=False),
        Column("variant_id", Integer, nullable=False),
        Column("order_item_id", Integer),
        Column("rating", Integer, nullable=False),
        Column("text", Text),
        Column("status", String(15), nullable=False),
        Column(
            "created_at",
            DateTime,
            nullable=False,
            server_default=text("CURRENT_TIMESTAMP"),
        ),
        Column("updated_at", DateTime),
        schema="Catalog",
    )
    async with sqlite_engine.begin() as connection:
        await connection.run_sync(comment_table.create)

    async with sqlite_session_factory() as session:
        record = Comment(
            person_id=17,
            variant_id=8,
            order_item_id=None,
            rating=5,
            text="First version",
            status="Pending",
        )
        await comment_repository.create_comment(session, record)
        assert record.created_at is not None
        assert CommentResponse.model_validate(record).created_at == record.created_at
        await session.commit()
        comment_id = record.comment_id

    async with sqlite_session_factory() as session:
        loaded = await comment_repository.get_comment_by_id(session, comment_id)
        assert loaded is not None
        assert loaded.text == "First version"
        updated = await comment_repository.update_comment(
            session, comment_id, 17, False, {"rating": 3, "text": "Revised"}
        )
        assert updated is not None
        assert updated.status == "Pending"
        assert updated.rating == 3
        assert updated.text == "Revised"
        await session.commit()

    async with sqlite_session_factory() as session:
        assert await comment_repository.delete_comment(session, comment_id, 17, False)
        await session.commit()
        assert await comment_repository.get_comment_by_id(session, comment_id) is None


@pytest.mark.asyncio
async def test_service_update_persists_with_sqlite_and_rejects_non_owner(
    sqlite_engine,
    sqlite_session_factory,
    monkeypatch: pytest.MonkeyPatch,
    person: SimpleNamespace,
) -> None:
    metadata = MetaData()
    table = Table(
        "Comment",
        metadata,
        Column("comment_id", Integer, primary_key=True, autoincrement=True),
        Column("person_id", Integer, nullable=False),
        Column("variant_id", Integer, nullable=False),
        Column("order_item_id", Integer),
        Column("rating", Integer, nullable=False),
        Column("text", Text),
        Column("status", String(15), nullable=False),
        Column("created_at", DateTime, nullable=False),
        Column("updated_at", DateTime),
        schema="Catalog",
    )
    async with sqlite_engine.begin() as connection:
        await connection.run_sync(table.create)

    token_lookup = AsyncMock(return_value=(object(), person))
    monkeypatch.setattr(reviews_module, "get_valid_token_by_hash", token_lookup)
    async with sqlite_session_factory() as session:
        row = Comment(
            person_id=person.person_id,
            variant_id=8,
            order_item_id=None,
            rating=4,
            text="Initial",
            status="Approved",
            created_at=datetime.now(UTC).replace(tzinfo=None),
        )
        session.add(row)
        await session.commit()
        comment_id = row.comment_id
        service = ReviewsService(
            session,
            session,
            SimpleNamespace(hash_token=lambda token: token),  # type: ignore[arg-type]
        )

        response = await service.update(
            "valid", comment_id, UpdateCommentRequest(rating=2, text="Changed")
        )

        assert response.comment.status == "Pending"
        assert response.comment.rating == 2
        assert response.comment.text == "Changed"

    async def update_concurrently(rating: int) -> CommentDetailResponse:
        async with sqlite_session_factory() as concurrent_session:
            concurrent_service = ReviewsService(
                concurrent_session,
                concurrent_session,
                SimpleNamespace(hash_token=lambda token: token),  # type: ignore[arg-type]
            )
            return await concurrent_service.update(
                "valid", comment_id, UpdateCommentRequest(rating=rating)
            )

    async def read_concurrently() -> Comment | None:
        async with sqlite_session_factory() as concurrent_session:
            return await comment_repository.get_comment_by_id(
                concurrent_session, comment_id
            )

    updated_a, concurrent_read, updated_b = await asyncio.gather(
        update_concurrently(3),
        read_concurrently(),
        update_concurrently(4),
    )
    assert {updated_a.comment.rating, updated_b.comment.rating} == {3, 4}
    assert concurrent_read is not None
    assert concurrent_read.rating in {2, 3, 4}

    person.person_id = 99
    async with sqlite_session_factory() as session:
        service = ReviewsService(
            session,
            session,
            SimpleNamespace(hash_token=lambda token: token),  # type: ignore[arg-type]
        )
        with pytest.raises(ForbiddenException):
            await service.update("valid", comment_id, UpdateCommentRequest(text="No"))
