"""Database demonstration jobs backed by the configured SQL Server engines."""

from __future__ import annotations

import json
import logging
import re
import secrets

# Showplan XML comes from SQL Server for fixed, allowlisted benchmark SQL.
import xml.etree.ElementTree as ET  # nosec B405
from contextvars import ContextVar, Token
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from time import perf_counter
from typing import Any

from sqlalchemy import event, func, insert, or_, select, text, update
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased

from ..config.settings import get_db_settings
from ..database.models.log.log_model import Log
from ..database.models.main.main_model import (
    Comment,
    Coupon,
    CouponUsage,
    Order,
    OrderItem,
    Payment,
    Person,
    ProductVariant,
    Shipment,
    ShipmentItem,
)
from ..database.models.telemetry.telemetry_model import Event as TelemetryEvent
from ..database.repositories.connection import (
    LogSessionLocal,
    MainSessionLocal,
    TelemetrySessionLocal,
    log_engine,
    main_engine,
    telemetry_engine,
)
from ..database.repositories.main.category_repository import list_categories
from ..database.repositories.main.comment_repository import list_comments
from ..database.repositories.main.coupon_repository import list_coupons
from ..database.repositories.main.order_repository import list_orders
from ..database.repositories.main.payment_repository import list_payments
from ..database.repositories.main.product_repository import list_products
from ..database.repositories.main.shipment_repository import list_shipments
from ..database.repositories.telemetry.session_repository import (
    list_events,
    list_sessions,
)

