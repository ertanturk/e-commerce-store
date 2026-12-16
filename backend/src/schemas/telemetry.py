from typing import Any, Self
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from src.schemas.common import (
    ClientEventType,
    DeviceType,
    EventType,
    ORMModel,
    PaginationResponse,
    UTCDatetime,
)


class StartSessionRequest(BaseModel):
    visitor_token: UUID | None = None
    device_type: DeviceType
    landing_path: str = Field(min_length=1, max_length=500)
    referrer_url: str | None = Field(default=None, max_length=1000)


class SessionStartedResponse(ORMModel):
    session_id: int
    session_token: UUID
    person_id: int | None
    device_type: DeviceType
    landing_path: str
    started_at: UTCDatetime


class StartSessionResponse(BaseModel):
    session: SessionStartedResponse


class EventRequest(BaseModel):
    event_type: ClientEventType
    page_url: str = Field(min_length=1, max_length=500)
    category_id: int | None = None
    product_id: int | None = None
    variant_id: int | None = None
    order_id: int | None = None
    search_query: str | None = Field(default=None, max_length=255)
    metadata: dict[str, Any] | None = None
    occurred_at: UTCDatetime | None = None

    @model_validator(mode="after")
    def _search_requires_query(self) -> Self:
        if self.event_type == "search" and not self.search_query:
            raise ValueError("search_query is required when event_type is 'search'")
        return self


class RecordEventsRequest(BaseModel):
    events: list[EventRequest] = Field(min_length=1, max_length=50)


class RecordEventsResponse(BaseModel):
    recorded_count: int
    session_token: UUID


class EndSessionResponse(BaseModel):
    session_token: UUID
    ended_at: UTCDatetime


class SessionListQuery(BaseModel):
    person_id: int | None = None
    device_type: DeviceType | None = None
    date_from: UTCDatetime | None = None
    date_to: UTCDatetime | None = None
    page: int = Field(default=1, ge=1)
    limit: int = Field(default=20, ge=1, le=100)


class SessionItemResponse(ORMModel):
    session_id: int
    session_token: UUID
    person_id: int | None
    device_type: DeviceType
    landing_path: str
    event_count: int
    started_at: UTCDatetime
    last_seen_at: UTCDatetime
    ended_at: UTCDatetime | None


class SessionListResponse(BaseModel):
    items: list[SessionItemResponse]
    pagination: PaginationResponse


class EventListQuery(BaseModel):
    session_token: UUID | None = None
    person_id: int | None = None
    event_type: EventType | None = None
    product_id: int | None = None
    date_from: UTCDatetime | None = None
    date_to: UTCDatetime | None = None
    page: int = Field(default=1, ge=1)
    limit: int = Field(default=20, ge=1, le=100)


class EventItemResponse(ORMModel):
    event_id: int
    session_id: int
    person_id: int | None
    event_type: EventType
    page_url: str
    category_id: int | None
    product_id: int | None
    variant_id: int | None
    order_id: int | None
    search_query: str | None
    metadata_json: str | None
    occurred_at: UTCDatetime


class EventListResponse(BaseModel):
    items: list[EventItemResponse]
    pagination: PaginationResponse
