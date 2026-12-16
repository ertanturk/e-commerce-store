from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    ForeignKeyConstraint,
    Index,
    PrimaryKeyConstraint,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.mssql import (
    BIGINT,
    DATETIME2,
    NVARCHAR,
    UNIQUEIDENTIFIER,
    VARCHAR,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Session(Base):
    __tablename__ = "Session"

    session_id: Mapped[int] = mapped_column(BIGINT, autoincrement=True, nullable=False)
    session_token: Mapped[str] = mapped_column(UNIQUEIDENTIFIER, nullable=False)
    person_id: Mapped[int | None] = mapped_column(BIGINT, nullable=True)
    visitor_token: Mapped[str | None] = mapped_column(UNIQUEIDENTIFIER, nullable=True)
    ip_address: Mapped[str | None] = mapped_column(
        VARCHAR(45),
        nullable=True,
    )
    user_agent: Mapped[str | None] = mapped_column(
        NVARCHAR(512),
        nullable=True,
    )
    device_type: Mapped[str] = mapped_column(
        VARCHAR(20),
        nullable=False,
    )
    landing_path: Mapped[str] = mapped_column(
        NVARCHAR(500),
        nullable=False,
    )
    referrer_url: Mapped[str | None] = mapped_column(
        NVARCHAR(1000),
        nullable=True,
    )
    started_at: Mapped[datetime] = mapped_column(
        DATETIME2,
        nullable=False,
        server_default=func.sysutcdatetime(),
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DATETIME2,
        nullable=False,
    )
    ended_at: Mapped[datetime | None] = mapped_column(
        DATETIME2,
        nullable=True,
    )

    __table_args__ = (
        PrimaryKeyConstraint("session_id", name="PK_Session"),
        UniqueConstraint("session_token", name="UQ_Session_Token"),
        CheckConstraint(
            "device_type IN ('Desktop', 'Mobile', 'Tablet', 'Bot', 'Unknown')",
            name="CHK_Session_DeviceType",
        ),
        CheckConstraint("last_seen_at >= started_at", name="CHK_Session_LastSeenAt"),
        CheckConstraint(
            "ended_at IS NULL OR ended_at >= started_at", name="CHK_Session_EndedAt"
        ),
        Index(
            "IX_Session_PersonId_StartedAt",
            "person_id",
            started_at.desc(),
            mssql_where=text("person_id IS NOT NULL"),
        ),
        Index(
            "IX_Session_VisitorToken_StartedAt",
            "visitor_token",
            started_at.desc(),
        ),
        Index(
            "IX_Session_StartedAt",
            "started_at",
        ),
        {"schema": "Telemetry"},
    )


class Event(Base):
    __tablename__ = "Event"
    event_id: Mapped[int] = mapped_column(
        BIGINT,
        autoincrement=True,
        nullable=False,
    )
    session_id: Mapped[int] = mapped_column(
        BIGINT,
        nullable=False,
    )
    person_id: Mapped[int | None] = mapped_column(
        BIGINT,
        nullable=True,
    )
    event_type: Mapped[str] = mapped_column(
        VARCHAR(50),
        nullable=False,
    )
    page_url: Mapped[str] = mapped_column(
        NVARCHAR(500),
        nullable=False,
    )
    category_id: Mapped[int | None] = mapped_column(
        BIGINT,
        nullable=True,
    )
    product_id: Mapped[int | None] = mapped_column(
        BIGINT,
        nullable=True,
    )
    variant_id: Mapped[int | None] = mapped_column(
        BIGINT,
        nullable=True,
    )
    order_id: Mapped[int | None] = mapped_column(
        BIGINT,
        nullable=True,
    )
    search_query: Mapped[str | None] = mapped_column(
        NVARCHAR(255),
        nullable=True,
    )
    metadata_json: Mapped[str | None] = mapped_column(
        NVARCHAR(None),
        nullable=True,
    )
    occurred_at: Mapped[datetime] = mapped_column(
        DATETIME2,
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DATETIME2,
        nullable=False,
        server_default=func.sysutcdatetime(),
    )

    __table_args__ = (
        PrimaryKeyConstraint("event_id", name="PK_Event"),
        ForeignKeyConstraint(
            ["session_id"],
            ["Telemetry.Session.session_id"],
            name="FK_Event_Session",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "event_type IN ('page_view', 'category_view', 'search', 'filter_apply', 'product_view', 'variant_select', 'image_zoom', 'review_read', 'wishlist_add', 'wishlist_remove', 'cart_add', 'cart_update', 'cart_remove', 'coupon_apply', 'checkout_start', 'order_placed', 'payment_succeeded', 'payment_failed', 'login', 'register', 'logout')",
            name="CHK_Event_Type",
        ),
        CheckConstraint(
            "event_type <> 'search' OR search_query IS NOT NULL",
            name="CHK_Event_SearchQuery",
        ),
        CheckConstraint(
            "metadata_json IS NULL OR ISJSON(metadata_json) = 1",
            name="CHK_Event_MetadataJson",
        ),
        Index("IX_Event_SessionId_OccurredAt", "session_id", "occurred_at"),
        Index("IX_Event_EventType_OccurredAt", "event_type", "occurred_at"),
        Index(
            "IX_Event_ProductId_EventType_OccurredAt",
            "product_id",
            "event_type",
            "occurred_at",
            mssql_where=text("product_id IS NOT NULL"),
        ),
        Index(
            "IX_Event_PersonId_OccurredAt",
            "person_id",
            occurred_at.desc(),
            mssql_where=text("person_id IS NOT NULL"),
        ),
        {"schema": "Telemetry"},
    )