logger = logging.getLogger(__name__)
SECTION_LABELS = {
    "queries": "Queries",
    "procedures": "Procedures & Views",
    "triggers": "Triggers",
    "audit": "Audit Logs",
    "optimization": "Query Optimization",
}
PAGE_SIZE = 20
MAX_PAGE = 100_000
REDACTED = "[REDACTED]"
SENSITIVE_KEY = re.compile(
    r"password|secret|token|email|phone|person_id|username|tax|tc_no|address|ip_address|"
    r"user_agent|billing|provider_txn|failure_reason|card_number|search|message",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class DatabaseTarget:
    name: str
    engine: Any
    session_factory: async_sessionmaker[AsyncSession]


_settings = get_db_settings()
DATABASES: dict[str, DatabaseTarget] = {
    "main": DatabaseTarget(_settings.MAIN_DB_NAME, main_engine, MainSessionLocal),
    "telemetry": DatabaseTarget(
        _settings.TELEMETRY_DB_NAME, telemetry_engine, TelemetrySessionLocal
    ),
    "log": DatabaseTarget(_settings.LOG_DB_NAME, log_engine, LogSessionLocal),
}


@dataclass(frozen=True)
class InputField:
    name: str
    label: str
    input_type: str = "text"
    required: bool = False
    default: str = ""
    options: tuple[tuple[str, str], ...] = ()
    help_text: str = ""
    sensitive: bool = False


@dataclass(frozen=True)
class JobSpec:
    job_id: str
    section: str
    database: str
    title: str
    description: str
    operation: str
    source: str
    fields: tuple[InputField, ...] = ()
    table: str | None = None
    intended_operation: str | None = None
    trigger_schema: str | None = None
    trigger_name: str | None = None
    trigger_signature: str | None = None
    expected_error: int | None = None
    persistent: bool = False
    object_type: str | None = None
    object_schema: str | None = None
    object_name: str | None = None
    object_signature: str | None = None
    object_parameters: tuple[str, ...] = ()
    required_trigger_job: str | None = None


@dataclass(frozen=True)
class QueryBenchmarkSpec:
    benchmark_id: str
    title: str
    description: str
    index_name: str
    index_sql: str
    index_columns: tuple[tuple[str, bool], ...]
    included_columns: tuple[str, ...]
    table_name: str
    query_sql: str
    fields: tuple[InputField, ...]
    cost_setup_sql: str
    cost_index_sql: str
    cost_insert_sql: str


ORDER_STATUSES = tuple(
    (value, value)
    for value in (
        "Pending",
        "Paid",
        "Preparing",
        "Shipped",
        "Delivered",
        "Cancelled",
        "Returned",
        "Refunded",
    )
)
COMMENT_STATUSES = tuple(
    (value, value) for value in ("Pending", "Approved", "Rejected")
)
PAYMENT_STATUSES = tuple(
    (value, value) for value in ("Pending", "Succeeded", "Failed", "Refunded")
)
TELEMETRY_EVENT_TYPES = tuple(
    (value, value)
    for value in (
        "page_view",
        "category_view",
        "search",
        "filter_apply",
        "product_view",
        "variant_select",
        "image_zoom",
        "review_read",
        "wishlist_add",
        "wishlist_remove",
        "cart_add",
        "cart_update",
        "cart_remove",
        "coupon_apply",
        "checkout_start",
        "order_placed",
        "payment_succeeded",
        "payment_failed",
        "login",
        "register",
        "logout",
    )
)
SHIPMENT_STATUSES = tuple(
    (value, value)
    for value in (
        "Preparing",
        "Shipped",
        "In Transit",
        "Delivered",
        "Returned",
        "Cancelled",
    )
)

JOB_SPECS: dict[str, JobSpec] = {
    "products": JobSpec(
        "products",
        "queries",
        "main",
        "Product catalog",
        "List products with active variant pricing and approved-review summaries.",
        "await list_products(session, search=search or None, sort=sort, page=page, limit=20)",
        "backend/src/database/repositories/main/product_repository.py:list_products",
        (
            InputField(
                "search",
                "Product name or SKU contains",
                help_text="Optional; max 100 characters.",
            ),
            InputField(
                "sort",
                "Sort order",
                "select",
                default="newest",
                options=(
                    ("newest", "Newest"),
                    ("price_asc", "Price ascending"),
                    ("price_desc", "Price descending"),
                ),
            ),
            InputField(
                "page", "Page", "number", default="1", help_text="20 rows per page."
            ),
        ),
    ),
    "orders": JobSpec(
        "orders",
        "queries",
        "main",
        "Orders",
        "List recent orders, optionally filtered by status.",
        "await list_orders(session, status=status or None, page=page, limit=20)",
        "backend/src/database/repositories/main/order_repository.py:list_orders",
        (
            InputField(
                "status",
                "Status",
                "select",
                options=(("", "All statuses"), *ORDER_STATUSES),
            ),
            InputField(
                "page", "Page", "number", default="1", help_text="20 rows per page."
            ),
        ),
    ),
    "coupons": JobSpec(
        "coupons",
        "queries",
        "main",
        "Coupons and redemptions",
        "List coupons and their redemption counts, optionally filtered by active state.",
        "await list_coupons(session, is_active=is_active, page=page, limit=20)",
        "backend/src/database/repositories/main/coupon_repository.py:list_coupons",
        (
            InputField(
                "active",
                "Active state",
                "select",
                options=(("", "All"), ("true", "Active"), ("false", "Inactive")),
            ),
            InputField(
                "page", "Page", "number", default="1", help_text="20 rows per page."
            ),
        ),
    ),
    "comments": JobSpec(
        "comments",
        "queries",
        "main",
        "Product comments",
        "List moderated comments without exposing customer names or comment text.",
        "await list_comments(session, product_id=product_id, status=status, page=page, limit=20)",
        "backend/src/database/repositories/main/comment_repository.py:list_comments",
        (
            InputField(
                "product_id", "Product ID", "number", help_text="Optional positive ID."
            ),
            InputField(
                "status",
                "Status",
                "select",
                default="Approved",
                options=COMMENT_STATUSES,
            ),
            InputField(
                "page", "Page", "number", default="1", help_text="20 rows per page."
            ),
        ),
    ),
    "shipments": JobSpec(
        "shipments",
        "queries",
        "main",
        "Shipments",
        "List shipments without exposing tracking numbers or tracking URLs.",
        "await list_shipments(session, order_id=order_id, status=status or None, page=page, limit=20)",
        "backend/src/database/repositories/main/shipment_repository.py:list_shipments",
        (
            InputField(
                "order_id", "Order ID", "number", help_text="Optional positive ID."
            ),
            InputField(
                "status",
                "Status",
                "select",
                options=(("", "All statuses"), *SHIPMENT_STATUSES),
            ),
            InputField(
                "page", "Page", "number", default="1", help_text="20 rows per page."
            ),
        ),
    ),
    "sessions": JobSpec(
        "sessions",
        "queries",
        "telemetry",
        "Telemetry sessions",
        "List sessions and event counts without returning tokens, IP addresses, or person IDs.",
        "await list_sessions(session, device_type=device_type or None, date_from=date_from, date_to=date_to, page=page, limit=20)",
        "backend/src/database/repositories/telemetry/session_repository.py:list_sessions",
        (
            InputField(
                "device_type",
                "Device type",
                "select",
                options=(
                    ("", "All"),
                    *(
                        (value, value)
                        for value in ("Desktop", "Mobile", "Tablet", "Bot", "Unknown")
                    ),
                ),
            ),
            InputField("date_from", "Started after", "datetime-local"),
            InputField("date_to", "Started before", "datetime-local"),
            InputField(
                "page", "Page", "number", default="1", help_text="20 rows per page."
            ),
        ),
    ),
    "categories": JobSpec(
        "categories",
        "queries",
        "main",
        "Catalog categories",
        "List top-level categories without loading product or customer details.",
        "await list_categories(session, include_inactive=include_inactive)",
        "backend/src/database/repositories/main/category_repository.py:list_categories",
        (
            InputField(
                "include_inactive",
                "Category state",
                "select",
                options=(("", "Active only"), ("true", "Include inactive")),
            ),
            InputField(
                "page", "Page", "number", default="1", help_text="20 rows per page."
            ),
        ),
        "Catalog.Category",
        "SELECT (read-only)",
    ),
    "payments": JobSpec(
        "payments",
        "queries",
        "main",
        "Payment records",
        "List recent payment status and amounts without provider transaction details.",
        "await list_payments(session, order_id=order_id, status=status, page=page, limit=20)",
        "backend/src/database/repositories/main/payment_repository.py:list_payments",
        (
            InputField(
                "order_id", "Order ID", "number", help_text="Optional positive ID."
            ),
            InputField(
                "status",
                "Status",
                "select",
                options=(("", "All statuses"), *PAYMENT_STATUSES),
            ),
            InputField(
                "page", "Page", "number", default="1", help_text="20 rows per page."
            ),
        ),
        "Sales.Payment",
        "SELECT (read-only)",
    ),
    "events": JobSpec(
        "events",
        "queries",
        "telemetry",
        "Telemetry events",
        "List event activity without exposing session tokens, person IDs, URLs, or search text.",
        "await list_events(session, event_type=event_type, product_id=product_id, page=page, limit=20)",
        "backend/src/database/repositories/telemetry/session_repository.py:list_events",
        (
            InputField(
                "event_type",
                "Event type",
                "select",
                options=(("", "All event types"), *TELEMETRY_EVENT_TYPES),
            ),
            InputField(
                "product_id", "Product ID", "number", help_text="Optional positive ID."
            ),
            InputField(
                "page", "Page", "number", default="1", help_text="20 rows per page."
            ),
        ),
        "Telemetry.Event",
        "SELECT (read-only)",
    ),
    "event-summary": JobSpec(
        "event-summary",
        "queries",
        "telemetry",
        "Event activity by type",
        "Aggregate stored telemetry events by event type and show the latest recorded time.",
        "select(TelemetryEvent.event_type, func.count(TelemetryEvent.event_id), func.max(TelemetryEvent.occurred_at)).group_by(TelemetryEvent.event_type)",
        "backend/src/database/models/telemetry/telemetry_model.py:Event",
        table="Telemetry.Event",
        intended_operation="SELECT grouped by event_type (read-only)",
    ),
    "get-orders-by-status": JobSpec(
        "get-orders-by-status",
        "procedures",
        "main",
        "Orders by status (stored procedure)",
        "Call the deployed Sales.usp_GetOrdersByStatus procedure with bound parameters.",
        'await session.execute(text("EXEC Sales.usp_GetOrdersByStatus @status = :status, @from = :from_date"), {"status": status, "from_date": from_date})',
        "sql/procedures.sql:Sales.usp_GetOrdersByStatus",
        (
            InputField(
                "status",
                "Order status",
                "select",
                required=True,
                options=ORDER_STATUSES,
            ),
            InputField(
                "from_date",
                "Created on/after",
                "datetime-local",
                help_text="Optional; defaults to 1900-01-01.",
            ),
        ),
        object_type="procedure",
        object_schema="Sales",
        object_name="usp_GetOrdersByStatus",
        object_signature="FROM Sales.[Order]",
        object_parameters=("@status", "@from"),
    ),
    "update-variant-stock": JobSpec(
        "update-variant-stock",
        "procedures",
        "main",
        "Update variant stock",
        "Set the stock count for a product variant using Catalog.usp_UpdateVariantStock.",
        'await session.execute(text("EXEC Catalog.usp_UpdateVariantStock @variant_id = :variant_id, @stock = :stock"), {"variant_id": variant_id, "stock": stock})',
        "sql/procedures.sql:Catalog.usp_UpdateVariantStock",
        (
            InputField("variant_id", "Variant ID", "number", required=True),
            InputField("stock", "Stock count", "number", required=True),
        ),
        object_type="procedure",
        object_schema="Catalog",
        object_name="usp_UpdateVariantStock",
        object_signature="UPDATE Catalog.ProductVariant",
        object_parameters=("@variant_id", "@stock"),
    ),
    "insert-phone-number": JobSpec(
        "insert-phone-number",
        "procedures",
        "main",
        "Insert phone number",
        "Insert a phone number for a person using Account.usp_InsertPhoneNumber.",
        'await session.execute(text("EXEC Account.usp_InsertPhoneNumber @person_id = :person_id, @calling_code = :calling_code, @phone_number = :phone_number, @is_primary = :is_primary"), {"person_id": person_id, "calling_code": calling_code, "phone_number": phone_number, "is_primary": is_primary})',
        "sql/procedures.sql:Account.usp_InsertPhoneNumber",
        (
            InputField(
                "person_id", "Person ID", "number", required=True, sensitive=True
            ),
            InputField("calling_code", "Calling code", required=True, sensitive=True),
            InputField(
                "phone_number",
                "Phone number",
                "tel",
                required=True,
                sensitive=True,
            ),
            InputField(
                "is_primary",
                "Primary number",
                "select",
                required=True,
                default="0",
                options=(("0", "No"), ("1", "Yes")),
            ),
        ),
        object_type="procedure",
        object_schema="Account",
        object_name="usp_InsertPhoneNumber",
        object_signature="INSERT INTO Account.PhoneNumber",
        object_parameters=(
            "@person_id",
            "@calling_code",
            "@phone_number",
            "@is_primary",
        ),
    ),
    "delete-person": JobSpec(
        "delete-person",
        "procedures",
        "main",
        "Soft-delete person (stored procedure)",
        "Soft-delete a person using Account.usp_DeletePerson and the enabled soft-delete trigger.",
        'await session.execute(text("EXEC Account.usp_DeletePerson @person_id = :person_id"), {"person_id": person_id})',
        "sql/procedures.sql:Account.usp_DeletePerson",
        (
            InputField(
                "person_id",
                "Existing person ID",
                "number",
                required=True,
                sensitive=True,
            ),
        ),
        object_type="procedure",
        object_schema="Account",
        object_name="usp_DeletePerson",
        object_signature="DELETE FROM Account.Person",
        object_parameters=("@person_id",),
        required_trigger_job="person-soft-delete-trigger",
    ),
    "order-details-view": JobSpec(
        "order-details-view",
        "procedures",
        "main",
        "Order details (view)",
        "Read a bounded sample from Sales.vw_OrderDetails. Personal identifiers are redacted in the results.",
        "SELECT TOP (20) order_id, order_number, order_status, created_at, person_id, username, category_name, product_name, sku, quantity, unit_price, line_total FROM Sales.vw_OrderDetails ORDER BY created_at DESC, order_id DESC",
        "sql/procedures.sql:Sales.vw_OrderDetails",
        object_type="view",
        object_schema="Sales",
        object_name="vw_OrderDetails",
        object_signature="FROM Sales.[Order]",
    ),
    "coupon-code-trigger": JobSpec(
        "coupon-code-trigger",
        "triggers",
        "main",
        "Prevent changing a used coupon code",
        "Attempt to change the code of a coupon that has a redemption; expected error 50001.",
        "await session.execute(update(Coupon).where(Coupon.coupon_id == coupon_id).values(code=new_code))",
        "sql/triger.sql:Shopping.TRG_Coupon_PreventCodeChange",
        (
            InputField("coupon_id", "Used coupon ID", "number", True),
            InputField("new_code", "New code to attempt", required=True),
        ),
        "Shopping.Coupon",
        "UPDATE (rolled back; no persistent change)",
        "Shopping",
        "TRG_Coupon_PreventCodeChange",
        "THROW 50001",
        50001,
    ),
    "comment-purchase-trigger": JobSpec(
        "comment-purchase-trigger",
        "triggers",
        "main",
        "Validate purchase-linked comment",
        "Attempt to link a comment to a delivered order item with a mismatching person or variant; expected error 50002.",
        "await session.execute(update(Comment).where(Comment.comment_id == comment_id).values(order_item_id=order_item_id, person_id=person_id, variant_id=variant_id))",
        "sql/triger.sql:Catalog.TRG_Comment_ValidatePurchase",
        (
            InputField("comment_id", "Existing comment ID", "number", True),
            InputField("order_item_id", "Delivered order item ID", "number", True),
            InputField("person_id", "Person ID to set", "number", True),
            InputField("variant_id", "Variant ID to set", "number", True),
        ),
        "Catalog.Comment",
        "UPDATE (rolled back; no persistent change)",
        "Catalog",
        "TRG_Comment_ValidatePurchase",
        "THROW 50002",
        50002,
    ),
    "refund-trigger": JobSpec(
        "refund-trigger",
        "triggers",
        "main",
        "Validate refund against its charge",
        "Attempt an over-charge refund against a paid charge; expected error 50003.",
        'await session.execute(insert(Payment).values(order_id=charge.order_id, parent_payment_id=charge.payment_id, type="Refund", method=charge.method, status="Succeeded", amount=refund_amount, installment_count=1))',
        "sql/triger.sql:Sales.TRG_Payment_ValidateRefund",
        (
            InputField("charge_id", "Paid Charge payment ID", "number", True),
            InputField(
                "refund_amount", "Refund amount (greater than charge)", "number", True
            ),
        ),
        "Sales.Payment",
        "INSERT (rolled back; no persistent change)",
        "Sales",
        "TRG_Payment_ValidateRefund",
        "THROW 50003",
        50003,
    ),
    "shipment-item-trigger": JobSpec(
        "shipment-item-trigger",
        "triggers",
        "main",
        "Validate shipment item order and quantity",
        "Attempt to attach an order item to a shipment for a different order; expected error 50004.",
        "await session.execute(insert(ShipmentItem).values(shipment_id=shipment_id, order_item_id=order_item_id, quantity=quantity))",
        "sql/triger.sql:Shipping.TRG_ShipmentItem_ValidateItem",
        (
            InputField("shipment_id", "Existing shipment ID", "number", True),
            InputField(
                "order_item_id",
                "Existing order item ID from another order",
                "number",
                True,
            ),
            InputField("quantity", "Attempted quantity", "number", True, "1"),
        ),
        "Shipping.ShipmentItem",
        "INSERT (rolled back; no persistent change)",
        "Shipping",
        "TRG_ShipmentItem_ValidateItem",
        "THROW 50004",
        50004,
    ),
    "person-soft-delete-trigger": JobSpec(
        "person-soft-delete-trigger",
        "triggers",
        "main",
        "Demonstrate person soft delete",
        "The INSTEAD OF DELETE trigger changes one existing person's status to Deleted. The test transaction is rolled back.",
        'await session.execute(text("DELETE FROM Account.Person WHERE person_id = :person_id"), {"person_id": person_id})',
        "sql/triger.sql:Account.TRG_Person_SoftDelete",
        (
            InputField(
                "person_id",
                "Existing person ID",
                "number",
                required=True,
                sensitive=True,
            ),
        ),
        "Account.Person",
        "DELETE (trigger changes status; rolled back)",
        "Account",
        "TRG_Person_SoftDelete",
        "SET status = 'Deleted'",
    ),
    "log-update-trigger": JobSpec(
        "log-update-trigger",
        "triggers",
        "log",
        "Reject log entry updates",
        "Attempt to update an existing Project-Log.dbo.Log row; expected error 50007.",
        "await session.execute(update(Log).where(Log.log_id == log_id).values(message=new_message))",
        "sql/table-log.sql:dbo.TRG_Log_PreventUpdate",
        (
            InputField("log_id", "Existing log row ID", "number", True),
            InputField("new_message", "Message to attempt", required=True),
        ),
        "dbo.Log",
        "UPDATE (rolled back; no persistent change)",
        "dbo",
        "TRG_Log_PreventUpdate",
        "THROW 50007",
        50007,
    ),
    "audit-logs": JobSpec(
        "audit-logs",
        "audit",
        "main",
        "Audit log records",
        "Read real records from Project-Main.Audit.AuditLog; filters and paging are bound parameters.",
        'await session.execute(text(AUDIT_LOG_SELECT), {"table_name": table_name, "record_id": record_id, "operation": operation, "offset": offset, "limit": 20})',
        "sql/migrations/audit_log.sql:Audit.AuditLog",
        (
            InputField(
                "table_name",
                "Audited table",
                "select",
                options=(
                    ("", "All"),
                    ("Shopping.Coupon", "Shopping.Coupon"),
                    ("Sales.Payment", "Sales.Payment"),
                    ("Sales.Order", "Sales.Order"),
                ),
            ),
            InputField(
                "record_id", "Record ID", "number", help_text="Optional positive ID."
            ),
            InputField(
                "operation",
                "Operation",
                "select",
                options=(
                    ("", "All"),
                    ("INSERT", "INSERT"),
                    ("UPDATE", "UPDATE"),
                    ("DELETE", "DELETE"),
                ),
            ),
            InputField(
                "page", "Page", "number", default="1", help_text="20 rows per page."
            ),
        ),
        "Audit.AuditLog",
        "SELECT (read-only)",
    ),
    "audit-demo-coupon": JobSpec(
        "audit-demo-coupon",
        "audit",
        "main",
        "Create a controlled audit record",
        "Insert a disabled DBDEMO coupon and commit only after its real Coupon audit row is found. The tagged coupon remains in the database until manually removed.",
        "session.add(Coupon(code=code, name=name, is_active=False, ...)); await session.flush(); verify Audit.AuditLog; await session.commit()",
        "sql/triger.sql:Shopping.TRG_Coupon_Audit",
        (
            InputField(
                "code",
                "Unique code (DBDEMO-...)",
                required=True,
                help_text="Use a unique uppercase suffix; the coupon is created inactive.",
            ),
            InputField("name", "Demo coupon name", required=True),
            InputField(
                "confirm_persistent",
                "",
                "checkbox",
                required=True,
                help_text="I understand this disabled test coupon will be committed and remain until manually removed.",
            ),
        ),
        "Shopping.Coupon",
        "INSERT and commit after verifying Audit.AuditLog",
        "Shopping",
        "TRG_Coupon_Audit",
        "Audit.AuditLog",
        persistent=True,
    ),
}

AUDIT_TABLE_OPTIONS = (
    ("Shopping.Coupon", "Shopping.Coupon"),
    ("Sales.Payment", "Sales.Payment"),
    ("Sales.Order", "Sales.Order"),
)
QUERY_BENCHMARKS: dict[str, QueryBenchmarkSpec] = {
    "orders-by-status": QueryBenchmarkSpec(
        benchmark_id="orders-by-status",
        title="Orders by status (Sales.Order)",
        description="Return the 20 newest orders matching a status and creation-time threshold.",
        index_name="IX_Order_Status_CreatedAt",
        index_sql="CREATE NONCLUSTERED INDEX [IX_Order_Status_CreatedAt] ON [Sales].[Order] ([status], [created_at] DESC) INCLUDE ([order_number], [total_price])",
        index_columns=(("status", False), ("created_at", True)),
        included_columns=("order_number", "total_price"),
        table_name="Sales.Order",
        query_sql="SELECT TOP (20) order_id, order_number, status, total_price, created_at FROM [Sales].[Order] WHERE status = ? AND created_at >= ? ORDER BY created_at DESC",
        fields=(
            InputField(
                "status",
                "Order status",
                "select",
                required=True,
                options=ORDER_STATUSES,
            ),
            InputField(
                "from_date",
                "Created on/after",
                "datetime-local",
                help_text="Optional; defaults to 1900-01-01.",
            ),
        ),
        cost_setup_sql="""CREATE TABLE #QueryOptimizationCost (
    row_id BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
    status VARCHAR(20) NOT NULL,
    created_at DATETIME2 NOT NULL,
    order_number VARCHAR(50) NOT NULL,
    total_price DECIMAL(12,2) NOT NULL
)""",
        cost_index_sql="CREATE NONCLUSTERED INDEX [IX_Order_Status_CreatedAt] ON #QueryOptimizationCost ([status], [created_at] DESC) INCLUDE ([order_number], [total_price])",
        cost_insert_sql=""";WITH Numbered AS (
    SELECT TOP (10000) CONVERT(INT, ROW_NUMBER() OVER (ORDER BY (SELECT NULL))) AS n
    FROM sys.all_objects AS a CROSS JOIN sys.all_objects AS b
)
INSERT INTO #QueryOptimizationCost (status, created_at, order_number, total_price)
SELECT CASE n % 8 WHEN 0 THEN 'Pending' WHEN 1 THEN 'Paid' WHEN 2 THEN 'Preparing' WHEN 3 THEN 'Shipped' WHEN 4 THEN 'Delivered' WHEN 5 THEN 'Cancelled' WHEN 6 THEN 'Returned' ELSE 'Refunded' END,
       DATEADD(SECOND, n, CONVERT(DATETIME2, '2020-01-01')),
       CONCAT('COST-', n),
       CONVERT(DECIMAL(12,2), n % 10000 / 100.0)
FROM Numbered;
SELECT @@ROWCOUNT AS rows_inserted;""",
    ),
    "variant-sales-summary": QueryBenchmarkSpec(
        benchmark_id="variant-sales-summary",
        title="Variant sales summary (Sales.OrderItem)",
        description="Aggregate units and sales value for one product variant.",
        index_name="IX_OrderItem_VariantId",
        index_sql="CREATE NONCLUSTERED INDEX [IX_OrderItem_VariantId] ON [Sales].[OrderItem] ([variant_id]) INCLUDE ([quantity], [total_price])",
        index_columns=(("variant_id", False),),
        included_columns=("quantity", "total_price"),
        table_name="Sales.OrderItem",
        query_sql="SELECT COUNT(*), SUM(quantity), SUM(total_price) FROM [Sales].[OrderItem] WHERE variant_id = ?",
        fields=(InputField("variant_id", "Variant ID", "number", required=True),),
        cost_setup_sql="""CREATE TABLE #QueryOptimizationCost (
    row_id BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
    variant_id BIGINT NOT NULL,
    quantity INT NOT NULL,
    total_price DECIMAL(12,2) NOT NULL
)""",
        cost_index_sql="CREATE NONCLUSTERED INDEX [IX_OrderItem_VariantId] ON #QueryOptimizationCost ([variant_id]) INCLUDE ([quantity], [total_price])",
        cost_insert_sql=""";WITH Numbered AS (
    SELECT TOP (10000) CONVERT(INT, ROW_NUMBER() OVER (ORDER BY (SELECT NULL))) AS n
    FROM sys.all_objects AS a CROSS JOIN sys.all_objects AS b
)
INSERT INTO #QueryOptimizationCost (variant_id, quantity, total_price)
SELECT CONVERT(BIGINT, n % 1000 + 1),
       n % 5 + 1,
       CONVERT(DECIMAL(12,2), n % 10000 / 100.0)
FROM Numbered;
SELECT @@ROWCOUNT AS rows_inserted;""",
    ),
    "audit-record-history": QueryBenchmarkSpec(
        benchmark_id="audit-record-history",
        title="Audit history for one record",
        description="Return the latest audit entries for one allowlisted table and record ID.",
        index_name="IX_AuditLog_Table_Record",
        index_sql="CREATE NONCLUSTERED INDEX [IX_AuditLog_Table_Record] ON [Audit].[AuditLog] ([table_name], [record_id], [changed_at] DESC, [audit_id] DESC) INCLUDE ([operation])",
        index_columns=(
            ("table_name", False),
            ("record_id", False),
            ("changed_at", True),
            ("audit_id", True),
        ),
        included_columns=("operation",),
        table_name="Audit.AuditLog",
        query_sql="SELECT TOP (20) audit_id, table_name, record_id, operation, changed_at FROM [Audit].[AuditLog] WHERE table_name = ? AND record_id = ? ORDER BY changed_at DESC, audit_id DESC",
        fields=(
            InputField(
                "table_name",
                "Audited table",
                "select",
                required=True,
                options=AUDIT_TABLE_OPTIONS,
            ),
            InputField("record_id", "Record ID", "number", required=True),
        ),
        cost_setup_sql="""CREATE TABLE #QueryOptimizationCost (
    row_id BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
    table_name NVARCHAR(128) NOT NULL,
    record_id BIGINT NOT NULL,
    changed_at DATETIME2 NOT NULL,
    audit_id BIGINT NOT NULL,
    operation VARCHAR(6) NOT NULL
)""",
        cost_index_sql="CREATE NONCLUSTERED INDEX [IX_AuditLog_Table_Record] ON #QueryOptimizationCost ([table_name], [record_id], [changed_at] DESC, [audit_id] DESC) INCLUDE ([operation])",
        cost_insert_sql=""";WITH Numbered AS (
    SELECT TOP (10000) CONVERT(INT, ROW_NUMBER() OVER (ORDER BY (SELECT NULL))) AS n
    FROM sys.all_objects AS a CROSS JOIN sys.all_objects AS b
)
INSERT INTO #QueryOptimizationCost (table_name, record_id, changed_at, audit_id, operation)
SELECT CASE n % 3 WHEN 0 THEN N'Sales.Order' WHEN 1 THEN N'Sales.Payment' ELSE N'Shopping.Coupon' END,
       CONVERT(BIGINT, n % 1000 + 1),
       DATEADD(SECOND, n, CONVERT(DATETIME2, '2020-01-01')),
       CONVERT(BIGINT, n),
       CASE n % 3 WHEN 0 THEN 'INSERT' WHEN 1 THEN 'UPDATE' ELSE 'DELETE' END
FROM Numbered;
SELECT @@ROWCOUNT AS rows_inserted;""",
    ),
}
QUERY_JOBS = {
    "main": (
        "products",
        "orders",
        "coupons",
        "comments",
        "shipments",
        "categories",
        "payments",
    ),
    "telemetry": ("sessions", "events", "event-summary"),
}
DATABASE_SELECTOR_KEYS = ("main", "telemetry")
PROCEDURE_JOBS = (
    "get-orders-by-status",
    "update-variant-stock",
    "insert-phone-number",
    "delete-person",
    "order-details-view",
)
COMMITTABLE_PROCEDURE_JOBS = frozenset(
    {"update-variant-stock", "insert-phone-number", "delete-person"}
)
MAIN_TRIGGER_JOBS = (
    "coupon-code-trigger",
    "comment-purchase-trigger",
    "refund-trigger",
    "shipment-item-trigger",
    "person-soft-delete-trigger",
)
TRIGGER_JOBS = {"main": MAIN_TRIGGER_JOBS, "log": ("log-update-trigger",)}
AUDIT_JOBS = ("audit-logs", "audit-demo-coupon")
AUDIT_LOG_SELECT = """SELECT audit_id, table_name, record_id, operation, changed_by,
       changed_at, old_values, new_values
FROM Audit.AuditLog
WHERE (:table_name IS NULL OR table_name = :table_name)
  AND (:record_id IS NULL OR record_id = :record_id)
  AND (:operation IS NULL OR operation = :operation)
ORDER BY changed_at DESC, audit_id DESC
OFFSET :offset ROWS FETCH NEXT :limit ROWS ONLY"""
AUDIT_LOG_COUNT = """SELECT COUNT_BIG(*) FROM Audit.AuditLog
WHERE (:table_name IS NULL OR table_name = :table_name)
  AND (:record_id IS NULL OR record_id = :record_id)
  AND (:operation IS NULL OR operation = :operation)"""

_SQL_CAPTURE: ContextVar[list[dict[str, Any]] | None] = ContextVar(
    "database_demo_sql_capture", default=None
)
_SENSITIVE_INPUT_VALUES: ContextVar[frozenset[str]] = ContextVar(
    "database_demo_sensitive_inputs", default=frozenset()
)


def _json_value(value: Any, key: str | None = None) -> Any:
    if key and SENSITIVE_KEY.search(key):
        return REDACTED
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, bytes):
        return "[binary data]"
    if isinstance(value, dict):
        return {str(k): _json_value(v, str(k)) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_json_value(item) for item in value]
    if value is None or isinstance(value, str | int | float | bool):
        return value
    return str(value)


