USE [Project-Telemetry];
GO

CREATE TABLE Telemetry.Session (
    session_id BIGINT IDENTITY(1,1) NOT NULL,
    session_token UNIQUEIDENTIFIER NOT NULL,
    person_id BIGINT NULL,
    visitor_token UNIQUEIDENTIFIER NULL,
    ip_address VARCHAR(45) NULL,
    user_agent NVARCHAR(512) NULL,
    device_type VARCHAR(20) NOT NULL,
    landing_path NVARCHAR(500) NOT NULL,
    referrer_url NVARCHAR(1000) NULL,
    started_at DATETIME2 NOT NULL CONSTRAINT DF_Session_Started_At DEFAULT SYSUTCDATETIME(),
    last_seen_at DATETIME2 NOT NULL,
    ended_at DATETIME2 NULL,

    CONSTRAINT PK_Session PRIMARY KEY (session_id),
    CONSTRAINT UQ_Session_Token UNIQUE (session_token),
    CONSTRAINT CHK_Session_DeviceType CHECK (device_type IN ('Desktop', 'Mobile', 'Tablet', 'Bot', 'Unknown')),
    CONSTRAINT CHK_Session_LastSeenAt CHECK (last_seen_at >= started_at),
    CONSTRAINT CHK_Session_EndedAt CHECK (ended_at IS NULL OR ended_at >= started_at)
);

CREATE INDEX IX_Session_PersonId_StartedAt
ON Telemetry.Session(person_id, started_at DESC)
WHERE person_id IS NOT NULL;

CREATE INDEX IX_Session_VisitorToken_StartedAt
ON Telemetry.Session(visitor_token, started_at DESC);

CREATE INDEX IX_Session_StartedAt
ON Telemetry.Session(started_at);

CREATE TABLE Telemetry.Event (
    event_id BIGINT IDENTITY(1,1) NOT NULL,
    session_id BIGINT NOT NULL,
    person_id BIGINT NULL,
    event_type VARCHAR(50) NOT NULL,
    page_url NVARCHAR(500) NOT NULL,
    category_id BIGINT NULL,
    product_id BIGINT NULL,
    variant_id BIGINT NULL,
    order_id BIGINT NULL,
    search_query NVARCHAR(255) NULL,
    metadata_json NVARCHAR(MAX) NULL,
    occurred_at DATETIME2 NOT NULL,
    created_at DATETIME2 NOT NULL CONSTRAINT DF_Event_CreatedAt DEFAULT SYSUTCDATETIME(),

    CONSTRAINT PK_Event PRIMARY KEY (event_id),
    CONSTRAINT FK_Event_Session FOREIGN KEY (session_id) REFERENCES Telemetry.Session(session_id) ON DELETE CASCADE,
    CONSTRAINT CHK_Event_Type CHECK (event_type IN (
        'page_view', 'category_view', 'search', 'filter_apply',
        'product_view', 'variant_select', 'image_zoom', 'review_read',
        'wishlist_add', 'wishlist_remove', 'cart_add', 'cart_update', 'cart_remove',
        'coupon_apply', 'checkout_start', 'order_placed', 'payment_succeeded', 'payment_failed',
        'login', 'register', 'logout'
    )),
    CONSTRAINT CHK_Event_SearchQuery CHECK (event_type <> 'search' OR search_query IS NOT NULL),
    CONSTRAINT CHK_Event_MetadataJson CHECK (metadata_json IS NULL OR ISJSON(metadata_json) = 1)
);

CREATE INDEX IX_Event_SessionId_OccurredAt
ON Telemetry.Event(session_id, occurred_at);

CREATE INDEX IX_Event_EventType_OccurredAt
ON Telemetry.Event(event_type, occurred_at);

CREATE INDEX IX_Event_ProductId_EventType_OccurredAt
ON Telemetry.Event(product_id, event_type, occurred_at)
WHERE product_id IS NOT NULL;

CREATE INDEX IX_Event_PersonId_OccurredAt
ON Telemetry.Event(person_id, occurred_at DESC)
WHERE person_id IS NOT NULL;
GO
