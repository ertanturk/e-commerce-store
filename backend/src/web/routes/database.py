"""Administrator-only interface for live database demonstrations."""

from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from ...api.dependencies import AccountsServiceDep
from ...web.database_demo import (
    COMMITTABLE_PROCEDURE_JOBS,
    DATABASE_SELECTOR_KEYS,
    DATABASES,
    JOB_SPECS,
    QUERY_BENCHMARKS,
    SECTION_LABELS,
    inspect_database,
    inspect_query_benchmarks,
    parse_benchmark_inputs,
    parse_job_inputs,
    run_job,
    run_query_benchmark,
    trigger_example_inputs,
)
from .admin import _admin_token
from .authentication import (
    CSRF_COOKIE,
    _cookie_name,
    _csrf_form_token,
    _csrf_is_valid,
    _origin_is_same_site,
)

router = APIRouter(prefix="/admin/database", tags=["Database demonstration"])
BASE_DIR = Path(__file__).resolve().parents[1]
templates = Jinja2Templates(directory=BASE_DIR / "templates")
SECTIONS = ("queries", "procedures", "triggers", "audit", "optimization")


def _render(
    request: Request,
    *,
    database_key: str,
    section: str,
    job_id: str | None,
    inspection: dict[str, Any],
    values: dict[str, Any] | None = None,
    result: dict[str, Any] | None = None,
    trigger_examples: dict[str, str] | None = None,
    form_error: str | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    job_ids: list[str] = inspection["jobs"]
    selected_job = JOB_SPECS.get(job_id or "") if job_id in job_ids else None
    response = templates.TemplateResponse(
        request=request,
        name="admin/database.html",
        context={
            "request": request,
            "csrf_token": _csrf_form_token(request),
            "database_key": database_key,
            "database_name": inspection["database_name"],
            "database_options": [
                (key, DATABASES[key].name) for key in DATABASE_SELECTOR_KEYS
            ],
            "connected": inspection["connected"],
            "connection_message": inspection["message"],
            "section": section,
            "section_label": SECTION_LABELS[section],
            "sections": [(key, SECTION_LABELS[key]) for key in SECTIONS],
            "jobs": [JOB_SPECS[key] for key in job_ids],
            "committable_jobs": COMMITTABLE_PROCEDURE_JOBS,
            "selected_job": selected_job,
            "values": values or {},
            "trigger_examples": trigger_examples or {},
            "result": result,
            "form_error": form_error,
        },
        status_code=status_code,
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    return response


def _benchmark_comparison(
    left_result: dict[str, Any] | None, right_result: dict[str, Any] | None
) -> list[dict[str, Any]]:
    if not left_result or not right_result:
        return []
    labels = (
        ("logical_reads", "Logical reads"),
        ("cpu_ms", "CPU time (ms)"),
        ("elapsed_ms", "Elapsed time (ms)"),
    )
    comparisons = []
    for key, label in labels:
        left_value = left_result["metrics"].get(key)
        right_value = right_result["metrics"].get(key)
        if left_value is None or right_value is None:
            saved = percentage = None
        else:
            saved = round(left_value - right_value, 3)
            percentage = round((saved / left_value) * 100, 1) if left_value else None
        comparisons.append(
            {
                "label": label,
                "without_index": left_value,
                "with_index": right_value,
                "saved": saved,
                "percentage": percentage,
            }
        )
    return comparisons


def _render_optimization(
    request: Request,
    *,
    inspection: dict[str, Any],
    benchmark_id: str | None,
    values: dict[str, Any] | None = None,
    left_result: dict[str, Any] | None = None,
    right_result: dict[str, Any] | None = None,
    form_error: str | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    selected_benchmark = QUERY_BENCHMARKS.get(benchmark_id or "")
    response = templates.TemplateResponse(
        request=request,
        name="admin/database_optimization.html",
        context={
            "request": request,
            "csrf_token": _csrf_form_token(request),
            "database_key": "main",
            "database_name": inspection["database_name"],
            "connected": inspection["connected"],
            "connection_message": inspection["message"],
            "section": "optimization",
            "section_label": SECTION_LABELS["optimization"],
            "sections": [(key, SECTION_LABELS[key]) for key in SECTIONS],
            "benchmarks": [
                (key, spec.title, inspection["available"].get(key, False))
                for key, spec in QUERY_BENCHMARKS.items()
            ],
            "available": inspection["available"],
            "index_sizes": inspection.get("index_sizes", {}),
            "selected_benchmark": selected_benchmark,
            "values": values or {},
            "left_result": left_result,
            "right_result": right_result,
            "comparison": _benchmark_comparison(left_result, right_result),
            "form_error": form_error,
        },
        status_code=status_code,
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    return response


@router.get("", response_class=HTMLResponse, response_model=None, name="database-demo")
async def database_demo_page(
    request: Request,
    accounts_service: AccountsServiceDep,
    database: str = "main",
    section: str = "queries",
    job: str | None = None,
    benchmark: str | None = None,
) -> HTMLResponse | RedirectResponse:
    _, denied = await _admin_token(request, accounts_service)
    if denied is not None:
        return denied
    if database not in DATABASES:
        return HTMLResponse("Invalid configured database selection.", status_code=400)
    if section not in SECTIONS:
        return HTMLResponse("Invalid database demonstration section.", status_code=400)
    if section == "optimization":
        inspection = await inspect_query_benchmarks()
        selected_benchmark = (
            benchmark
            if benchmark in QUERY_BENCHMARKS
            else next(iter(QUERY_BENCHMARKS), None)
        )
        return _render_optimization(
            request,
            inspection=inspection,
            benchmark_id=selected_benchmark,
        )
    inspection = await inspect_database(database, section)
    selected = (
        job
        if job in inspection["jobs"]
        else (inspection["jobs"][0] if inspection["jobs"] else None)
    )
    trigger_examples = {}
    if section == "triggers" and selected is not None and inspection["connected"]:
        trigger_examples = await trigger_example_inputs(database, selected)
    return _render(
        request,
        database_key=database,
        section=section,
        job_id=selected,
        inspection=inspection,
        trigger_examples=trigger_examples,
    )


@router.post(
    "/run", response_class=HTMLResponse, response_model=None, name="database-demo-run"
)
async def database_demo_run(
    request: Request,
    accounts_service: AccountsServiceDep,
    database: Annotated[str, Form()],
    section: Annotated[str, Form()],
    job: Annotated[str, Form()],
    csrf_token: Annotated[str, Form()] = "",
) -> HTMLResponse | RedirectResponse:
    token, denied = await _admin_token(request, accounts_service)
    if denied is not None:
        return denied
    if token is None:
        return HTMLResponse("Authentication required.", status_code=401)
    if database not in DATABASES or section not in SECTIONS:
        return HTMLResponse("Invalid configured database or section.", status_code=400)
    csrf_cookie = request.cookies.get(_cookie_name(CSRF_COOKIE))
    if not _origin_is_same_site(request) or not _csrf_is_valid(csrf_cookie, csrf_token):
        inspection = await inspect_database(database, section)
        return _render(
            request,
            database_key=database,
            section=section,
            job_id=job if job in inspection["jobs"] else None,
            inspection=inspection,
            form_error="This request could not be verified. Reload the page and try again.",
            status_code=403,
        )

    form = await request.form()
    execution_mode = str(form.get("mode", "rollback"))
    if execution_mode not in {"rollback", "commit"}:
        return HTMLResponse("Invalid procedure execution mode.", status_code=400)
    spec = JOB_SPECS.get(job)
    inspection = await inspect_database(database, section)
    if (
        spec is None
        or spec.section != section
        or spec.database != database
        or job not in inspection["jobs"]
        or (execution_mode == "commit" and job not in COMMITTABLE_PROCEDURE_JOBS)
    ):
        return _render(
            request,
            database_key=database,
            section=section,
            job_id=inspection["jobs"][0] if inspection["jobs"] else None,
            inspection=inspection,
            form_error="That job is not available for the selected configured database.",
            status_code=400,
        )

    try:
        values = parse_job_inputs(spec, form)
    except ValueError as exc:
        return _render(
            request,
            database_key=database,
            section=section,
            job_id=job,
            inspection=inspection,
            values={
                field.name: "" if field.sensitive else str(form.get(field.name, ""))
                for field in spec.fields
            },
            form_error=str(exc),
            status_code=422,
        )

    admin_person_id: int | None = None
    if job == "audit-demo-coupon":
        profile = await accounts_service.me_get(token)
        admin_person_id = profile.person.person_id
    result = await run_job(
        database,
        job,
        values,
        admin_person_id=admin_person_id,
        commit_changes=execution_mode == "commit",
    )
    return _render(
        request,
        database_key=database,
        section=section,
        job_id=job,
        inspection=inspection,
        values={
            field.name: "" if field.sensitive else str(values.get(field.name, "") or "")
            for field in spec.fields
        },
        result=result,
    )


@router.post(
    "/optimization/run",
    response_class=HTMLResponse,
    response_model=None,
    name="database-optimization-run",
)
async def database_optimization_run(
    request: Request,
    accounts_service: AccountsServiceDep,
) -> HTMLResponse | RedirectResponse:
    token, denied = await _admin_token(request, accounts_service)
    if denied is not None:
        return denied
    if token is None:
        return HTMLResponse("Authentication required.", status_code=401)

    form = await request.form()
    benchmark_id = str(form.get("benchmark", ""))
    mode = str(form.get("mode", ""))
    spec = QUERY_BENCHMARKS.get(benchmark_id)
    inspection = await inspect_query_benchmarks()
    csrf_cookie = request.cookies.get(_cookie_name(CSRF_COOKIE))
    form_error: str | None = None
    status_code = 200
    values: dict[str, Any] = {}
    left_result: dict[str, Any] | None = None
    right_result: dict[str, Any] | None = None

    if not _origin_is_same_site(request) or not _csrf_is_valid(
        csrf_cookie, str(form.get("csrf_token", ""))
    ):
        form_error = (
            "This request could not be verified. Reload the page and try again."
        )
        status_code = 403
    elif spec is None or mode != "compare":
        form_error = "Choose one of the available benchmarks and run the comparison."
        status_code = 400
    elif not inspection["connected"] or not inspection["available"].get(benchmark_id):
        form_error = (
            inspection["message"] or "The selected benchmark index is unavailable."
        )
        status_code = 409
    else:
        raw_values = {
            field.name: form.get(field.name, field.default) for field in spec.fields
        }
        values = {
            field.name: str(form.get(field.name, field.default) or "")
            for field in spec.fields
        }
        try:
            parsed_values = parse_benchmark_inputs(spec, raw_values)
        except ValueError as exc:
            form_error = str(exc)
            status_code = 422
        else:
            values = {
                key: value.isoformat(timespec="seconds")
                if isinstance(value, datetime)
                else str(value)
                if value is not None
                else ""
                for key, value in parsed_values.items()
            }
            left_result = await run_query_benchmark(
                benchmark_id,
                "without-index",
                parsed_values,
                confirm_disable=True,
            )
            if left_result.get("index_restored", False):
                right_result = await run_query_benchmark(
                    benchmark_id, "with-index", parsed_values
                )
            else:
                right_result = {
                    "status": "blocked",
                    "message": "Skipped because the index was not verified as restored.",
                    "metrics": {
                        "logical_reads": None,
                        "cpu_ms": None,
                        "elapsed_ms": None,
                    },
                    "rows_returned": 0,
                    "execution_ms": None,
                    "plan": [],
                    "index_restored": False,
                }
            inspection = await inspect_query_benchmarks()

    return _render_optimization(
        request,
        inspection=inspection,
        benchmark_id=benchmark_id if spec is not None else None,
        values=values,
        left_result=left_result,
        right_result=right_result,
        form_error=form_error,
        status_code=status_code,
    )