def redact_audit_json(raw_value: str | None) -> str | None:
    if raw_value is None:
        return None
    try:
        return json.dumps(
            _json_value(json.loads(raw_value)), ensure_ascii=False, indent=2
        )
    except TypeError, ValueError:
        return "[audit JSON unavailable]"


def _parameter_value(value: Any, key: str) -> Any:
    if SENSITIVE_KEY.search(key):
        return REDACTED
    if isinstance(value, str) and any(
        sensitive.casefold() in value.casefold()
        for sensitive in _SENSITIVE_INPUT_VALUES.get()
    ):
        return REDACTED
    return _json_value(value, key)


def _parameter_rows(parameters: Any, context: Any) -> Any:
    if isinstance(parameters, dict):
        return {
            str(key): _parameter_value(value, str(key))
            for key, value in parameters.items()
        }
    if (
        isinstance(parameters, (list, tuple))
        and parameters
        and isinstance(parameters[0], (list, tuple, dict))
    ):
        return [_parameter_rows(item, context) for item in parameters[:5]]
    position_names = getattr(getattr(context, "compiled", None), "positiontup", None)
    if isinstance(parameters, (list, tuple)) and position_names:
        return {
            str(name): _parameter_value(value, str(name))
            for name, value in zip(position_names, parameters, strict=False)
        }
    if isinstance(parameters, (list, tuple)):
        return {
            f"parameter_{index + 1}": _parameter_value(value, f"parameter_{index + 1}")
            for index, value in enumerate(parameters)
        }
    return _json_value(parameters)


def _before_cursor_execute(
    connection: Any,
    cursor: Any,
    statement: str,
    parameters: Any,
    context: Any,
    executemany: bool,
) -> None:
    del connection, cursor
    capture = _SQL_CAPTURE.get()
    if capture is not None:
        capture.append(
            {
                "sql": statement,
                "parameters": _parameter_rows(parameters, context),
                "executemany": executemany,
            }
        )


for _engine in (main_engine, telemetry_engine, log_engine):
    event.listen(_engine.sync_engine, "before_cursor_execute", _before_cursor_execute)


def get_target(database_key: str) -> DatabaseTarget | None:
    return DATABASES.get(database_key)


