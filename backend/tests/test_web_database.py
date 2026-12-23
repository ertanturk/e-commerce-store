from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from src.api.dependencies import get_accounts_service
from src.config.settings import get_website_settings
from src.web.database_demo import (
    _SENSITIVE_INPUT_VALUES,
    DATABASE_SELECTOR_KEYS,
    DATABASES,
    JOB_SPECS,
    MAIN_TRIGGER_JOBS,
    PROCEDURE_JOBS,
    QUERY_BENCHMARKS,
    QUERY_JOBS,
    _benchmark_statistics,
    _parameter_rows,
    _parse_execution_plan,
    parse_job_inputs,
    redact_audit_json,
    run_job,
    run_query_benchmark,
)
from src.web.routes import database as database_routes
from src.web.routes.authentication import (
    ACCESS_COOKIE,
    CSRF_COOKIE,
    _cookie_name,
    _csrf_signature,
)


@pytest.fixture
async def database_demo_client(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    get_website_settings.cache_clear()
    accounts = SimpleNamespace(me_get=AsyncMock())
    app = FastAPI()
    app.include_router(database_routes.router)
    app.dependency_overrides[get_accounts_service] = lambda: accounts
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        yield client, accounts
    get_website_settings.cache_clear()


@pytest.mark.asyncio
async def test_database_demo_redirects_visitor_before_database_inspection(
    database_demo_client, monkeypatch
):
    client, accounts = database_demo_client
    inspect = AsyncMock(side_effect=AssertionError("database must not be inspected"))
    monkeypatch.setattr(database_routes, "inspect_database", inspect)

    response = await client.get("/admin/database?database=unknown")

    assert response.status_code == 303
    assert response.headers["location"].startswith("/web/auth/login?")
    accounts.me_get.assert_not_awaited()
    inspect.assert_not_awaited()


@pytest.mark.asyncio
async def test_database_demo_denies_storefront_customer(
    database_demo_client, monkeypatch
):
    client, accounts = database_demo_client
    accounts.me_get.return_value = SimpleNamespace(
        person=SimpleNamespace(role="Customer")
    )
    inspect = AsyncMock(side_effect=AssertionError("database must not be inspected"))
    monkeypatch.setattr(database_routes, "inspect_database", inspect)
    client.cookies.set(_cookie_name(ACCESS_COOKIE), "customer-token")

    response = await client.get("/admin/database")

    assert response.status_code == 403
    assert response.text
    inspect.assert_not_awaited()


@pytest.mark.asyncio
async def test_admin_sees_database_interface_and_configured_names(
    database_demo_client, monkeypatch
):
    client, accounts = database_demo_client
    accounts.me_get.return_value = SimpleNamespace(person=SimpleNamespace(role="Admin"))
    monkeypatch.setattr(
        database_routes,
        "inspect_database",
        AsyncMock(
            return_value={
                "connected": True,
                "database_name": DATABASES["main"].name,
                "jobs": ["products"],
                "message": "",
            }
        ),
    )
    client.cookies.set(_cookie_name(ACCESS_COOKIE), "administrator-token")

    response = await client.get("/admin/database")

    assert response.status_code == 200
    assert "Product catalog" in response.text
    assert "SQLAlchemy Operation" in response.text
    assert "Executed Raw SQL" in response.text
    assert DATABASES["main"].name in response.text
    assert DATABASES["telemetry"].name in response.text
    assert DATABASES["log"].name not in response.text
    assert "Database Project" not in response.text
    assert "Connected" in response.text
    assert "Query Optimization" in response.text


@pytest.mark.asyncio
async def test_query_optimization_page_lists_three_fixed_benchmarks(
    database_demo_client, monkeypatch
):
    client, accounts = database_demo_client
    accounts.me_get.return_value = SimpleNamespace(person=SimpleNamespace(role="Admin"))
    monkeypatch.setattr(
        database_routes,
        "inspect_query_benchmarks",
        AsyncMock(
            return_value={
                "connected": True,
                "database_name": DATABASES["main"].name,
                "available": {key: True for key in QUERY_BENCHMARKS},
                "message": "",
            }
        ),
    )
    client.cookies.set(_cookie_name(ACCESS_COOKIE), "administrator-token")

    response = await client.get("/admin/database?section=optimization")

    assert response.status_code == 200
    assert "Query Optimization" in response.text
    assert "Orders by status (Sales.Order)" in response.text
    assert "Variant sales summary (Sales.OrderItem)" in response.text
    assert "Audit history for one record" in response.text
    assert "IX_Order_Status_CreatedAt" in response.text

    assert response.text.count("Run comparison") == 1
    assert response.text.count('name="mode"') == 1
    assert response.text.count('value="compare"') == 1
    assert "Run without index" not in response.text
    assert "Run with index" not in response.text
    assert "confirm_disable" not in response.text
    assert "Index cost" not in response.text
    assert "Run insert-cost test" not in response.text
    assert "benchmark-safety" not in response.text
    assert DATABASES["log"].name not in response.text


@pytest.mark.asyncio
async def test_procedures_page_lists_procedures_and_view(
    database_demo_client, monkeypatch
):
    client, accounts = database_demo_client
    accounts.me_get.return_value = SimpleNamespace(person=SimpleNamespace(role="Admin"))
    monkeypatch.setattr(
        database_routes,
        "inspect_database",
        AsyncMock(
            return_value={
                "connected": True,
                "database_name": DATABASES["main"].name,
                "jobs": list(PROCEDURE_JOBS),
                "message": "",
            }
        ),
    )
    client.cookies.set(_cookie_name(ACCESS_COOKIE), "administrator-token")

    response = await client.get(
        "/admin/database?section=procedures&job=insert-phone-number"
    )

    assert response.status_code == 200
    assert "Procedures &amp; Views" in response.text
    assert "Update variant stock" in response.text
    assert "Insert phone number" in response.text
    assert "Soft-delete person (stored procedure)" in response.text
    assert "Order details (view)" in response.text
    assert 'name="phone_number"' in response.text
    assert 'name="confirm_identity_gap"' not in response.text
    assert 'name="confirm_commit"' not in response.text
    assert 'name="confirm_delete"' not in response.text
    assert 'value="rollback"' in response.text
    assert 'value="commit"' in response.text
    assert response.text.count('name="mode"') == 2

    update_response = await client.get(
        "/admin/database?section=procedures&job=update-variant-stock"
    )
    assert update_response.status_code == 200
    assert update_response.text.count('name="mode"') == 2
    assert 'name="confirm_commit"' not in update_response.text

    delete_response = await client.get(
        "/admin/database?section=procedures&job=delete-person"
    )
    assert delete_response.status_code == 200
    assert 'name="confirm_delete"' not in delete_response.text
    assert 'name="confirm_commit"' not in delete_response.text
    assert "enabled soft-delete trigger" in delete_response.text
    assert delete_response.text.count('name="mode"') == 2


@pytest.mark.asyncio
async def test_triggers_page_lists_soft_delete_demonstration(
    database_demo_client, monkeypatch
):
    client, accounts = database_demo_client
    accounts.me_get.return_value = SimpleNamespace(person=SimpleNamespace(role="Admin"))
    monkeypatch.setattr(
        database_routes,
        "inspect_database",
        AsyncMock(
            return_value={
                "connected": True,
                "database_name": DATABASES["main"].name,
                "jobs": list(MAIN_TRIGGER_JOBS),
                "message": "",
            }
        ),
    )
    example_inputs = AsyncMock(return_value={"person_id": "42"})
    monkeypatch.setattr(database_routes, "trigger_example_inputs", example_inputs)
    client.cookies.set(_cookie_name(ACCESS_COOKIE), "administrator-token")

    response = await client.get(
        "/admin/database?section=triggers&job=person-soft-delete-trigger"
    )

    assert response.status_code == 200
    assert "Demonstrate person soft delete" in response.text
    assert "The test transaction is rolled back" in response.text
    assert "INSTEAD OF DELETE" in response.text
    assert 'name="person_id"' in response.text
    assert 'value="42"' in response.text
    assert "loaded from existing records" in response.text
    example_inputs.assert_awaited_once_with("main", "person-soft-delete-trigger")


def test_new_procedure_inputs_allow_zero_stock_and_validate_phone_fields():
    stock_spec = JOB_SPECS["update-variant-stock"]
    assert parse_job_inputs(stock_spec, {"variant_id": "1", "stock": "0"}) == {
        "variant_id": 1,
        "stock": 0,
    }
    with pytest.raises(ValueError, match="Stock count must be between 0"):
        parse_job_inputs(stock_spec, {"variant_id": "1", "stock": "-1"})

    delete_spec = JOB_SPECS["delete-person"]
    assert delete_spec.required_trigger_job == "person-soft-delete-trigger"
    assert parse_job_inputs(delete_spec, {"person_id": "1"}) == {"person_id": 1}

    phone_spec = JOB_SPECS["insert-phone-number"]
    phone_values = parse_job_inputs(
        phone_spec,
        {
            "person_id": "1",
            "calling_code": "90",
            "phone_number": "5551234567",
            "is_primary": "0",
        },
    )
    assert phone_values["phone_number"] == "5551234567"
    assert next(
        field for field in phone_spec.fields if field.name == "phone_number"
    ).sensitive
    with pytest.raises(ValueError, match="Calling code must contain"):
        parse_job_inputs(
            phone_spec,
            {
                "person_id": "1",
                "calling_code": "+90",
                "phone_number": "5551234567",
                "is_primary": "0",
            },
        )


@pytest.mark.asyncio
async def test_optimization_run_rejects_missing_csrf_before_benchmark(
    database_demo_client, monkeypatch
):
    client, accounts = database_demo_client
    accounts.me_get.return_value = SimpleNamespace(person=SimpleNamespace(role="Admin"))
    monkeypatch.setattr(
        database_routes,
        "inspect_query_benchmarks",
        AsyncMock(
            return_value={
                "connected": True,
                "database_name": DATABASES["main"].name,
                "available": {key: True for key in QUERY_BENCHMARKS},
                "message": "",
            }
        ),
    )
    run = AsyncMock(side_effect=AssertionError("benchmark must not run without CSRF"))
    monkeypatch.setattr(database_routes, "run_query_benchmark", run)
    client.cookies.set(_cookie_name(ACCESS_COOKIE), "administrator-token")

    response = await client.post(
        "/admin/database/optimization/run",
        data={
            "benchmark": "audit-record-history",
            "mode": "compare",
            "table_name": "Sales.Order",
            "record_id": "1",
        },
    )

    assert response.status_code == 403
    run.assert_not_awaited()


@pytest.mark.asyncio
async def test_optimization_run_compares_sequentially_with_identical_parameters(
    database_demo_client, monkeypatch
):
    client, accounts = database_demo_client
    accounts.me_get.return_value = SimpleNamespace(person=SimpleNamespace(role="Admin"))
    inspection = {
        "connected": True,
        "database_name": DATABASES["main"].name,
        "available": {key: True for key in QUERY_BENCHMARKS},
        "message": "",
    }
    monkeypatch.setattr(
        database_routes,
        "inspect_query_benchmarks",
        AsyncMock(return_value=inspection),
    )
    calls = []

    async def run_benchmark(benchmark_id, mode, parameters, *, confirm_disable=False):
        calls.append((benchmark_id, mode, parameters.copy(), confirm_disable))
        return {
            "status": "success",
            "message": f"{mode} result",
            "metrics": {
                "logical_reads": 20 if mode == "without-index" else 8,
                "cpu_ms": 4.0 if mode == "without-index" else 5.0,
                "elapsed_ms": 2.0,
            },
            "rows_returned": 1,
            "execution_ms": 3.0,
            "plan": [],
            "index_restored": True,
        }

    monkeypatch.setattr(database_routes, "run_query_benchmark", run_benchmark)
    csrf_token = "comparison-test-token"
    client.cookies.set(_cookie_name(ACCESS_COOKIE), "administrator-token")
    client.cookies.set(
        _cookie_name(CSRF_COOKIE),
        f"{csrf_token}.{_csrf_signature(csrf_token)}",
    )

    response = await client.post(
        "/admin/database/optimization/run",
        data={
            "benchmark": "audit-record-history",
            "mode": "compare",
            "table_name": "Sales.Order",
            "record_id": "12",
            "csrf_token": csrf_token,
        },
    )

    assert response.status_code == 200
    assert calls == [
        (
            "audit-record-history",
            "without-index",
            {"table_name": "Sales.Order", "record_id": 12},
            True,
        ),
        (
            "audit-record-history",
            "with-index",
            {"table_name": "Sales.Order", "record_id": 12},
            False,
        ),
    ]
    assert "without-index result" in response.text
    assert "with-index result" in response.text
    assert "comparison-positive" in response.text
    assert "comparison-negative" in response.text
    assert "comparison-neutral" in response.text


@pytest.mark.asyncio
async def test_commit_procedure_requires_csrf_and_passes_explicit_confirmation(
    database_demo_client, monkeypatch
):
    client, accounts = database_demo_client
    accounts.me_get.return_value = SimpleNamespace(person=SimpleNamespace(role="Admin"))
    monkeypatch.setattr(
        database_routes,
        "inspect_database",
        AsyncMock(
            return_value={
                "connected": True,
                "database_name": DATABASES["main"].name,
                "jobs": list(PROCEDURE_JOBS),
                "message": "",
            }
        ),
    )
    run = AsyncMock(
        return_value={
            "status": "success",
            "message": "Procedure changes were committed.",
            "execution_ms": 1.0,
            "rows": [{"variant_id": 7, "stock": 12}],
            "total": 1,
            "rows_affected": 1,
            "statements": [],
            "persistent": False,
            "extra": {},
        }
    )
    monkeypatch.setattr(database_routes, "run_job", run)
    csrf_token = "commit-test-token"
    client.cookies.set(_cookie_name(ACCESS_COOKIE), "administrator-token")
    client.cookies.set(
        _cookie_name(CSRF_COOKIE),
        f"{csrf_token}.{_csrf_signature(csrf_token)}",
    )

    response = await client.post(
        "/admin/database/run",
        data={
            "database": "main",
            "section": "procedures",
            "job": "update-variant-stock",
            "mode": "commit",
            "variant_id": "7",
            "stock": "12",
            "csrf_token": csrf_token,
        },
    )

    assert response.status_code == 200
    assert "Procedure changes were committed." in response.text
    run.assert_awaited_once_with(
        "main",
        "update-variant-stock",
        {"variant_id": 7, "stock": 12},
        admin_person_id=None,
        commit_changes=True,
    )


@pytest.mark.asyncio
async def test_run_job_blocks_commits_for_unapproved_jobs():
    unsupported = await run_job(
        "main",
        "get-orders-by-status",
        {},
        commit_changes=True,
    )

    assert unsupported["status"] == "blocked"
    assert "approved mutating stored procedures" in unsupported["message"]


@pytest.mark.asyncio
async def test_benchmark_without_index_requires_explicit_confirmation():
    result = await run_query_benchmark(
        "audit-record-history",
        "without-index",
        {"table_name": "Sales.Order", "record_id": 1},
        confirm_disable=False,
    )

    assert result["status"] == "blocked"
    assert "Confirm the temporary index disable" in result["message"]


def test_benchmark_specs_use_the_requested_sql_and_cover_three_indexes():
    assert set(QUERY_BENCHMARKS) == {
        "orders-by-status",
        "variant-sales-summary",
        "audit-record-history",
    }
    for spec in QUERY_BENCHMARKS.values():
        assert "INDEX (" not in spec.query_sql.upper()

    orders = QUERY_BENCHMARKS["orders-by-status"]
    assert (
        "TOP (20) order_id, order_number, status, total_price, created_at"
        in orders.query_sql
    )
    assert "status = ? AND created_at >= ? ORDER BY created_at DESC" in orders.query_sql
    assert "INCLUDE ([order_number], [total_price])" in orders.index_sql

    sales = QUERY_BENCHMARKS["variant-sales-summary"]
    assert "COUNT(*), SUM(quantity), SUM(total_price)" in sales.query_sql
    assert "variant_id = ?" in sales.query_sql
    assert "INCLUDE ([quantity], [total_price])" in sales.index_sql

    audit = QUERY_BENCHMARKS["audit-record-history"]
    assert "ORDER BY changed_at DESC, audit_id DESC" in audit.query_sql
    assert "[changed_at] DESC, [audit_id] DESC" in audit.index_sql
    assert "INCLUDE ([operation])" in audit.index_sql


def test_execution_plan_parser_returns_safe_operator_summary():
    xml = """<ShowPlanXML xmlns=\"http://schemas.microsoft.com/sqlserver/2004/07/showplan\">
      <StmtSimple StatementText=\"SELECT 'do-not-return-this-value'\">
        <QueryPlan><RelOp PhysicalOp=\"Index Seek\" LogicalOp=\"Index Seek\" EstimateRows=\"2.5\">
          <IndexScan><Object Table=\"[Sales].[Order]\" Index=\"IX_Order_Status_CreatedAt\" /></IndexScan>
          <RunTimeInformation><RunTimeCountersPerThread ActualRows=\"2\" /></RunTimeInformation>
        </RelOp></QueryPlan>
      </StmtSimple>
    </ShowPlanXML>"""

    plan = _parse_execution_plan(xml)

    assert plan == [
        {
            "physical_op": "Index Seek",
            "logical_op": "Index Seek",
            "object": "[Sales].[Order]",
            "index": "IX_Order_Status_CreatedAt",
            "estimated_rows": 2.5,
            "actual_rows": 2.0,
        }
    ]
    assert "do-not-return-this-value" not in str(plan)


def test_benchmark_statistics_parser_extracts_io_and_server_timings():
    result = _benchmark_statistics(
        [
            ("[01000] (3615)", "Table 'AuditLog'. logical reads 6, physical reads 0."),
            (
                "[01000] (3612)",
                "SQL Server Execution Times: CPU time = 2 ms, elapsed time = 3 ms.",
            ),
        ]
    )

    assert result == {"logical_reads": 6, "cpu_ms": 2.0, "elapsed_ms": 3.0}


@pytest.mark.asyncio
async def test_admin_cannot_select_an_arbitrary_database(
    database_demo_client, monkeypatch
):
    client, accounts = database_demo_client
    accounts.me_get.return_value = SimpleNamespace(person=SimpleNamespace(role="Admin"))
    inspect = AsyncMock(side_effect=AssertionError("unknown db must not be inspected"))
    monkeypatch.setattr(database_routes, "inspect_database", inspect)
    client.cookies.set(_cookie_name(ACCESS_COOKIE), "administrator-token")

    response = await client.get("/admin/database?database=another-db")

    assert response.status_code == 400
    inspect.assert_not_awaited()


@pytest.mark.asyncio
async def test_database_job_rejects_missing_csrf_before_execution(
    database_demo_client, monkeypatch
):
    client, accounts = database_demo_client
    accounts.me_get.return_value = SimpleNamespace(person=SimpleNamespace(role="Admin"))
    monkeypatch.setattr(
        database_routes,
        "inspect_database",
        AsyncMock(
            return_value={
                "connected": True,
                "database_name": DATABASES["main"].name,
                "jobs": ["products"],
                "message": "",
            }
        ),
    )
    run = AsyncMock(side_effect=AssertionError("job must not run without CSRF"))
    monkeypatch.setattr(database_routes, "run_job", run)
    client.cookies.set(_cookie_name(ACCESS_COOKIE), "administrator-token")

    response = await client.post(
        "/admin/database/run",
        data={
            "database": "main",
            "section": "queries",
            "job": "products",
            "csrf_token": "",
        },
    )

    assert response.status_code == 403
    run.assert_not_awaited()


def test_job_parameters_are_server_validated():
    spec = JOB_SPECS["products"]
    with pytest.raises(ValueError, match="Choose a valid value"):
        parse_job_inputs(spec, {"sort": "name; DROP TABLE Product", "page": "1"})
    with pytest.raises(ValueError, match="Page must be between"):
        parse_job_inputs(spec, {"sort": "newest", "page": "0"})


def test_sensitive_audit_json_keys_are_redacted_recursively():
    result = redact_audit_json(
        '{"person_id": 12, "billing": {"email": "private@example.test"}, "status": "Paid"}'
    )

    assert result is not None
    assert "private@example.test" not in result
    assert '"person_id": "[REDACTED]"' in result
    assert '"status": "Paid"' in result


def test_raw_sql_capture_masks_free_text_input_values():
    token = _SENSITIVE_INPUT_VALUES.set(frozenset({"Vase"}))
    try:
        result = _parameter_rows(
            ("%Vase%", "Approved"),
            SimpleNamespace(
                compiled=SimpleNamespace(positiontup=("name_1", "status_1"))
            ),
        )
    finally:
        _SENSITIVE_INPUT_VALUES.reset(token)

    assert result == {"name_1": "[REDACTED]", "status_1": "Approved"}


def test_database_targets_and_visible_selector_are_allowlisted():
    assert set(DATABASES) == {"main", "telemetry", "log"}
    assert DATABASE_SELECTOR_KEYS == ("main", "telemetry")
    assert len({target.name for target in DATABASES.values()}) == 3


def test_query_explorer_has_more_real_jobs_for_main_and_telemetry():
    assert {"categories", "payments"}.issubset(QUERY_JOBS["main"])
    assert {"events", "event-summary"}.issubset(QUERY_JOBS["telemetry"])