async def trigger_example_inputs(database_key: str, job_id: str) -> dict[str, str]:
    """Return existing, eligible IDs for the selected trigger demo."""
    target = get_target(database_key)
    if target is None or job_id not in TRIGGER_JOBS.get(database_key, ()):
        return {}

    try:
        async with target.session_factory() as session:
            await _reset_person_context(session, database_key)
            actual_name = await session.scalar(text("SELECT DB_NAME()"))
            if actual_name != target.name:
                await session.rollback()
                return {}

            examples: dict[str, str] = {}
            if job_id == "coupon-code-trigger":
                coupon_id = await session.scalar(
                    select(Coupon.coupon_id)
                    .join(CouponUsage, CouponUsage.coupon_id == Coupon.coupon_id)
                    .order_by(Coupon.coupon_id)
                    .limit(1)
                )
                if coupon_id is not None:
                    examples["coupon_id"] = str(coupon_id)
                    for _ in range(5):
                        new_code = f"TRG-{secrets.token_hex(3).upper()}"
                        collision = await session.scalar(
                            select(Coupon.coupon_id).where(Coupon.code == new_code)
                        )
                        if collision is None:
                            examples["new_code"] = new_code
                            break
            elif job_id == "comment-purchase-trigger":
                comment_id = await session.scalar(
                    select(Comment.comment_id).order_by(Comment.comment_id).limit(1)
                )
                if comment_id is not None:
                    item_row = (
                        await session.execute(
                            select(
                                OrderItem.order_item_id,
                                OrderItem.variant_id,
                                Order.person_id,
                            )
                            .join(Order, Order.order_id == OrderItem.order_id)
                            .where(Order.status == "Delivered")
                            .where(
                                ~select(Comment.comment_id)
                                .where(
                                    Comment.order_item_id == OrderItem.order_item_id,
                                    Comment.comment_id != comment_id,
                                )
                                .exists()
                            )
                            .order_by(OrderItem.order_item_id)
                            .limit(1)
                        )
                    ).first()
                    if item_row is not None:
                        order_item_id, item_variant_id, order_person_id = item_row
                        mismatch = (
                            await session.execute(
                                select(Person.person_id, ProductVariant.variant_id)
                                .where(
                                    or_(
                                        Person.person_id != order_person_id,
                                        ProductVariant.variant_id != item_variant_id,
                                    )
                                )
                                .where(
                                    ~select(Comment.comment_id)
                                    .where(
                                        Comment.person_id == Person.person_id,
                                        Comment.variant_id == ProductVariant.variant_id,
                                        Comment.comment_id != comment_id,
                                    )
                                    .exists()
                                )
                                .order_by(Person.person_id, ProductVariant.variant_id)
                                .limit(1)
                            )
                        ).first()
                        if mismatch is not None:
                            examples.update(
                                {
                                    "comment_id": str(comment_id),
                                    "order_item_id": str(order_item_id),
                                    "person_id": str(mismatch.person_id),
                                    "variant_id": str(mismatch.variant_id),
                                }
                            )
            elif job_id == "refund-trigger":
                refund = aliased(Payment)
                charge = (
                    await session.execute(
                        select(Payment.payment_id, Payment.amount)
                        .where(
                            Payment.type == "Charge",
                            Payment.status.in_(("Succeeded", "Refunded")),
                        )
                        .where(
                            ~select(refund.payment_id)
                            .where(refund.parent_payment_id == Payment.payment_id)
                            .exists()
                        )
                        .order_by(Payment.payment_id)
                        .limit(1)
                    )
                ).first()
                if charge is not None:
                    examples["charge_id"] = str(charge.payment_id)
                    examples["refund_amount"] = str(
                        Decimal(charge.amount) + Decimal("0.01")
                    )
            elif job_id == "shipment-item-trigger":
                pair = (
                    await session.execute(
                        select(
                            Shipment.shipment_id,
                            OrderItem.order_item_id,
                            OrderItem.quantity,
                        )
                        .select_from(Shipment)
                        .join(OrderItem, Shipment.order_id != OrderItem.order_id)
                        .where(
                            ~select(ShipmentItem.shipment_item_id)
                            .where(
                                ShipmentItem.shipment_id == Shipment.shipment_id,
                                ShipmentItem.order_item_id == OrderItem.order_item_id,
                            )
                            .exists()
                        )
                        .order_by(Shipment.shipment_id, OrderItem.order_item_id)
                        .limit(1)
                    )
                ).first()
                if pair is not None:
                    examples.update(
                        {
                            "shipment_id": str(pair.shipment_id),
                            "order_item_id": str(pair.order_item_id),
                            "quantity": str(pair.quantity),
                        }
                    )
            elif job_id == "person-soft-delete-trigger":
                person_id = await session.scalar(
                    select(Person.person_id)
                    .where(Person.status != "Deleted")
                    .order_by(Person.person_id)
                    .limit(1)
                )
                if person_id is not None:
                    examples["person_id"] = str(person_id)
            elif job_id == "log-update-trigger":
                log_id = await session.scalar(
                    select(Log.log_id).order_by(Log.log_id).limit(1)
                )
                if log_id is not None:
                    examples.update(
                        {"log_id": str(log_id), "new_message": "Trigger test"}
                    )

            await session.rollback()
            return examples
    except SQLAlchemyError as exc:
        logger.info(
            "Could not load trigger example inputs",
            extra={
                "event": "database_demo.trigger_examples_unavailable",
                "context": {
                    "database": target.name,
                    "job": job_id,
                    "exception_type": type(exc).__name__,
                },
            },
        )
        return {}


def fields_for(job_id: str) -> tuple[InputField, ...]:
    spec = JOB_SPECS.get(job_id)
    return spec.fields if spec else ()


def _positive_int(raw: Any, label: str) -> int:
    try:
        value = int(str(raw))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be a whole number.") from exc
    if value < 1 or value > 9_223_372_036_854_775_807:
        raise ValueError(f"{label} must be a positive database ID.")
    return value


def _nonnegative_int(raw: Any, label: str, maximum: int) -> int:
    try:
        value = int(str(raw))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be a whole number.") from exc
    if value < 0 or value > maximum:
        raise ValueError(f"{label} must be between 0 and {maximum}.")
    return value


def _page_number(raw: Any) -> int:
    try:
        page = int(str(raw or "1"))
    except (TypeError, ValueError) as exc:
        raise ValueError("Page must be a whole number.") from exc
    if not 1 <= page <= MAX_PAGE:
        raise ValueError(f"Page must be between 1 and {MAX_PAGE}.")
    return page


def parse_job_inputs(spec: JobSpec, raw: Any) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for field in spec.fields:
        incoming = raw.get(field.name, field.default)
        value = str(incoming or "").strip()
        if field.input_type == "checkbox":
            values[field.name] = incoming in ("yes", "on", "true", True)
            if field.required and not values[field.name]:
                raise ValueError(field.help_text or "Confirmation is required.")
            continue
        if not value:
            if field.required:
                raise ValueError(f"{field.label} is required.")
            values[field.name] = None
            continue
        if field.input_type == "number":
            if field.name == "page":
                values[field.name] = _page_number(value)
            elif field.name == "stock":
                values[field.name] = _nonnegative_int(value, field.label, 2_147_483_647)
            elif field.name == "quantity":
                values[field.name] = _positive_int(value, field.label)
            elif field.name == "refund_amount":
                try:
                    values[field.name] = Decimal(value)
                except InvalidOperation as exc:
                    raise ValueError(
                        "Refund amount must be a valid decimal amount."
                    ) from exc
            else:
                values[field.name] = _positive_int(value, field.label)
            continue
        if field.input_type == "datetime-local":
            try:
                values[field.name] = datetime.fromisoformat(value)
            except ValueError as exc:
                raise ValueError(
                    f"{field.label} is not a valid date and time."
                ) from exc
            continue
        if field.input_type == "select":
            allowed = {option[0] for option in field.options}
            if value not in allowed:
                raise ValueError(f"Choose a valid value for {field.label.lower()}.")
            values[field.name] = value
            continue
        if len(value) > 500:
            raise ValueError(f"{field.label} must be 500 characters or fewer.")
        values[field.name] = value
    if (
        values.get("date_from")
        and values.get("date_to")
        and values["date_from"] > values["date_to"]
    ):
        raise ValueError("Started after must be earlier than started before.")
    if values.get("search") is not None and len(values["search"]) > 100:
        raise ValueError("Product search must be 100 characters or fewer.")
    if values.get("new_code") is not None and not re.fullmatch(
        r"[A-Za-z0-9_-]{1,50}", values["new_code"]
    ):
        raise ValueError(
            "The attempted coupon code can contain only letters, numbers, hyphens, and underscores."
        )
    if values.get("new_message") is not None and not values["new_message"]:
        raise ValueError("Enter a message for the attempted update.")
    if values.get("calling_code") is not None and not re.fullmatch(
        r"[0-9]{1,3}", values["calling_code"]
    ):
        raise ValueError("Calling code must contain 1 to 3 digits.")
    if values.get("phone_number") is not None and not re.fullmatch(
        r"[0-9]{1,20}", values["phone_number"]
    ):
        raise ValueError("Phone number must contain 1 to 20 digits.")
    if values.get("refund_amount") is not None:
        try:
            amount = Decimal(str(raw.get("refund_amount")))
        except InvalidOperation as exc:
            raise ValueError("Refund amount must be a valid decimal amount.") from exc
        if not amount.is_finite() or amount <= 0 or amount > Decimal("9999999999.99"):
            raise ValueError(
                "Refund amount must be greater than zero and within the SQL Server amount range."
            )
        if int(amount.as_tuple().exponent) < -2:
            raise ValueError("Refund amount must have at most two decimal places.")
        values["refund_amount"] = amount
    if values.get("code") is not None and not re.fullmatch(
        r"DBDEMO-[A-Z0-9][A-Z0-9-]{0,42}", values["code"]
    ):
        raise ValueError("Use a unique uppercase code beginning with DBDEMO-.")
    if values.get("name") is not None and not values["name"]:
        raise ValueError("Demo coupon name is required.")
    if values.get("name") is not None and len(values["name"]) > 150:
        raise ValueError("Demo coupon name must be 150 characters or fewer.")
    return values


def _database_key_for_job(job_id: str) -> str | None:
    spec = JOB_SPECS.get(job_id)
    return spec.database if spec else None


async def _reset_person_context(
    session: AsyncSession | AsyncConnection, database_key: str
) -> None:
    if database_key == "main":
        await session.execute(text("EXEC sp_set_session_context N'person_id', NULL"))


async def _clear_person_context(
    session: AsyncSession | AsyncConnection, database_key: str
) -> None:
    if database_key != "main":
        return
    try:
        if session.in_transaction():
            await session.rollback()
        await session.execute(text("EXEC sp_set_session_context N'person_id', NULL"))
        await session.commit()
    except SQLAlchemyError as exc:
        logger.error(
            "Unable to clear database demo session context",
            extra={
                "event": "database_demo.session_context_reset_failed",
                "context": {"exception_type": type(exc).__name__},
            },
        )
        await session.rollback()


async def _check_object(session: AsyncSession, spec: JobSpec) -> bool:
    if spec.object_type is not None:
        object_type = {"procedure": "P", "view": "V"}.get(spec.object_type)
        if (
            object_type is None
            or not spec.object_schema
            or not spec.object_name
            or not spec.object_signature
        ):
            return False
        result = await session.execute(
            text("""SELECT o.object_id, OBJECT_DEFINITION(o.object_id), prm.name
FROM sys.objects AS o
JOIN sys.schemas AS s ON s.schema_id = o.schema_id
LEFT JOIN sys.parameters AS prm ON prm.object_id = o.object_id
WHERE o.type = :object_type AND s.name = :schema_name AND o.name = :object_name"""),
            {
                "object_type": object_type,
                "schema_name": spec.object_schema,
                "object_name": spec.object_name,
            },
        )
        rows = result.all()
        if not rows:
            return False
        definition = str(rows[0][1] or "").casefold()
        if spec.object_signature.casefold() not in definition:
            return False
        parameters = {str(row[2]).casefold() for row in rows if row[2] is not None}
        if not all(
            parameter.casefold() in parameters for parameter in spec.object_parameters
        ):
            return False
        if spec.required_trigger_job:
            trigger_spec = JOB_SPECS.get(spec.required_trigger_job)
            return trigger_spec is not None and await _check_object(
                session, trigger_spec
            )
        return True
    if not spec.trigger_schema or not spec.trigger_name:
        return False
    result = await session.execute(
        text("""SELECT t.is_disabled
FROM sys.triggers AS t
JOIN sys.objects AS o ON o.object_id = t.object_id
JOIN sys.schemas AS s ON s.schema_id = o.schema_id
JOIN sys.tables AS parent_table ON parent_table.object_id = t.parent_id
JOIN sys.schemas AS parent_schema ON parent_schema.schema_id = parent_table.schema_id
WHERE s.name = :schema_name AND o.name = :trigger_name
  AND parent_schema.name = :table_schema AND parent_table.name = :table_name
  AND CHARINDEX(:signature, OBJECT_DEFINITION(t.object_id)) > 0"""),
        {
            "schema_name": spec.trigger_schema,
            "trigger_name": spec.trigger_name,
            "table_schema": spec.table.split(".")[0]
            if spec.table and "." in spec.table
            else "dbo",
            "table_name": spec.table.split(".")[-1].split(" ")[0] if spec.table else "",
            "signature": spec.trigger_signature or "",
        },
    )
    row = result.first()
    return bool(row is not None and not row[0])


async def _audit_available(session: AsyncSession) -> bool:
    return bool(
        await session.scalar(
            text("""SELECT COUNT_BIG(*) FROM sys.tables AS t
JOIN sys.schemas AS s ON s.schema_id = t.schema_id
WHERE s.name = :schema_name AND t.name = :table_name"""),
            {"schema_name": "Audit", "table_name": "AuditLog"},
        )
    )


def _jobs_for(database_key: str, section: str) -> list[str]:
    if section == "queries":
        return list(QUERY_JOBS.get(database_key, ()))
    if section == "procedures":
        return list(PROCEDURE_JOBS) if database_key == "main" else []
    if section == "triggers":
        return list(TRIGGER_JOBS.get(database_key, ()))
    if section == "audit":
        return list(AUDIT_JOBS) if database_key == "main" else []
    return []


async def inspect_database(database_key: str, section: str) -> dict[str, Any]:
    target = get_target(database_key)
    if target is None:
        return {
            "connected": False,
            "database_name": "",
            "jobs": [],
            "message": "Choose a configured database.",
        }
    try:
        async with target.session_factory() as session:
            await _reset_person_context(session, database_key)
            actual_name = await session.scalar(text("SELECT DB_NAME()"))
            if actual_name != target.name:
                await session.rollback()
                return {
                    "connected": False,
                    "database_name": target.name,
                    "jobs": [],
                    "message": "The configured connection resolved to an unexpected database.",
                }
            jobs: list[str] = []
            for job_id in _jobs_for(database_key, section):
                spec = JOB_SPECS[job_id]
                if section == "audit":
                    available = await _audit_available(session)
                    if job_id == "audit-demo-coupon":
                        available = available and await _check_object(session, spec)
                else:
                    available = (
                        await _check_object(session, spec)
                        if section in {"procedures", "triggers"}
                        else True
                    )
                if available:
                    jobs.append(job_id)
            await session.rollback()
            return {
                "connected": True,
                "database_name": target.name,
                "jobs": jobs,
                "message": "",
            }
    except SQLAlchemyError as exc:
        logger.error(
            "Database demo connection or catalog check failed",
            extra={
                "event": "database_demo.inspect_failed",
                "context": {
                    "database": target.name,
                    "exception_type": type(exc).__name__,
                },
            },
        )
        return {
            "connected": False,
            "database_name": target.name,
            "jobs": [],
            "message": "Database unavailable or catalog metadata could not be read.",
        }


async def _benchmark_index_state(
    session: AsyncSession | AsyncConnection, spec: QueryBenchmarkSpec
) -> tuple[bool, bool, bool]:
    result = await session.execute(
        text("""SELECT i.is_disabled, i.is_unique, i.is_primary_key,
       i.is_unique_constraint, i.has_filter, i.is_hypothetical,
       ic.key_ordinal, ic.is_included_column, c.name, ic.is_descending_key
FROM sys.indexes AS i
JOIN sys.tables AS t ON t.object_id = i.object_id
JOIN sys.schemas AS s ON s.schema_id = t.schema_id
LEFT JOIN sys.index_columns AS ic
  ON ic.object_id = i.object_id AND ic.index_id = i.index_id
  AND (ic.key_ordinal > 0 OR ic.is_included_column = 1)
LEFT JOIN sys.columns AS c ON c.object_id = ic.object_id AND c.column_id = ic.column_id
WHERE s.name = :schema_name AND t.name = :table_name
  AND i.name = :index_name AND i.type = 2
ORDER BY CASE WHEN ic.key_ordinal > 0 THEN 0 ELSE 1 END, ic.key_ordinal, c.column_id"""),
        {
            "schema_name": spec.table_name.split(".")[0],
            "table_name": spec.table_name.split(".")[1],
            "index_name": spec.index_name,
        },
    )
    rows = result.all()
    if not rows:
        return False, False, False
    disabled = bool(rows[0][0])
    keys = tuple(
        (str(row[8]), bool(row[9]))
        for row in rows
        if row[6] is not None and row[7] == 0
    )
    included = {str(row[8]) for row in rows if row[7] == 1 and row[8] is not None}
    definition_matches = (
        keys == spec.index_columns
        and included == set(spec.included_columns)
        and not bool(rows[0][1])
        and not bool(rows[0][2])
        and not bool(rows[0][3])
        and not bool(rows[0][4])
        and not bool(rows[0][5])
    )
    return True, disabled, definition_matches


async def _benchmark_index_size(
    session: AsyncSession | AsyncConnection, spec: QueryBenchmarkSpec
) -> int | None:
    schema_name, table_name = spec.table_name.split(".", 1)
    try:
        size_bytes = await session.scalar(
            text("""SELECT SUM(ps.used_page_count) * 8192
FROM sys.dm_db_partition_stats AS ps
JOIN sys.tables AS t ON t.object_id = ps.object_id
JOIN sys.schemas AS s ON s.schema_id = t.schema_id
JOIN sys.indexes AS i ON i.object_id = ps.object_id AND i.index_id = ps.index_id
WHERE s.name = :schema_name AND t.name = :table_name AND i.name = :index_name"""),
            {
                "schema_name": schema_name,
                "table_name": table_name,
                "index_name": spec.index_name,
            },
        )
    except SQLAlchemyError as exc:
        logger.warning(
            "Query benchmark index size is unavailable",
            extra={
                "event": "database_demo.benchmark_index_size_failed",
                "context": {
                    "index": spec.index_name,
                    "exception_type": type(exc).__name__,
                },
            },
        )
        await session.rollback()
        return None
    return int(size_bytes) if size_bytes is not None else None


async def inspect_query_benchmarks() -> dict[str, Any]:
    target = DATABASES["main"]
    try:
        async with target.session_factory() as session:
            await _reset_person_context(session, "main")
            actual_name = await session.scalar(text("SELECT DB_NAME()"))
            if actual_name != target.name:
                await session.rollback()
                return {
                    "connected": False,
                    "database_name": target.name,
                    "available": {},
                    "index_sizes": {},
                    "message": "The Main connection resolved to an unexpected database.",
                }
            available: dict[str, bool] = {}
            index_sizes: dict[str, int | None] = {}
            for benchmark_id, spec in QUERY_BENCHMARKS.items():
                exists, disabled, definition_matches = await _benchmark_index_state(
                    session, spec
                )
                available[benchmark_id] = exists and not disabled and definition_matches
                index_sizes[benchmark_id] = await _benchmark_index_size(session, spec)
            await session.rollback()
            message = ""
            if not all(available.values()):
                message = "A required benchmark index is missing, disabled, or differs from the expected definition."
            return {
                "connected": True,
                "database_name": target.name,
                "available": available,
                "index_sizes": index_sizes,
                "message": message,
            }
    except SQLAlchemyError as exc:
        logger.error(
            "Query benchmark metadata check failed",
            extra={
                "event": "database_demo.benchmark_inspect_failed",
                "context": {
                    "database": target.name,
                    "exception_type": type(exc).__name__,
                },
            },
        )
        return {
            "connected": False,
            "database_name": target.name,
            "available": {},
            "index_sizes": {},
            "message": "Database unavailable or index metadata could not be read.",
        }


def parse_benchmark_inputs(spec: QueryBenchmarkSpec, raw: Any) -> dict[str, Any]:
    job = JobSpec(
        job_id=spec.benchmark_id,
        section="optimization",
        database="main",
        title=spec.title,
        description=spec.description,
        operation="",
        source="",
        fields=spec.fields,
    )
    return parse_job_inputs(job, raw)


def _safe_row(data: dict[str, Any]) -> dict[str, Any]:
    return {key: _json_value(value, key) for key, value in data.items()}


async def _run_query(
    session: AsyncSession, job_id: str, values: dict[str, Any]
) -> tuple[list[dict[str, Any]], int]:
    page = values.get("page") or 1
    if job_id == "products":
        rows, total = await list_products(
            session,
            search=values.get("search"),
            sort=values.get("sort") or "newest",
            page=page,
            limit=PAGE_SIZE,
        )
        return [
            _safe_row(
                {
                    "product_id": product.product_id,
                    "name": product.name,
                    "starting_price": starting_price,
                    "base_price": base_price,
                    "average_rating": average_rating,
                    "approved_reviews": review_count,
                    "is_active": product.is_active,
                }
            )
            for product, starting_price, base_price, _, average_rating, review_count in rows
        ], total
    if job_id == "orders":
        rows, total = await list_orders(
            session, status=values.get("status") or None, page=page, limit=PAGE_SIZE
        )
        return [
            _safe_row(
                {
                    "order_id": row.order_id,
                    "order_number": row.order_number,
                    "status": row.status,
                    "total_price": row.total_price,
                    "created_at": row.created_at,
                }
            )
            for row in rows
        ], total
    if job_id == "coupons":
        active = values.get("active")
        is_active = None if active in (None, "") else active == "true"
        rows, total = await list_coupons(
            session, is_active=is_active, page=page, limit=PAGE_SIZE
        )
        return [
            _safe_row(
                {
                    "coupon_id": coupon.coupon_id,
                    "code": coupon.code,
                    "name": coupon.name,
                    "discount_type": coupon.discount_type,
                    "discount_value": coupon.discount_value,
                    "is_active": coupon.is_active,
                    "redemptions": count,
                }
            )
            for coupon, count in rows
        ], total
    if job_id == "comments":
        rows, total = await list_comments(
            session,
            product_id=values.get("product_id"),
            status=values.get("status") or "Approved",
            page=page,
            limit=PAGE_SIZE,
        )
        return [
            _safe_row(
                {
                    "comment_id": comment.comment_id,
                    "variant_id": variant.variant_id,
                    "rating": comment.rating,
                    "status": comment.status,
                    "verified_purchase": verified,
                    "created_at": comment.created_at,
                }
            )
            for comment, _, variant, verified in rows
        ], total
    if job_id == "shipments":
        rows, total = await list_shipments(
            session,
            order_id=values.get("order_id"),
            status=values.get("status") or None,
            page=page,
            limit=PAGE_SIZE,
        )
        return [
            _safe_row(
                {
                    "shipment_id": row.shipment_id,
                    "order_id": row.order_id,
                    "type": row.type,
                    "carrier": row.carrier,
                    "status": row.status,
                    "created_at": row.created_at,
                }
            )
            for row in rows
        ], total
    if job_id == "categories":
        rows = await list_categories(
            session, include_inactive=values.get("include_inactive") == "true"
        )
        return [
            _safe_row(
                {
                    "category_id": row.category_id,
                    "parent_id": row.parent_id,
                    "name": row.name,
                    "slug": row.slug,
                    "is_active": row.is_active,
                }
            )
            for row in rows[(page - 1) * PAGE_SIZE : page * PAGE_SIZE]
        ], len(rows)
    if job_id == "payments":
        rows, total = await list_payments(
            session,
            order_id=values.get("order_id"),
            status=values.get("status") or None,
            page=page,
            limit=PAGE_SIZE,
        )
        return [
            _safe_row(
                {
                    "payment_id": row.payment_id,
                    "order_id": row.order_id,
                    "type": row.type,
                    "method": row.method,
                    "status": row.status,
                    "amount": row.amount,
                    "installment_count": row.installment_count,
                    "created_at": row.created_at,
                }
            )
            for row in rows
        ], total
    if job_id == "events":
        rows, total = await list_events(
            session,
            event_type=values.get("event_type") or None,
            product_id=values.get("product_id"),
            page=page,
            limit=PAGE_SIZE,
        )
        return [
            _safe_row(
                {
                    "event_id": row.event_id,
                    "event_type": row.event_type,
                    "category_id": row.category_id,
                    "product_id": row.product_id,
                    "variant_id": row.variant_id,
                    "order_id": row.order_id,
                    "occurred_at": row.occurred_at,
                }
            )
            for row in rows
        ], total
    if job_id == "event-summary":
        statement = (
            select(
                TelemetryEvent.event_type,
                func.count(TelemetryEvent.event_id).label("event_count"),
                func.max(TelemetryEvent.occurred_at).label("latest_event_at"),
            )
            .group_by(TelemetryEvent.event_type)
            .order_by(
                func.count(TelemetryEvent.event_id).desc(),
                TelemetryEvent.event_type.asc(),
            )
            .limit(PAGE_SIZE)
        )
        rows = (await session.execute(statement)).mappings().all()
        return [_safe_row(dict(row)) for row in rows], len(rows)
    if job_id == "sessions":
        rows, total = await list_sessions(
            session,
            device_type=values.get("device_type") or None,
            date_from=values.get("date_from"),
            date_to=values.get("date_to"),
            page=page,
            limit=PAGE_SIZE,
        )
        return [
            _safe_row(
                {
                    "session_id": record.session_id,
                    "device_type": record.device_type,
                    "event_count": count,
                    "started_at": record.started_at,
                    "ended_at": record.ended_at,
                }
            )
            for record, count in rows
        ], total
    raise ValueError("That query job is not available.")


async def _audit_rows(
    session: AsyncSession, values: dict[str, Any]
) -> tuple[list[dict[str, Any]], int]:
    table_name = values.get("table_name") or None
    record_id = values.get("record_id")
    operation = values.get("operation") or None
    filters = {"table_name": table_name, "record_id": record_id, "operation": operation}
    total = int(await session.scalar(text(AUDIT_LOG_COUNT), filters) or 0)
    result = await session.execute(
        text(AUDIT_LOG_SELECT),
        {
            **filters,
            "offset": ((values.get("page") or 1) - 1) * PAGE_SIZE,
            "limit": PAGE_SIZE,
        },
    )
    records: list[dict[str, Any]] = []
    for row in result.mappings():
        item = {key: _json_value(value, key) for key, value in row.items()}
        item["old_values"] = redact_audit_json(row["old_values"])
        item["new_values"] = redact_audit_json(row["new_values"])
        records.append(item)
    return records, total


async def _run_procedure(
    session: AsyncSession, job_id: str, values: dict[str, Any]
) -> tuple[list[dict[str, Any]], int]:
    spec = JOB_SPECS[job_id]
    if not await _check_object(session, spec):
        raise ValueError(
            f"{spec.object_schema}.{spec.object_name} is unavailable or differs from its expected definition."
        )

    if job_id == "get-orders-by-status":
        result = await session.execute(
            text(
                "EXEC Sales.usp_GetOrdersByStatus @status = :status, @from = :from_date"
            ),
            {
                "status": values["status"],
                "from_date": values.get("from_date") or datetime(1900, 1, 1),
            },
        )
    elif job_id == "update-variant-stock":
        result = await session.execute(
            text(
                "EXEC Catalog.usp_UpdateVariantStock @variant_id = :variant_id, @stock = :stock"
            ),
            {"variant_id": values["variant_id"], "stock": values["stock"]},
        )
    elif job_id == "insert-phone-number":
        person_exists = await session.scalar(
            text("SELECT person_id FROM Account.Person WHERE person_id = :person_id"),
            {"person_id": values["person_id"]},
        )
        if person_exists is None:
            raise ValueError("The selected person does not exist.")
        duplicate = await session.scalar(
            text("""SELECT TOP (1) phone_id FROM Account.PhoneNumber
WHERE calling_code = :calling_code AND phone_number = :phone_number"""),
            {
                "calling_code": values["calling_code"],
                "phone_number": values["phone_number"],
            },
        )
        if duplicate is not None:
            raise ValueError(
                "That phone number is already registered; no procedure was called."
            )
        if values["is_primary"] == "1":
            primary_exists = await session.scalar(
                text("""SELECT TOP (1) phone_id FROM Account.PhoneNumber
WHERE person_id = :person_id AND is_primary = 1"""),
                {"person_id": values["person_id"]},
            )
            if primary_exists is not None:
                raise ValueError(
                    "This person already has a primary phone number; choose No."
                )
        result = await session.execute(
            text("""EXEC Account.usp_InsertPhoneNumber
    @person_id = :person_id,
    @calling_code = :calling_code,
    @phone_number = :phone_number,
    @is_primary = :is_primary"""),
            {
                "person_id": values["person_id"],
                "calling_code": values["calling_code"],
                "phone_number": values["phone_number"],
                "is_primary": values["is_primary"] == "1",
            },
        )
    elif job_id == "delete-person":
        person_status = await session.scalar(
            text("SELECT status FROM Account.Person WHERE person_id = :person_id"),
            {"person_id": values["person_id"]},
        )
        if person_status is None:
            raise ValueError("The selected person does not exist.")
        if person_status == "Deleted":
            raise ValueError("The selected person is already marked Deleted.")
        result = await session.execute(
            text("EXEC Account.usp_DeletePerson @person_id = :person_id"),
            {"person_id": values["person_id"]},
        )
    else:
        raise ValueError("That procedure is not available.")

    mappings = result.mappings()
    raw_rows = mappings.fetchmany(PAGE_SIZE + 1)
    if job_id == "delete-person" and (
        not raw_rows or raw_rows[0].get("status") != "Deleted"
    ):
        raise RuntimeError(
            "The procedure did not return the soft-deleted person; the transaction will be rolled back."
        )
    rows = [_safe_row(dict(row)) for row in raw_rows]
    limited = len(rows) > PAGE_SIZE
    return rows[:PAGE_SIZE], len(rows) if not limited else PAGE_SIZE + 1


async def _run_view(
    session: AsyncSession, job_id: str
) -> tuple[list[dict[str, Any]], int]:
    spec = JOB_SPECS[job_id]
    if not await _check_object(session, spec):
        raise ValueError(
            f"{spec.object_schema}.{spec.object_name} is unavailable or differs from its expected definition."
        )
    result = await session.execute(text(spec.operation))
    rows = [_safe_row(dict(row)) for row in result.mappings().fetchmany(PAGE_SIZE + 1)]
    limited = len(rows) > PAGE_SIZE
    return rows[:PAGE_SIZE], len(rows) if not limited else PAGE_SIZE + 1


async def _run_soft_delete_trigger(
    session: AsyncSession, values: dict[str, Any]
) -> list[dict[str, Any]]:
    spec = JOB_SPECS["person-soft-delete-trigger"]
    if not await _check_object(session, spec):
        raise ValueError(
            "TRG_Person_SoftDelete is unavailable or differs from its expected definition."
        )
    person_id = values["person_id"]
    prior_status = await session.scalar(
        text("SELECT status FROM Account.Person WHERE person_id = :person_id"),
        {"person_id": person_id},
    )
    if prior_status is None:
        raise ValueError("The selected person does not exist.")
    if prior_status == "Deleted":
        raise ValueError("The selected person is already marked Deleted.")

    await session.execute(
        text("DELETE FROM Account.Person WHERE person_id = :person_id"),
        {"person_id": person_id},
    )
    resulting_status = await session.scalar(
        text("SELECT status FROM Account.Person WHERE person_id = :person_id"),
        {"person_id": person_id},
    )
    if resulting_status != "Deleted":
        raise RuntimeError("The soft-delete trigger did not set the Deleted status.")
    return [
        _safe_row(
            {
                "person_id": person_id,
                "status_before": prior_status,
                "status_after_trigger": resulting_status,
            }
        )
    ]


async def _run_negative_trigger(
    session: AsyncSession, job_id: str, values: dict[str, Any]
) -> None:
    spec = JOB_SPECS[job_id]
    if not await _check_object(session, spec):
        raise ValueError(
            f"{spec.trigger_name} is not present, enabled, or matching the expected live error signature."
        )
    if job_id == "coupon-code-trigger":
        coupon_id, new_code = values["coupon_id"], values["new_code"]
        coupon = await session.scalar(
            select(Coupon).where(Coupon.coupon_id == coupon_id)
        )
        if coupon is None:
            raise ValueError("The selected coupon does not exist.")
        if coupon.code == new_code:
            raise ValueError("The attempted code must differ from the current code.")
        used = await session.scalar(
            select(CouponUsage.coupon_usage_id)
            .where(CouponUsage.coupon_id == coupon_id)
            .limit(1)
        )
        if used is None:
            raise ValueError(
                "This coupon has no redemption; choose an existing used coupon."
            )
        collision = await session.scalar(
            select(Coupon.coupon_id).where(
                Coupon.code == new_code, Coupon.coupon_id != coupon_id
            )
        )
        if collision is not None:
            raise ValueError("The attempted code already belongs to another coupon.")
        await session.execute(
            update(Coupon).where(Coupon.coupon_id == coupon_id).values(code=new_code)
        )
        return
    if job_id == "comment-purchase-trigger":
        comment_id = values["comment_id"]
        order_item_id = values["order_item_id"]
        person_id = values["person_id"]
        variant_id = values["variant_id"]
        comment = await session.scalar(
            select(Comment).where(Comment.comment_id == comment_id)
        )
        if comment is None:
            raise ValueError("The selected comment does not exist.")
        item_order = (
            await session.execute(
                select(OrderItem, Order)
                .join(Order, Order.order_id == OrderItem.order_id)
                .where(
                    OrderItem.order_item_id == order_item_id,
                    Order.status == "Delivered",
                )
            )
        ).one_or_none()
        if item_order is None:
            raise ValueError("Choose an existing order item whose order is Delivered.")
        item, delivered_order = item_order[0], item_order[1]
        person_exists = await session.scalar(
            select(Person.person_id).where(Person.person_id == person_id)
        )
        variant_exists = await session.scalar(
            select(ProductVariant.variant_id).where(
                ProductVariant.variant_id == variant_id
            )
        )
        if person_exists is None or variant_exists is None:
            raise ValueError("Person ID and variant ID must refer to existing records.")
        if item.variant_id == variant_id and delivered_order.person_id == person_id:
            raise ValueError(
                "The selected person and variant match the delivered order item; change one value to create the expected mismatch."
            )
        duplicate_pair = await session.scalar(
            select(Comment.comment_id).where(
                Comment.person_id == person_id,
                Comment.variant_id == variant_id,
                Comment.comment_id != comment_id,
            )
        )
        if duplicate_pair is not None:
            raise ValueError(
                "Those person and variant values already belong to another comment."
            )
        duplicate_item = await session.scalar(
            select(Comment.comment_id).where(
                Comment.order_item_id == order_item_id, Comment.comment_id != comment_id
            )
        )
        if duplicate_item is not None:
            raise ValueError("That order item is already linked to another comment.")
        await session.execute(
            update(Comment)
            .where(Comment.comment_id == comment_id)
            .values(
                order_item_id=order_item_id, person_id=person_id, variant_id=variant_id
            )
        )
        return
    if job_id == "refund-trigger":
        charge = await session.scalar(
            select(Payment).where(Payment.payment_id == values["charge_id"])
        )
        if (
            charge is None
            or charge.type != "Charge"
            or charge.status not in {"Succeeded", "Refunded"}
        ):
            raise ValueError("Choose an existing paid Charge (Succeeded or Refunded).")
        refund_exists = await session.scalar(
            select(Payment.payment_id).where(
                Payment.parent_payment_id == charge.payment_id
            )
        )
        if refund_exists is not None:
            raise ValueError(
                "This Charge already has a refund; choose a Charge without a refund."
            )
        if values["refund_amount"] <= charge.amount:
            raise ValueError(
                "Refund amount must exceed the selected Charge amount to exercise error 50003."
            )
        await session.execute(
            insert(Payment).values(
                order_id=charge.order_id,
                parent_payment_id=charge.payment_id,
                type="Refund",
                method=charge.method,
                status="Succeeded",
                amount=values["refund_amount"],
                installment_count=1,
                paid_at=func.sysutcdatetime(),
            )
        )
        return
    if job_id == "shipment-item-trigger":
        shipment_id = values["shipment_id"]
        order_item_id = values["order_item_id"]
        shipment = await session.scalar(
            select(Shipment).where(Shipment.shipment_id == shipment_id)
        )
        item = await session.scalar(
            select(OrderItem).where(OrderItem.order_item_id == order_item_id)
        )
        if shipment is None or item is None:
            raise ValueError(
                "Shipment ID and order item ID must refer to existing records."
            )
        if shipment.order_id == item.order_id:
            raise ValueError(
                "Choose a shipment and order item from different orders to exercise error 50004."
            )
        already_present = await session.scalar(
            select(ShipmentItem.shipment_item_id).where(
                ShipmentItem.shipment_id == shipment_id,
                ShipmentItem.order_item_id == order_item_id,
            )
        )
        if already_present is not None:
            raise ValueError("That shipment/order-item pair already exists.")
        await session.execute(
            insert(ShipmentItem).values(
                shipment_id=shipment_id,
                order_item_id=order_item_id,
                quantity=values["quantity"],
            )
        )
        return
    if job_id == "log-update-trigger":
        log_id = values["log_id"]
        row = await session.scalar(select(Log).where(Log.log_id == log_id))
        if row is None:
            raise ValueError("The selected application log row does not exist.")
        await session.execute(
            update(Log)
            .where(Log.log_id == log_id)
            .values(message=values["new_message"])
        )
        return
    raise ValueError("That trigger job is not available.")


async def _run_audit_demo(
    session: AsyncSession, values: dict[str, Any], admin_person_id: int
) -> dict[str, Any]:
    spec = JOB_SPECS["audit-demo-coupon"]
    if not await _audit_available(session) or not await _check_object(session, spec):
        raise ValueError(
            "The live Audit.AuditLog table or enabled coupon audit trigger is unavailable; no coupon was created."
        )
    await session.execute(
        text("EXEC sp_set_session_context N'person_id', :person_id"),
        {"person_id": admin_person_id},
    )
    now = datetime.now(UTC).replace(tzinfo=None)
    coupon = Coupon(
        code=values["code"],
        name=values["name"],
        discount_type="Fixed Amount",
        discount_value=Decimal("1.00"),
        min_order_amount=Decimal("0.00"),
        usage_limit_per_person=1,
        valid_from=now,
        valid_until=now + timedelta(days=1),
        is_active=False,
    )
    session.add(coupon)
    await session.flush()
    result = await session.execute(
        text("""SELECT TOP (1) audit_id, table_name, record_id, operation, changed_by,
       changed_at, old_values, new_values
FROM Audit.AuditLog
WHERE table_name = :table_name AND record_id = :record_id AND operation = :operation
ORDER BY audit_id DESC"""),
        {
            "table_name": "Shopping.Coupon",
            "record_id": coupon.coupon_id,
            "operation": "INSERT",
        },
    )
    audit_row = result.mappings().first()
    if audit_row is None:
        raise ValueError(
            "The coupon audit trigger produced no Audit.AuditLog record; the coupon insert was rolled back."
        )
    item = {key: _json_value(value, key) for key, value in audit_row.items()}
    item["old_values"] = redact_audit_json(audit_row["old_values"])
    item["new_values"] = redact_audit_json(audit_row["new_values"])
    return {
        "coupon_id": coupon.coupon_id,
        "coupon_code": coupon.code,
        "audit_record": item,
    }


def _database_error(exc: Exception) -> tuple[int | None, str]:
    original = exc.orig if isinstance(exc, DBAPIError) else exc
    args = getattr(original, "args", ())
    parts = [str(arg) for arg in args] if args else [str(original)]
    combined = " ".join(parts)
    match = re.search(r"\((\d{4,5})\)", combined)
    if match is None:
        match = re.search(r"(?:error|number)\s+(\d{4,5})", combined, re.IGNORECASE)
    error_number = int(match.group(1)) if match else None
    message = parts[-1] if parts else "Database operation failed."
    message = re.sub(r"(?:\[[^\]]+\]){1,5}\s*", "", message).strip()
    message = re.sub(
        r"(password|token|secret)\s*=\s*[^;\s]+",
        r"\1=" + REDACTED,
        message,
        flags=re.IGNORECASE,
    )
    return error_number, (message[:600] or "Database operation failed.")


def _capture_token(capture: list[dict[str, Any]]) -> Token[list[dict[str, Any]] | None]:
    return _SQL_CAPTURE.set(capture)


def _restore_capture(token: Token[list[dict[str, Any]] | None]) -> None:
    _SQL_CAPTURE.reset(token)


async def run_job(
    database_key: str,
    job_id: str,
    values: dict[str, Any],
    *,
    admin_person_id: int | None = None,
    commit_changes: bool = False,
) -> dict[str, Any]:
    spec = JOB_SPECS.get(job_id)
    target = get_target(database_key)
    if spec is None or target is None or spec.database != database_key:
        return {
            "status": "blocked",
            "message": "That job is not available for the selected configured database.",
            "statements": [],
        }
    if commit_changes and job_id not in COMMITTABLE_PROCEDURE_JOBS:
        return {
            "status": "blocked",
            "message": "Commit changes is available only for the approved mutating stored procedures.",
            "statements": [],
        }

    availability = await inspect_database(database_key, spec.section)
    if not availability["connected"] or job_id not in availability["jobs"]:
        return {
            "status": "blocked",
            "message": "The required live database object is unavailable or disabled; no operation was run.",
            "statements": [],
        }

    capture: list[dict[str, Any]] = []
    capture_token = _capture_token(capture)
    sensitive_inputs = frozenset(
        str(values[field.name])
        for field in spec.fields
        if (field.input_type == "text" or field.sensitive) and values.get(field.name)
    )
    sensitive_token = _SENSITIVE_INPUT_VALUES.set(sensitive_inputs)
    started = perf_counter()
    output_rows: list[dict[str, Any]] = []
    total: int | None = None
    affected: int | None = None
    extra: dict[str, Any] = {}
    error_number: int | None = None
    error_message: str | None = None
    status = "success"
    message = "Operation completed."
    session: AsyncSession | None = None
    try:
        session = target.session_factory()
        await _reset_person_context(session, database_key)
        if job_id in QUERY_JOBS.get(database_key, ()):
            output_rows, total = await _run_query(session, job_id, values)
            message = f"Returned {len(output_rows)} row(s) from the real database."
        elif spec.section == "procedures":
            if job_id == "order-details-view":
                output_rows, total = await _run_view(session, job_id)
                message = f"View returned {len(output_rows)} row(s)."
            else:
                output_rows, total = await _run_procedure(session, job_id, values)
                message = f"Procedure returned {len(output_rows)} row(s)."
                if job_id in COMMITTABLE_PROCEDURE_JOBS:
                    if commit_changes:
                        await session.commit()
                        affected = len(output_rows)
                        message += " Procedure changes were committed to the configured database."
                    else:
                        message += " Procedure changes were rolled back; nothing was committed."
        elif job_id == "audit-logs":
            output_rows, total = await _audit_rows(session, values)
            message = f"Returned {len(output_rows)} audit record(s)."
        elif job_id == "audit-demo-coupon":
            if admin_person_id is None:
                raise ValueError(
                    "The authenticated administrator ID is unavailable; no coupon was created."
                )
            extra = await _run_audit_demo(session, values, admin_person_id)
            await session.commit()
            status = "success"
            message = "Audit trigger verified and the disabled demo coupon was committed. It remains in the database until manually removed."
            output_rows = [extra["audit_record"]]
            total = 1
            affected = 1
        elif spec.section == "triggers":
            if job_id == "person-soft-delete-trigger":
                output_rows = await _run_soft_delete_trigger(session, values)
                total = 1
                affected = 1
                await session.rollback()
                status = "expected"
                message = "PASS — DELETE invoked the soft-delete trigger and changed status to Deleted. The transaction was rolled back."
            else:
                try:
                    await _run_negative_trigger(session, job_id, values)
                except DBAPIError as exc:
                    error_number, error_message = _database_error(exc)
                    await session.rollback()
                    if error_number == spec.expected_error:
                        status = "expected"
                        message = f"PASS — operation rejected as expected with SQL Server error {error_number}. The transaction was rolled back."
                    else:
                        status = "fail"
                        message = "FAIL — SQL Server returned an unexpected error; the transaction was rolled back."
                else:
                    await session.rollback()
                    status = "fail"
                    message = "FAIL — the attempted operation was accepted. It was rolled back and no change was committed."
        else:
            raise ValueError("That job is not available.")
        if status == "success" and job_id != "audit-demo-coupon" and not commit_changes:
            await session.rollback()
    except ValueError as exc:
        if session is not None:
            await session.rollback()
        status = "blocked"
        message = str(exc)
    except Exception as exc:  # noqa: BLE001 - contain unexpected job failures at the HTTP boundary.
        if session is not None:
            await session.rollback()
        if isinstance(exc, DBAPIError):
            error_number, error_message = _database_error(exc)
            message = "Database operation failed."
        else:
            message = "The operation could not be completed. See the server log for a safe diagnostic event."
        status = "error"
        logger.error(
            "Database demo execution failed",
            extra={
                "event": "database_demo.execution_failed",
                "context": {
                    "database": target.name,
                    "job": job_id,
                    "exception_type": type(exc).__name__,
                    "error_number": error_number,
                },
            },
        )
    finally:
        try:
            if session is not None:
                await _clear_person_context(session, database_key)
                await session.close()
        finally:
            _restore_capture(capture_token)
            _SENSITIVE_INPUT_VALUES.reset(sensitive_token)
    finished = perf_counter()
    if error_number is not None and not error_message:
        error_message = "The database returned an error without a readable message."
    if error_message and status in {"expected", "fail", "error"}:
        if status == "expected":
            message += f" {error_message}"
        elif status == "fail":
            message += f" SQL Server error {error_number}: {error_message}"
    return {
        "status": status,
        "message": message,
        "error_number": error_number,
        "error_message": error_message,
        "execution_ms": round((finished - started) * 1000, 2),
        "rows": output_rows,
        "total": total,
        "rows_affected": affected,
        "statements": capture,
        "persistent": spec.persistent and status == "success",
        "committed": commit_changes and status == "success",
        "extra": extra,
    }


def _benchmark_statistics(messages: list[Any]) -> dict[str, int | float | None]:
    message_text = [
        str(item[1]) if isinstance(item, (list, tuple)) and len(item) > 1 else str(item)
        for item in messages
    ]
    logical_reads = sum(
        int(match.group(1))
        for item in message_text
        for match in re.finditer(r"logical reads\s+(\d+)", item, re.IGNORECASE)
    )
    execution_messages = "\n".join(
        item for item in message_text if "SQL Server Execution Times" in item
    )
    execution_match = re.search(
        r"CPU time\s*=\s*([\d.]+)\s*ms.*?elapsed time\s*=\s*([\d.]+)\s*ms",
        execution_messages,
        re.IGNORECASE | re.DOTALL,
    )
    return {
        "logical_reads": logical_reads
        if re.search(r"logical reads\s+\d+", "\n".join(message_text), re.IGNORECASE)
        else None,
        "cpu_ms": round(float(execution_match.group(1)), 3)
        if execution_match
        else None,
        "elapsed_ms": round(float(execution_match.group(2)), 3)
        if execution_match
        else None,
    }


def _parse_execution_plan(xml: str) -> list[dict[str, Any]]:
    """Return a small, value-free summary of SQL Server Showplan operators."""
    if len(xml) > 5_000_000 or "<!DOCTYPE" in xml.upper() or "<!ENTITY" in xml.upper():
        return []
    try:
        # The plan is server-generated; DTD and entity declarations are rejected above.
        root = ET.fromstring(xml)  # nosec B314
    except ET.ParseError:
        return []
    except RecursionError:
        return []

    summary = []
    for operator in root.iter():
        if operator.tag.rsplit("}", 1)[-1] != "RelOp":
            continue
        descendants = []
        pending = list(operator)
        while pending:
            node = pending.pop()
            if node.tag.rsplit("}", 1)[-1] == "RelOp":
                continue
            descendants.append(node)
            pending.extend(node)
        object_node = next(
            (node for node in descendants if node.tag.rsplit("}", 1)[-1] == "Object"),
            None,
        )
        counters = [
            node.attrib["ActualRows"]
            for node in descendants
            if node.tag.rsplit("}", 1)[-1] == "RunTimeCountersPerThread"
            and "ActualRows" in node.attrib
        ]
        try:
            actual_rows = sum(float(value) for value in counters) if counters else None
        except ValueError:
            actual_rows = None
        try:
            estimated_rows = float(operator.attrib["EstimateRows"])
        except KeyError:
            estimated_rows = None
        except ValueError:
            estimated_rows = None
        summary.append(
            {
                "physical_op": operator.attrib.get("PhysicalOp", "Unknown")[:80],
                "logical_op": operator.attrib.get("LogicalOp", "Unknown")[:80],
                "object": object_node.attrib.get("Table", "")[:128]
                if object_node is not None
                else "",
                "index": object_node.attrib.get("Index", "")[:128]
                if object_node is not None
                else "",
                "estimated_rows": estimated_rows,
                "actual_rows": actual_rows,
            }
        )
        if len(summary) >= 50:
            break
    return summary


async def _execute_benchmark_query(
    session: AsyncSession,
    sql: str,
    parameters: tuple[Any, ...],
    parameter_display: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, int | float | None], list[dict[str, Any]]]:
    capture = _SQL_CAPTURE.get()
    if capture is not None:
        capture.append(
            {"sql": sql, "parameters": parameter_display, "executemany": False}
        )
    connection = await session.connection()
    raw_connection = await connection.get_raw_connection()
    driver_connection = raw_connection.driver_connection
    if driver_connection is None:
        raise RuntimeError("The benchmark database connection is unavailable.")
    cursor = await driver_connection.cursor()
    rows: list[dict[str, Any]] = []
    plan: list[dict[str, Any]] = []
    messages: list[Any] = []
    try:
        await cursor.execute(sql, parameters)
        while True:
            columns = [description[0] for description in cursor.description or ()]
            if columns:
                raw_rows = await cursor.fetchall()
                if raw_rows and len(columns) == 1 and isinstance(raw_rows[0][0], str):
                    plan.extend(_parse_execution_plan(raw_rows[0][0]))
                elif not rows:
                    rows = [
                        _safe_row(dict(zip(columns, row, strict=False)))
                        for row in raw_rows[:PAGE_SIZE]
                    ]
            if not await cursor.nextset():
                break
            implementation_cursor = getattr(cursor, "_impl", None)
            messages.extend(getattr(implementation_cursor, "messages", ()))
        implementation_cursor = getattr(cursor, "_impl", None)
        messages.extend(getattr(implementation_cursor, "messages", ()))
        return rows, _benchmark_statistics(messages), plan
    finally:
        await cursor.close()


async def _ensure_benchmark_index_enabled(spec: QueryBenchmarkSpec) -> bool:
    session = MainSessionLocal()
    try:
        await _reset_person_context(session, "main")
        exists, disabled, definition_matches = await _benchmark_index_state(
            session, spec
        )
        if not exists or not definition_matches:
            await session.rollback()
            return False
        if disabled:
            schema_name, table_name = spec.table_name.split(".", 1)
            await session.execute(
                text(
                    f"ALTER INDEX [{spec.index_name}] ON [{schema_name}].[{table_name}] REBUILD"
                )
            )
            await session.commit()
            exists, disabled, definition_matches = await _benchmark_index_state(
                session, spec
            )
        await session.rollback()
        return exists and not disabled and definition_matches
    except Exception as exc:  # noqa: BLE001 - index recovery must be logged and reported.
        await session.rollback()
        logger.critical(
            "Query benchmark index recovery failed",
            extra={
                "event": "database_demo.benchmark_index_recovery_failed",
                "context": {
                    "index": spec.index_name,
                    "exception_type": type(exc).__name__,
                },
            },
        )
        return False
    finally:
        await session.close()


async def run_query_benchmark(
    benchmark_id: str,
    mode: str,
    values: dict[str, Any],
    *,
    confirm_disable: bool = False,
) -> dict[str, Any]:
    spec = QUERY_BENCHMARKS.get(benchmark_id)
    if spec is None or mode not in {"without-index", "with-index"}:
        return {"status": "blocked", "message": "That benchmark is not available."}
    if mode == "without-index" and not confirm_disable:
        return {
            "status": "blocked",
            "message": "Confirm the temporary index disable before running this side.",
        }

    try:
        values = parse_benchmark_inputs(spec, values)
    except ValueError as exc:
        return {"status": "blocked", "message": str(exc)}

    target = DATABASES["main"]
    capture: list[dict[str, Any]] = []
    capture_token = _capture_token(capture)
    started = perf_counter()
    session: AsyncSession | None = None
    disable_attempted = False
    statistics_enabled = False
    plan: list[dict[str, Any]] = []
    status = "success"
    message = "Benchmark completed."
    rows: list[dict[str, Any]] = []
    metrics: dict[str, int | float | None] = {
        "logical_reads": None,
        "cpu_ms": None,
        "elapsed_ms": None,
    }
    parameters = [
        datetime(1900, 1, 1)
        if field.name == "from_date" and values[field.name] is None
        else values[field.name]
        for field in spec.fields
    ]
    parameter_display = {field.name: values[field.name] for field in spec.fields}
    restored = True
    try:
        session = MainSessionLocal()
        await _reset_person_context(session, "main")
        actual_name = await session.scalar(text("SELECT DB_NAME()"))
        if actual_name != target.name:
            raise ValueError("The Main connection resolved to an unexpected database.")
        await session.execute(text("SET LOCK_TIMEOUT 5000"))
        await session.execute(text("SET DEADLOCK_PRIORITY LOW"))
        lock_result = await session.scalar(
            text("""DECLARE @result int;
EXEC @result = sys.sp_getapplock
    @Resource = :resource,
    @LockMode = 'Exclusive',
    @LockOwner = 'Transaction',
    @LockTimeout = 0;
SELECT @result"""),
            {"resource": f"query-optimization:{target.name}:{spec.index_name}"},
        )
        if lock_result is None or lock_result < 0:
            raise ValueError("Another query benchmark is running; try again shortly.")
        exists, disabled, definition_matches = await _benchmark_index_state(
            session, spec
        )
        if not exists or not definition_matches:
            raise ValueError("The expected benchmark index is missing or has changed.")
        if disabled:
            raise ValueError(
                "The benchmark index is already disabled; no operation was run."
            )

        schema_name, table_name = spec.table_name.split(".", 1)
        if mode == "without-index":
            disable_attempted = True
            await session.execute(
                text(
                    f"ALTER INDEX [{spec.index_name}] ON [{schema_name}].[{table_name}] DISABLE"
                )
            )
        statistics_enabled = True
        await session.execute(text("SET STATISTICS IO ON"))
        await session.execute(text("SET STATISTICS TIME ON"))
        await session.execute(text("SET STATISTICS XML ON"))
        rows, metrics, plan = await _execute_benchmark_query(
            session, spec.query_sql, tuple(parameters), parameter_display
        )
        await session.execute(text("SET STATISTICS XML OFF"))
        await session.execute(text("SET STATISTICS IO OFF"))
        await session.execute(text("SET STATISTICS TIME OFF"))
        statistics_enabled = False
        if mode == "without-index":
            await session.execute(
                text(
                    f"ALTER INDEX [{spec.index_name}] ON [{schema_name}].[{table_name}] REBUILD"
                )
            )
            exists, disabled, definition_matches = await _benchmark_index_state(
                session, spec
            )
            if not exists or disabled or not definition_matches:
                raise RuntimeError("Index rebuild could not be verified.")
        await session.execute(text("SET LOCK_TIMEOUT -1"))
        await session.execute(text("SET DEADLOCK_PRIORITY NORMAL"))
        await session.commit()
    except ValueError as exc:
        status = "blocked"
        message = str(exc)
        if session is not None:
            await session.rollback()
    except Exception as exc:  # noqa: BLE001 - contain errors and restore index state.
        status = "error"
        message = "Benchmark failed; the index is being checked and restored."
        logger.error(
            "Query benchmark execution failed",
            extra={
                "event": "database_demo.benchmark_failed",
                "context": {
                    "database": target.name,
                    "benchmark": benchmark_id,
                    "mode": mode,
                    "exception_type": type(exc).__name__,
                },
            },
        )
        if session is not None:
            await session.rollback()
    finally:
        if session is not None:
            try:
                if statistics_enabled:
                    await session.execute(text("SET STATISTICS XML OFF"))
                    await session.execute(text("SET STATISTICS IO OFF"))
                    await session.execute(text("SET STATISTICS TIME OFF"))
                await session.execute(text("SET LOCK_TIMEOUT -1"))
                await session.execute(text("SET DEADLOCK_PRIORITY NORMAL"))
            except SQLAlchemyError as exc:
                logger.error(
                    "Unable to reset query benchmark session settings",
                    extra={
                        "event": "database_demo.benchmark_session_reset_failed",
                        "context": {"exception_type": type(exc).__name__},
                    },
                )
                try:
                    await session.invalidate()
                except Exception as invalidate_exc:  # noqa: BLE001 - still attempt index recovery.
                    logger.error(
                        "Unable to invalidate benchmark session",
                        extra={
                            "event": "database_demo.benchmark_session_invalidate_failed",
                            "context": {
                                "exception_type": type(invalidate_exc).__name__
                            },
                        },
                    )
            try:
                if session.in_transaction():
                    await session.rollback()
                await _clear_person_context(session, "main")
            except Exception as exc:  # noqa: BLE001 - cleanup must not skip index recovery.
                logger.error(
                    "Unable to clean up query benchmark session",
                    extra={
                        "event": "database_demo.benchmark_session_cleanup_failed",
                        "context": {"exception_type": type(exc).__name__},
                    },
                )
            finally:
                try:
                    await session.close()
                except Exception as exc:  # noqa: BLE001 - cleanup must not skip index recovery.
                    logger.error(
                        "Unable to close query benchmark session",
                        extra={
                            "event": "database_demo.benchmark_session_close_failed",
                            "context": {"exception_type": type(exc).__name__},
                        },
                    )
        try:
            if disable_attempted:
                restored = await _ensure_benchmark_index_enabled(spec)
                if not restored:
                    status = "error"
                    message = (
                        "CRITICAL: the benchmark index could not be verified as enabled. "
                        "Stop using Query Optimization and contact a database administrator."
                    )
                    logger.critical(
                        "Query benchmark left index state unverified",
                        extra={
                            "event": "database_demo.benchmark_index_unverified",
                            "context": {"index": spec.index_name},
                        },
                    )
        finally:
            _restore_capture(capture_token)

    return {
        "status": status,
        "message": message,
        "mode": mode,
        "metrics": metrics,
        "plan": plan,
        "rows": rows,
        "rows_returned": len(rows),
        "parameters": parameter_display,
        "execution_ms": round((perf_counter() - started) * 1000, 2),
        "statements": capture,
        "index_restored": restored,
    }


async def _execute_cost_insert(
    session: AsyncConnection, sql: str
) -> tuple[int | None, dict[str, int | float | None]]:
    raw_connection = await session.get_raw_connection()
    driver_connection = raw_connection.driver_connection
    if driver_connection is None:
        raise RuntimeError("The benchmark database connection is unavailable.")
    cursor = await driver_connection.cursor()
    rows_inserted: int | None = None
    messages: list[Any] = []
    try:
        await cursor.execute(sql)
        while True:
            columns = [description[0] for description in cursor.description or ()]
            if columns:
                result_rows = await cursor.fetchall()
                if columns == ["rows_inserted"] and result_rows:
                    rows_inserted = int(result_rows[0][0])
            if not await cursor.nextset():
                break
            implementation_cursor = getattr(cursor, "_impl", None)
            messages.extend(getattr(implementation_cursor, "messages", ()))
        implementation_cursor = getattr(cursor, "_impl", None)
        messages.extend(getattr(implementation_cursor, "messages", ()))
        return rows_inserted, _benchmark_statistics(messages)
    finally:
        await cursor.close()


async def run_query_cost_benchmark(benchmark_id: str) -> dict[str, Any]:
    spec = QUERY_BENCHMARKS.get(benchmark_id)
    if spec is None:
        return {"status": "blocked", "message": "That benchmark is not available."}

    session: AsyncConnection | None = None
    temp_table_created = False
    metrics: dict[str, dict[str, int | float | None]] = {
        "without_index": {"logical_reads": None, "cpu_ms": None, "elapsed_ms": None},
        "with_index": {"logical_reads": None, "cpu_ms": None, "elapsed_ms": None},
    }
    rows_inserted: int | None = None
    index_size_bytes: int | None = None
    try:
        session = await main_engine.connect()
        await _reset_person_context(session, "main")
        actual_name = await session.scalar(text("SELECT DB_NAME()"))
        if actual_name != DATABASES["main"].name:
            raise ValueError("The Main connection resolved to an unexpected database.")
        exists, disabled, definition_matches = await _benchmark_index_state(
            session, spec
        )
        if not exists or disabled or not definition_matches:
            raise ValueError(
                "The expected benchmark index is missing, disabled, or has changed."
            )
        index_size_bytes = await _benchmark_index_size(session, spec)
        await session.rollback()

        await session.execute(text(spec.cost_setup_sql))
        temp_table_created = True
        await session.commit()

        await session.execute(text("SET STATISTICS IO ON"))
        await session.execute(text("SET STATISTICS TIME ON"))
        await session.commit()

        transaction = await session.begin()
        rows_inserted, metrics["without_index"] = await _execute_cost_insert(
            session, spec.cost_insert_sql
        )
        await transaction.rollback()

        await session.execute(text(spec.cost_index_sql))
        await session.commit()

        transaction = await session.begin()
        indexed_rows, metrics["with_index"] = await _execute_cost_insert(
            session, spec.cost_insert_sql
        )
        await transaction.rollback()
        if indexed_rows != rows_inserted:
            raise RuntimeError(
                "The insert-cost runs did not insert the same row count."
            )
        await session.execute(text("SET STATISTICS IO OFF"))
        await session.execute(text("SET STATISTICS TIME OFF"))
        await session.commit()
        return {
            "status": "success",
            "message": "Bulk insert timings were measured on an isolated temporary table; both insert transactions were rolled back.",
            "rows_inserted": rows_inserted,
            "index_size_bytes": index_size_bytes,
            "metrics": metrics,
        }
    except ValueError as exc:
        if session is not None:
            await session.rollback()
        return {
            "status": "blocked",
            "message": str(exc),
            "rows_inserted": None,
            "index_size_bytes": index_size_bytes,
            "metrics": metrics,
        }
    except Exception as exc:  # noqa: BLE001 - the temporary benchmark must always be rolled back.
        if session is not None:
            await session.rollback()
        logger.error(
            "Query insert-cost benchmark failed",
            extra={
                "event": "database_demo.cost_benchmark_failed",
                "context": {
                    "benchmark": benchmark_id,
                    "exception_type": type(exc).__name__,
                },
            },
        )
        return {
            "status": "error",
            "message": "The insert-cost benchmark failed; all test rows were rolled back.",
            "rows_inserted": rows_inserted,
            "index_size_bytes": index_size_bytes,
            "metrics": metrics,
        }
    finally:
        if session is not None:
            try:
                await session.execute(text("SET STATISTICS IO OFF"))
                await session.execute(text("SET STATISTICS TIME OFF"))
                if temp_table_created:
                    await session.execute(
                        text("DROP TABLE IF EXISTS #QueryOptimizationCost")
                    )
                await session.commit()
            except SQLAlchemyError:
                await session.rollback()
            await _clear_person_context(session, "main")
            await session.close()
