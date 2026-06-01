from __future__ import annotations

import hmac
import json
import logging
import re
import time
from io import StringIO
from typing import Any, AsyncGenerator, Dict, List

import pandas as pd
from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.exc import SQLAlchemyError

from shared.contracts import (
    AskRequest,
    AskResponse,
    ChartSpec,
    ColumnDescriptionUpdateRequest,
    DatasetItem,
    DatasetSchemaResponse,
    ErrorType,
    FeedbackRequest,
    HistoryItem,
    InteractionDetail,
)

from .config import settings
from .db import (
    create_uploaded_dataset,
    count_recent_requests_by_ip,
    delete_uploaded_dataset,
    ensure_interaction_logs_columns,
    execute_sql,
    fetch_dataset,
    fetch_datasets,
    fetch_interaction_detail,
    fetch_kpi,
    fetch_history,
    fetch_sample_rows,
    fetch_table_rows,
    fetch_table_columns,
    insert_interaction_log,
    save_column_descriptions,
    update_feedback,
)
from .llm import (
    LLMError,
    call_groq_stage_a,
    call_openai_summary,
    call_openai_summary_stream,
    validate_or_repair_chart_specs,
)
from .sql_guardrails import SQLValidationError, enforce_sql_contract

app = FastAPI(title=settings.app_name)
logger = logging.getLogger(__name__)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

NON_DATA_CUES = {
    "joke",
    "poem",
    "story",
    "weather",
    "movie",
    "song",
    "politics",
    "religion",
    "romance",
    "code",
}
QUESTION_WORD_LIMIT = 50
LOCALHOST_EXEMPT_IPS = {"127.0.0.1", "::1"}


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


def _configured_app_users() -> Dict[str, Dict[str, str]]:
    users: Dict[str, Dict[str, str]] = {}
    if settings.app_admin_user and settings.app_admin_password:
        users[settings.app_admin_user.strip().lower()] = {
            "username": settings.app_admin_user.strip(),
            "password": settings.app_admin_password,
            "role": "admin",
        }
    if settings.app_demo_user and settings.app_demo_password:
        users[settings.app_demo_user.strip().lower()] = {
            "username": settings.app_demo_user.strip(),
            "password": settings.app_demo_password,
            "role": "demo",
        }
    return users


def _authenticate_app_user(username: str, password: str) -> Dict[str, str] | None:
    if not username or not password:
        return None
    users = _configured_app_users()
    user = users.get(username.strip().lower())
    if not user:
        return None
    if not hmac.compare_digest(password, user["password"]):
        return None
    return {"username": user["username"], "role": user["role"]}


def _require_admin(request: Request) -> Dict[str, str]:
    auth = _authenticate_app_user(
        request.headers.get("X-App-User", ""),
        request.headers.get("X-App-Password", ""),
    )
    if not auth:
        raise HTTPException(status_code=401, detail="Admin login required")
    if auth["role"] != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    return auth


def _is_data_related(question: str, language: str = "English") -> bool:
    if (language or "").strip().lower() != "english":
        # Avoid keyword gating for multilingual prompts.
        return True
    q = question.lower()
    # Only block prompts that are obviously unrelated to dataset analysis.
    return not any(cue in q for cue in NON_DATA_CUES)


def _requested_chart_types(question: str) -> List[str]:
    q = (question or "").lower()
    requested: List[str] = []
    patterns = {
        "bar": r"\bbar(?:\s*chart)?s?\b",
        "pie": r"\bpie(?:\s*chart)?s?\b",
        "line": r"\bline(?:\s*chart)?s?\b",
        "table": r"\btable\b",
    }
    for chart_type, pattern in patterns.items():
        if re.search(pattern, q):
            requested.append(chart_type)
    return requested


def _pick_xy_for_chart(result_rows: List[Dict[str, Any]], result_columns: List[str]) -> tuple[str | None, str | None]:
    if not result_rows or not result_columns:
        return None, None

    sample = result_rows[:20]
    numeric_cols: List[str] = []
    for col in result_columns:
        non_null = [row[col] for row in sample if row.get(col) is not None]
        if not non_null:
            continue
        try:
            for val in non_null:
                float(val)
        except (TypeError, ValueError):
            pass
        else:
            numeric_cols.append(col)

    dim_cols = [c for c in result_columns if c not in numeric_cols]
    x_col = dim_cols[0] if dim_cols else result_columns[0]
    y_col = numeric_cols[0] if numeric_cols else (result_columns[1] if len(result_columns) > 1 else None)
    return x_col, y_col


def _sse_event(payload: Dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, default=str)}\n\n"


def _build_interaction_response(
    interaction_id: str,
    payload: AskRequest,
    answer_text: str,
    result_columns: List[str],
    result_rows: List[Dict[str, Any]],
    chart_specs: List[ChartSpec],
    enforced_sql: str,
) -> AskResponse:
    return AskResponse(
        interaction_id=interaction_id,
        dataset_id=payload.dataset_id,
        answer_text=answer_text,
        result_columns=result_columns,
        result_rows=result_rows,
        result_row_count=len(result_rows),
        result_col_count=len(result_columns),
        chart_specs=chart_specs,
        trust={"enforced_sql": enforced_sql},
        verification={},
    )


def _normalize_identifier(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _result_numeric_columns(result_rows: List[Dict[str, Any]], result_columns: List[str]) -> List[str]:
    numeric_cols: List[str] = []
    sample = result_rows[:20]
    for col in result_columns:
        values = [row.get(col) for row in sample if row.get(col) is not None]
        if not values:
            continue
        try:
            for value in values:
                float(value)
        except (TypeError, ValueError):
            continue
        numeric_cols.append(col)
    return numeric_cols


def _detect_question_intent(question: str) -> str | None:
    q = (question or "").lower()
    if any(token in q for token in ("trend", "over time", "by month", "by year", "daily", "weekly", "monthly")):
        return "trend"
    if re.search(r"\btop\s+\d+\b", q) or "top " in q:
        return "top_n"
    if "breakdown" in q or " by " in q:
        return "breakdown"
    if any(token in q for token in ("how many", "count", "number of")):
        return "count"
    if any(token in q for token in ("average", "avg", "mean")):
        return "average"
    if any(token in q for token in ("sum", "total")):
        return "sum"
    return None


def verify_query_result(
    question: str,
    result_columns: List[str],
    result_rows: List[Dict[str, Any]],
    available_columns: List[str] | None = None,
) -> Dict[str, Any]:
    issues: List[str] = []
    detected_intent = _detect_question_intent(question)
    row_count = len(result_rows)
    normalized_question = _normalize_identifier(question)
    normalized_result_cols = {_normalize_identifier(col): col for col in result_columns}
    numeric_cols = _result_numeric_columns(result_rows, result_columns)

    if row_count == 0:
        issues.append("Query returned zero rows.")

    if available_columns and " by " in normalized_question:
        missing_group_cols: List[str] = []
        for col in available_columns:
            normalized_col = _normalize_identifier(col)
            if normalized_col and normalized_col in normalized_question and normalized_col not in normalized_result_cols:
                missing_group_cols.append(col)
        if missing_group_cols:
            issues.append(f"Expected grouping columns missing from result: {', '.join(sorted(set(missing_group_cols)))}.")

    if detected_intent in {"count", "average", "sum"} and not numeric_cols and row_count > 0:
        issues.append(f"Intent '{detected_intent}' expected a numeric metric column in the result.")

    if detected_intent == "trend":
        if row_count == 1:
            issues.append("Trend intent returned only one row.")
        if len(result_columns) < 2:
            issues.append("Trend intent expected at least one grouping column and one metric column.")

    if detected_intent == "top_n":
        match = re.search(r"\btop\s+(\d+)\b", normalized_question)
        if match and row_count > int(match.group(1)):
            issues.append(f"Top-N intent expected at most {match.group(1)} rows but got {row_count}.")
        if not numeric_cols and row_count > 0:
            issues.append("Top-N intent expected a numeric ranking column.")

    if detected_intent == "breakdown":
        if len(result_columns) < 2:
            issues.append("Breakdown intent expected grouped result columns.")
        if row_count <= 1:
            issues.append("Breakdown intent returned too few rows.")

    return {
        "ok": len(issues) == 0,
        "issues": issues,
        "row_count": row_count,
        "detected_intent": detected_intent,
    }


def _finalize_chart_specs(
    chart_specs: List[ChartSpec],
    result_columns: List[str],
    min_charts: int,
    max_charts: int,
) -> tuple[List[ChartSpec], bool, List[str]]:
    chart_ok, chart_errors = validate_or_repair_chart_specs(
        chart_specs,
        result_columns=result_columns,
        min_charts=min_charts,
        max_charts=max_charts,
    )
    if chart_ok:
        return chart_specs[:max_charts], True, []
    warnings = list(chart_errors)
    warnings.append("Invalid chart specification detected; falling back to table-only response.")
    return [ChartSpec(chart_type="table", title="Result table")], False, warnings


def _build_trust_metadata(
    enforced_sql: str,
    verification: Dict[str, Any],
    chart_ok: bool,
    chart_warnings: List[str],
) -> Dict[str, Any]:
    score = 100
    reasons: List[str] = []

    if enforced_sql:
        reasons.append("SQL passed contract enforcement.")
    else:
        score -= 30
        reasons.append("No enforced SQL available.")

    if verification.get("row_count", 0) == 0:
        score -= 25
        reasons.append("Query returned zero rows.")

    verification_issues = verification.get("issues", [])
    if verification_issues:
        score -= min(30, 10 * len(verification_issues))
        reasons.extend(verification_issues)
    else:
        reasons.append("Result passed deterministic verification checks.")

    if chart_ok:
        reasons.append("Charts validated against SQL result columns.")
    else:
        score -= 20
        reasons.extend(chart_warnings)

    score = max(0, min(100, score))
    label = "high" if score >= 80 else "medium" if score >= 55 else "low"
    return {
        "enforced_sql": enforced_sql,
        "score": score,
        "label": label,
        "reasons": reasons,
    }


@app.on_event("startup")
def startup_init() -> None:
    try:
        ensure_interaction_logs_columns()
    except Exception as exc:  # pragma: no cover
        logger.warning("Startup DB init skipped: %s", exc)


@app.exception_handler(SQLAlchemyError)
async def handle_sqlalchemy_error(request: Request, exc: SQLAlchemyError) -> JSONResponse:
    logger.warning("Database unavailable for %s: %s", request.url.path, exc)
    return JSONResponse(
        status_code=503,
        content={"detail": "Database temporarily unavailable. Please try again shortly."},
    )


@app.get("/health")
def health() -> Dict[str, Any]:
    return {
        "status": "ok",
        "test_mode": settings.test_mode,
        "app_login_enabled": bool(_configured_app_users()),
    }


@app.post("/auth/login")
def app_login(payload: LoginRequest) -> Dict[str, str]:
    if not _configured_app_users():
        raise HTTPException(
            status_code=503,
            detail="App login is not configured. Set APP_ADMIN_PASSWORD and APP_DEMO_PASSWORD in .env.",
        )
    auth = _authenticate_app_user(payload.username, payload.password)
    if not auth:
        raise HTTPException(status_code=401, detail="Invalid username or password")
    return auth


@app.get("/datasets", response_model=List[DatasetItem])
def get_datasets() -> List[DatasetItem]:
    return [DatasetItem.model_validate(row) for row in fetch_datasets()]


@app.get("/datasets/{dataset_id}/schema", response_model=DatasetSchemaResponse)
def get_dataset_schema(dataset_id: str) -> DatasetSchemaResponse:
    ds = fetch_dataset(dataset_id)
    if not ds:
        raise HTTPException(status_code=404, detail="Dataset not found")

    columns = fetch_table_columns(ds["table_name"], dataset_id=ds["id"])
    sample_rows = fetch_sample_rows(ds["table_name"], limit=8)
    return DatasetSchemaResponse(
        dataset_id=ds["id"],
        display_name=ds["display_name"],
        table_name=ds["table_name"],
        columns=columns,
        sample_rows=sample_rows,
    )


@app.get("/datasets/{dataset_id}/download")
def download_dataset(dataset_id: str) -> StreamingResponse:
    ds = fetch_dataset(dataset_id)
    if not ds:
        raise HTTPException(status_code=404, detail="Dataset not found")
    rows = fetch_table_rows(ds["table_name"])
    df = pd.DataFrame(rows)
    sio = StringIO()
    df.to_csv(sio, index=False)
    sio.seek(0)
    return StreamingResponse(
        iter([sio.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{ds["table_name"]}_full_sample.csv"'},
    )


@app.get("/history", response_model=List[HistoryItem])
def get_history(dataset_id: str = Query(...), limit: int = Query(10, ge=1, le=50)) -> List[HistoryItem]:
    items = fetch_history(dataset_id=dataset_id, limit=limit)
    return [HistoryItem.model_validate({**item, "created_at": str(item["created_at"])}) for item in items]


@app.get("/history/{interaction_id}", response_model=InteractionDetail)
def get_history_detail(interaction_id: str) -> InteractionDetail:
    item = fetch_interaction_detail(interaction_id)
    if not item:
        raise HTTPException(status_code=404, detail="Interaction not found")
    return InteractionDetail.model_validate(item)


@app.put("/datasets/{dataset_id}/columns")
def put_column_descriptions(dataset_id: str, payload: ColumnDescriptionUpdateRequest) -> Dict[str, str]:
    save_column_descriptions(dataset_id, [item.model_dump() for item in payload.columns])
    return {"status": "saved"}


@app.delete("/datasets/{dataset_id}")
def delete_dataset(dataset_id: str, request: Request) -> Dict[str, str]:
    _require_admin(request)
    try:
        deleted = delete_uploaded_dataset(dataset_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "status": "deleted",
        "dataset_id": deleted["dataset_id"],
        "display_name": deleted["display_name"],
    }


@app.get("/kpi")
def get_kpi(dataset_id: str | None = Query(default=None)) -> Dict[str, Any]:
    data = fetch_kpi(dataset_id=dataset_id)
    return {
        "dataset_id": dataset_id,
        "kpi": data,
        "notes": {
            "success_rate_pct": "proxy metric based on non-empty results and no error",
            "task_success_rate_golden_set": "not implemented yet",
        },
    }


@app.post("/feedback")
def post_feedback(payload: FeedbackRequest) -> Dict[str, str]:
    ok = update_feedback(payload.interaction_id, payload.rating, payload.reason)
    if not ok:
        raise HTTPException(status_code=404, detail="Interaction not found")
    return {"status": "saved"}


@app.post("/ask", response_model=AskResponse)
async def ask(payload: AskRequest, request: Request) -> AskResponse:
    t0 = time.perf_counter()
    requester_ip = request.client.host if request.client else "unknown"
    word_count = len([w for w in payload.question.strip().split() if w])
    if word_count > QUESTION_WORD_LIMIT:
        raise HTTPException(status_code=400, detail=f"Question limit exceeded: max {QUESTION_WORD_LIMIT} words.")

    if settings.test_mode and requester_ip not in LOCALHOST_EXEMPT_IPS:
        recent_ip_count = count_recent_requests_by_ip(requester_ip=requester_ip, window_hours=10)
        if recent_ip_count >= 7:
            raise HTTPException(
                status_code=429,
                detail="Usage limit reached: max 7 requests per 10 hours in TEST MODE.",
            )

    if not _is_data_related(payload.question, payload.language):
        answer_text = "I can only answer data-analysis questions on the selected dataset. Please ask a data question."
        interaction_id = insert_interaction_log(
            {
                "dataset_id": payload.dataset_id,
                "requester_ip": requester_ip,
                "user_question": payload.question,
                "groq_sql": "",
                "enforced_sql": "",
                "result_row_count": 0,
                "result_col_count": 0,
                "result_preview": json.dumps([], default=str),
                "chart_specs": json.dumps([], default=str),
                "final_answer_text": answer_text,
                "models_used": json.dumps({"groq_model": settings.groq_model, "openai_model": settings.openai_model}),
                "latency_ms_total": int((time.perf_counter() - t0) * 1000),
                "latency_ms_sql": 0,
                "latency_ms_llm": 0,
                "error_type": ErrorType.validation.value,
                "error_message": "non_data_prompt_refused",
            }
        )
        return AskResponse(
            interaction_id=interaction_id,
            dataset_id=payload.dataset_id,
            answer_text=answer_text,
            result_columns=[],
            result_rows=[],
            result_row_count=0,
            result_col_count=0,
            chart_specs=[],
            trust={"enforced_sql": ""},
            verification={},
        )

    ds = fetch_dataset(payload.dataset_id)
    if not ds:
        raise HTTPException(status_code=404, detail="Dataset not found")

    columns = fetch_table_columns(ds["table_name"], dataset_id=ds["id"])
    if not columns:
        raise HTTPException(status_code=500, detail="Dataset schema unavailable")
    sample_rows = fetch_sample_rows(ds["table_name"], limit=3)

    groq_sql = ""
    enforced_sql = ""
    chart_specs = []
    result_rows: List[Dict[str, Any]] = []
    answer_text = ""
    error_type = None
    error_message = None
    latency_sql_ms = 0
    latency_llm_ms = 0
    enforcement_notes: List[str] = []

    try:
        llm_start = time.perf_counter()
        stage_a = await call_groq_stage_a(
            question=payload.question,
            question_language=payload.language,
            table_name=ds["table_name"],
            columns=columns,
            sample_rows=sample_rows,
            max_rows=settings.max_rows,
            max_cols=settings.max_cols,
            min_charts=settings.min_charts,
            max_charts=settings.max_charts,
            provider=payload.provider,
            model=payload.model or None,
        )
        latency_llm_ms += int((time.perf_counter() - llm_start) * 1000)
        groq_sql = stage_a.sql

        sql_start = time.perf_counter()
        guard = enforce_sql_contract(
            raw_sql=stage_a.sql,
            table_name=ds["table_name"],
            allowed_columns=[c["column_name"] for c in columns],
            max_rows=settings.max_rows,
            max_cols=settings.max_cols,
        )
        enforced_sql = guard.enforced_sql
        enforcement_notes.extend(guard.enforcement_notes)
        result_rows = execute_sql(enforced_sql)
        latency_sql_ms = int((time.perf_counter() - sql_start) * 1000)

    except (SQLValidationError, LLMError, Exception) as first_exc:
        try:
            llm_retry_start = time.perf_counter()
            retry = await call_groq_stage_a(
                question=payload.question,
                question_language=payload.language,
                table_name=ds["table_name"],
                columns=columns,
                sample_rows=sample_rows,
                max_rows=settings.max_rows,
                max_cols=settings.max_cols,
                min_charts=settings.min_charts,
                max_charts=settings.max_charts,
                provider=payload.provider,
                model=payload.model or None,
                strict_retry=True,
            )
            latency_llm_ms += int((time.perf_counter() - llm_retry_start) * 1000)
            groq_sql = retry.sql

            sql_retry_start = time.perf_counter()
            guard = enforce_sql_contract(
                raw_sql=retry.sql,
                table_name=ds["table_name"],
                allowed_columns=[c["column_name"] for c in columns],
                max_rows=settings.max_rows,
                max_cols=settings.max_cols,
            )
            enforced_sql = guard.enforced_sql
            enforcement_notes.extend(guard.enforcement_notes)
            result_rows = execute_sql(enforced_sql)
            latency_sql_ms = int((time.perf_counter() - sql_retry_start) * 1000)
            stage_a = retry
        except Exception as retry_exc:
            error_type = ErrorType.sql.value
            error_message = f"{type(retry_exc).__name__}: {retry_exc}"
            answer_text = "I could not generate a safe query for this request. Please rephrase with explicit columns or date range."
            interaction_id = insert_interaction_log(
                {
                    "dataset_id": payload.dataset_id,
                    "requester_ip": requester_ip,
                    "user_question": payload.question,
                    "groq_sql": groq_sql,
                    "enforced_sql": enforced_sql,
                    "result_row_count": 0,
                    "result_col_count": 0,
                    "result_preview": json.dumps([], default=str),
                    "chart_specs": json.dumps([], default=str),
                    "final_answer_text": answer_text,
                    "models_used": json.dumps(
                        {"groq_model": settings.groq_model, "openai_model": settings.openai_model}
                    ),
                    "latency_ms_total": int((time.perf_counter() - t0) * 1000),
                    "latency_ms_sql": latency_sql_ms,
                    "latency_ms_llm": latency_llm_ms,
                    "error_type": error_type,
                    "error_message": error_message,
                }
            )
            return AskResponse(
                interaction_id=interaction_id,
                dataset_id=payload.dataset_id,
                answer_text=answer_text,
                result_columns=[],
                result_rows=[],
                result_row_count=0,
                result_col_count=0,
                chart_specs=[],
                trust={
                    "enforced_sql": enforced_sql,
                },
                verification={},
            )

    chart_specs = stage_a.chart_specs

    if result_rows:
        result_columns = list(result_rows[0].keys())[: settings.max_cols]
        if len(result_columns) < len(list(result_rows[0].keys())):
            enforcement_notes.append(f"Trimmed output columns to first {settings.max_cols} after execution.")
        result_rows = [{k: row.get(k) for k in result_columns} for row in result_rows[: settings.max_rows]]
    else:
        result_columns = []
        chart_specs = [ChartSpec(chart_type="table", title="No data to chart")]

    requested_types = _requested_chart_types(payload.question)
    if requested_types and result_rows and result_columns:
        existing_types = {c.chart_type.value for c in chart_specs}
        x_col, y_col = _pick_xy_for_chart(result_rows, result_columns)

        for req_type in requested_types:
            if req_type in existing_types:
                continue
            if req_type in {"bar", "pie", "line"} and x_col and y_col:
                chart_specs.append(
                    ChartSpec(
                        chart_type=req_type,
                        title=f"{req_type.title()} chart",
                        x=x_col,
                        y=y_col,
                    )
                )
                enforcement_notes.append(f"Added missing requested chart type: {req_type}.")
            elif req_type == "table":
                chart_specs.append(ChartSpec(chart_type="table", title="Result table"))
                enforcement_notes.append("Added missing requested chart type: table.")

        if len(chart_specs) > settings.max_charts:
            requested_set = set(requested_types)
            requested_specs = [c for c in chart_specs if c.chart_type.value in requested_set]
            other_specs = [c for c in chart_specs if c.chart_type.value not in requested_set]
            chart_specs = (requested_specs + other_specs)[: settings.max_charts]

    verification = verify_query_result(
        question=payload.question,
        result_columns=result_columns,
        result_rows=result_rows,
        available_columns=[c["column_name"] for c in columns],
    )
    chart_specs, chart_ok, chart_warnings = _finalize_chart_specs(
        chart_specs,
        result_columns=result_columns,
        min_charts=settings.min_charts,
        max_charts=settings.max_charts,
    )
    if chart_warnings:
        enforcement_notes.extend(chart_warnings)
    trust = _build_trust_metadata(
        enforced_sql=enforced_sql,
        verification=verification,
        chart_ok=chart_ok,
        chart_warnings=chart_warnings,
    )

    llm_start = time.perf_counter()
    answer_text, _ = await call_openai_summary(
        question=payload.question,
        language=payload.language,
        result_columns=result_columns,
        result_rows=result_rows,
        provider=payload.provider,
        model=payload.model or None,
    )
    latency_llm_ms += int((time.perf_counter() - llm_start) * 1000)

    if not result_rows:
        answer_text = (
            f"No matching records found for your question. Try narrowing or widening filters (for example, adjust dates or category terms).\n\n{answer_text}"
        )

    row_count = len(result_rows)
    col_count = len(result_columns)

    interaction_id = insert_interaction_log(
        {
            "dataset_id": payload.dataset_id,
            "requester_ip": requester_ip,
            "user_question": payload.question,
            "groq_sql": groq_sql,
            "enforced_sql": enforced_sql,
            "result_row_count": row_count,
            "result_col_count": col_count,
            "result_preview": json.dumps(result_rows[:5], default=str),
            "chart_specs": json.dumps([c.model_dump() for c in chart_specs], default=str),
            "final_answer_text": answer_text,
            "models_used": json.dumps({"groq_model": settings.groq_model, "openai_model": settings.openai_model}),
            "latency_ms_total": int((time.perf_counter() - t0) * 1000),
            "latency_ms_sql": latency_sql_ms,
            "latency_ms_llm": latency_llm_ms,
            "error_type": error_type,
            "error_message": error_message,
        }
    )

    return AskResponse(
        interaction_id=interaction_id,
        dataset_id=payload.dataset_id,
        answer_text=answer_text,
        result_columns=result_columns,
        result_rows=result_rows,
        result_row_count=row_count,
        result_col_count=col_count,
        chart_specs=chart_specs,
        trust=trust,
        verification=verification,
    )


@app.post("/ask/stream")
async def ask_stream(payload: AskRequest, request: Request) -> StreamingResponse:
    async def event_stream() -> AsyncGenerator[str, None]:
        t0 = time.perf_counter()
        requester_ip = request.client.host if request.client else "unknown"
        word_count = len([w for w in payload.question.strip().split() if w])
        if word_count > QUESTION_WORD_LIMIT:
            yield _sse_event({"type": "error", "message": f"Question limit exceeded: max {QUESTION_WORD_LIMIT} words."})
            return

        if settings.test_mode and requester_ip not in LOCALHOST_EXEMPT_IPS:
            recent_ip_count = count_recent_requests_by_ip(requester_ip=requester_ip, window_hours=10)
            if recent_ip_count >= 7:
                yield _sse_event({"type": "error", "message": "Usage limit reached: max 7 requests per 10 hours in TEST MODE."})
                return

        if not _is_data_related(payload.question, payload.language):
            answer_text = "I can only answer data-analysis questions on the selected dataset. Please ask a data question."
            interaction_id = insert_interaction_log(
                {
                    "dataset_id": payload.dataset_id,
                    "requester_ip": requester_ip,
                    "user_question": payload.question,
                    "groq_sql": "",
                    "enforced_sql": "",
                    "result_row_count": 0,
                    "result_col_count": 0,
                    "result_preview": json.dumps([], default=str),
                    "chart_specs": json.dumps([], default=str),
                    "final_answer_text": answer_text,
                    "models_used": json.dumps({"groq_model": settings.groq_model, "openai_model": settings.openai_model}),
                    "latency_ms_total": int((time.perf_counter() - t0) * 1000),
                    "latency_ms_sql": 0,
                    "latency_ms_llm": 0,
                    "error_type": ErrorType.validation.value,
                    "error_message": "non_data_prompt_refused",
                }
            )
            yield _sse_event(
                {
                    "type": "complete",
                    "interaction_id": interaction_id,
                    "dataset_id": payload.dataset_id,
                    "answer": answer_text,
                    "columns": [],
                    "rows": [],
                    "charts": [],
                    "sql": "",
                    "trust": {"enforced_sql": "", "score": 0, "label": "low", "reasons": [answer_text]},
                    "verification": {},
                }
            )
            return

        ds = fetch_dataset(payload.dataset_id)
        if not ds:
            yield _sse_event({"type": "error", "message": "Dataset not found"})
            return

        columns = fetch_table_columns(ds["table_name"], dataset_id=ds["id"])
        if not columns:
            yield _sse_event({"type": "error", "message": "Dataset schema unavailable"})
            return
        sample_rows = fetch_sample_rows(ds["table_name"], limit=3)

        groq_sql = ""
        enforced_sql = ""
        chart_specs: List[ChartSpec] = []
        result_rows: List[Dict[str, Any]] = []
        result_columns: List[str] = []
        error_type = None
        error_message = None
        latency_sql_ms = 0
        latency_llm_ms = 0
        enforcement_notes: List[str] = []

        try:
            yield _sse_event({"type": "status", "message": "Generating SQL..."})
            llm_start = time.perf_counter()
            stage_a = await call_groq_stage_a(
                question=payload.question,
                question_language=payload.language,
                table_name=ds["table_name"],
                columns=columns,
                sample_rows=sample_rows,
                max_rows=settings.max_rows,
                max_cols=settings.max_cols,
                min_charts=settings.min_charts,
                max_charts=settings.max_charts,
                provider=payload.provider,
                model=payload.model or None,
            )
            latency_llm_ms += int((time.perf_counter() - llm_start) * 1000)
            groq_sql = stage_a.sql

            yield _sse_event({"type": "status", "message": "Executing query..."})
            sql_start = time.perf_counter()
            guard = enforce_sql_contract(
                raw_sql=stage_a.sql,
                table_name=ds["table_name"],
                allowed_columns=[c["column_name"] for c in columns],
                max_rows=settings.max_rows,
                max_cols=settings.max_cols,
            )
            enforced_sql = guard.enforced_sql
            enforcement_notes.extend(guard.enforcement_notes)
            result_rows = execute_sql(enforced_sql)
            latency_sql_ms = int((time.perf_counter() - sql_start) * 1000)
        except (SQLValidationError, LLMError, Exception):
            try:
                yield _sse_event({"type": "status", "message": "Retrying with stricter SQL..."})
                llm_retry_start = time.perf_counter()
                retry = await call_groq_stage_a(
                    question=payload.question,
                    question_language=payload.language,
                    table_name=ds["table_name"],
                    columns=columns,
                    sample_rows=sample_rows,
                    max_rows=settings.max_rows,
                    max_cols=settings.max_cols,
                    min_charts=settings.min_charts,
                    max_charts=settings.max_charts,
                    provider=payload.provider,
                    model=payload.model or None,
                    strict_retry=True,
                )
                latency_llm_ms += int((time.perf_counter() - llm_retry_start) * 1000)
                groq_sql = retry.sql
                sql_retry_start = time.perf_counter()
                guard = enforce_sql_contract(
                    raw_sql=retry.sql,
                    table_name=ds["table_name"],
                    allowed_columns=[c["column_name"] for c in columns],
                    max_rows=settings.max_rows,
                    max_cols=settings.max_cols,
                )
                enforced_sql = guard.enforced_sql
                enforcement_notes.extend(guard.enforcement_notes)
                result_rows = execute_sql(enforced_sql)
                latency_sql_ms = int((time.perf_counter() - sql_retry_start) * 1000)
                stage_a = retry
            except Exception as retry_exc:
                error_type = ErrorType.sql.value
                error_message = f"{type(retry_exc).__name__}: {retry_exc}"
                answer_text = "I could not generate a safe query for this request. Please rephrase with explicit columns or date range."
                interaction_id = insert_interaction_log(
                    {
                        "dataset_id": payload.dataset_id,
                        "requester_ip": requester_ip,
                        "user_question": payload.question,
                        "groq_sql": groq_sql,
                        "enforced_sql": enforced_sql,
                        "result_row_count": 0,
                        "result_col_count": 0,
                        "result_preview": json.dumps([], default=str),
                        "chart_specs": json.dumps([], default=str),
                        "final_answer_text": answer_text,
                        "models_used": json.dumps({"groq_model": settings.groq_model, "openai_model": settings.openai_model}),
                        "latency_ms_total": int((time.perf_counter() - t0) * 1000),
                        "latency_ms_sql": latency_sql_ms,
                        "latency_ms_llm": latency_llm_ms,
                        "error_type": error_type,
                        "error_message": error_message,
                    }
                )
                yield _sse_event(
                    {
                        "type": "complete",
                        "interaction_id": interaction_id,
                        "dataset_id": payload.dataset_id,
                        "answer": answer_text,
                        "columns": [],
                        "rows": [],
                        "charts": [],
                        "sql": enforced_sql,
                        "trust": {
                            "enforced_sql": enforced_sql,
                            "score": 0,
                            "label": "low",
                            "reasons": [answer_text],
                        },
                        "verification": {},
                    }
                )
                return

        chart_specs = stage_a.chart_specs
        if result_rows:
            result_columns = list(result_rows[0].keys())[: settings.max_cols]
            if len(result_columns) < len(list(result_rows[0].keys())):
                enforcement_notes.append(f"Trimmed output columns to first {settings.max_cols} after execution.")
            result_rows = [{k: row.get(k) for k in result_columns} for row in result_rows[: settings.max_rows]]
        else:
            result_columns = []
            chart_specs = [ChartSpec(chart_type="table", title="No data to chart")]

        requested_types = _requested_chart_types(payload.question)
        if requested_types and result_rows and result_columns:
            existing_types = {c.chart_type.value for c in chart_specs}
            x_col, y_col = _pick_xy_for_chart(result_rows, result_columns)
            for req_type in requested_types:
                if req_type in existing_types:
                    continue
                if req_type in {"bar", "pie", "line"} and x_col and y_col:
                    chart_specs.append(ChartSpec(chart_type=req_type, title=f"{req_type.title()} chart", x=x_col, y=y_col))
                elif req_type == "table":
                    chart_specs.append(ChartSpec(chart_type="table", title="Result table"))
            if len(chart_specs) > settings.max_charts:
                chart_specs = chart_specs[: settings.max_charts]

        verification = verify_query_result(
            question=payload.question,
            result_columns=result_columns,
            result_rows=result_rows,
            available_columns=[c["column_name"] for c in columns],
        )
        chart_specs, chart_ok, chart_warnings = _finalize_chart_specs(
            chart_specs,
            result_columns=result_columns,
            min_charts=settings.min_charts,
            max_charts=settings.max_charts,
        )
        if chart_warnings:
            enforcement_notes.extend(chart_warnings)
        trust = _build_trust_metadata(
            enforced_sql=enforced_sql,
            verification=verification,
            chart_ok=chart_ok,
            chart_warnings=chart_warnings,
        )

        yield _sse_event({"type": "sql_complete", "sql": enforced_sql, "trust": trust})
        yield _sse_event({"type": "table", "columns": result_columns, "rows": result_rows, "verification": verification})
        yield _sse_event({"type": "charts", "specs": [c.model_dump() for c in chart_specs], "trust": trust})
        yield _sse_event({"type": "status", "message": "Generating answer..."})

        answer_parts: List[str] = []
        async for chunk, stream_error in call_openai_summary_stream(
            question=payload.question,
            language=payload.language,
            result_columns=result_columns,
            result_rows=result_rows,
            provider=payload.provider,
            model=payload.model or None,
        ):
            if stream_error:
                yield _sse_event({"type": "error", "message": stream_error})
                return
            answer_parts.append(chunk)
            yield _sse_event({"type": "answer_chunk", "text": chunk})

        answer_text = "".join(answer_parts).strip()
        if not result_rows:
            answer_text = (
                f"No matching records found for your question. Try narrowing or widening filters (for example, adjust dates or category terms).\n\n{answer_text}"
            ).strip()

        interaction_id = insert_interaction_log(
            {
                "dataset_id": payload.dataset_id,
                "requester_ip": requester_ip,
                "user_question": payload.question,
                "groq_sql": groq_sql,
                "enforced_sql": enforced_sql,
                "result_row_count": len(result_rows),
                "result_col_count": len(result_columns),
                "result_preview": json.dumps(result_rows[:5], default=str),
                "chart_specs": json.dumps([c.model_dump() for c in chart_specs], default=str),
                "final_answer_text": answer_text,
                "models_used": json.dumps({"groq_model": settings.groq_model, "openai_model": settings.openai_model}),
                "latency_ms_total": int((time.perf_counter() - t0) * 1000),
                "latency_ms_sql": latency_sql_ms,
                "latency_ms_llm": latency_llm_ms,
                "error_type": error_type,
                "error_message": error_message,
            }
        )
        yield _sse_event(
            {
                "type": "complete",
                "interaction_id": interaction_id,
                "dataset_id": payload.dataset_id,
                "answer": answer_text,
                "columns": result_columns,
                "rows": result_rows,
                "charts": [c.model_dump() for c in chart_specs],
                "sql": enforced_sql,
                "trust": trust,
                "verification": verification,
            }
        )

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@app.post("/datasets/upload")
async def upload_dataset(
    file: UploadFile = File(...),
    display_name: str = Form(...),
    description: str | None = Form(default=None),
    convert_date_like_text: bool = Form(default=True),
) -> Dict[str, Any]:
    if not display_name or not display_name.strip():
        logger.warning("Upload rejected: missing display_name")
        raise HTTPException(status_code=400, detail="display_name is required")
    if not file.filename:
        logger.warning("Upload rejected: missing file name")
        raise HTTPException(status_code=400, detail="A CSV file is required")
    if not file.filename.lower().endswith(".csv"):
        logger.warning("Upload rejected: unsupported file type filename=%s", file.filename)
        raise HTTPException(status_code=400, detail="Only CSV uploads are supported in phase 1")

    raw_bytes = await file.read()
    if not raw_bytes:
        logger.warning("Upload rejected: empty file filename=%s", file.filename)
        raise HTTPException(status_code=400, detail="Uploaded file is empty")
    max_upload_bytes = max(1, settings.upload_max_mb) * 1024 * 1024
    if len(raw_bytes) > max_upload_bytes:
        logger.warning(
            "Upload rejected: file too large filename=%s size_bytes=%s max_bytes=%s",
            file.filename,
            len(raw_bytes),
            max_upload_bytes,
        )
        raise HTTPException(status_code=400, detail=f"File too large (max {settings.upload_max_mb} MB)")

    try:
        decoded = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        decoded = raw_bytes.decode("utf-8-sig", errors="replace")

    try:
        df = pd.read_csv(StringIO(decoded))
    except Exception as exc:
        logger.warning("Upload rejected: CSV parse failed filename=%s error=%s", file.filename, exc)
        raise HTTPException(status_code=400, detail=f"Could not parse CSV: {exc}") from exc

    logger.info(
        "Upload parsed: filename=%s display_name=%s rows=%s columns=%s",
        file.filename,
        display_name.strip(),
        len(df),
        len(df.columns),
    )

    try:
        result = create_uploaded_dataset(
            display_name=display_name,
            description=description,
            df=df,
            convert_date_like_text=convert_date_like_text,
        )
    except ValueError as exc:
        logger.warning("Upload rejected after validation filename=%s error=%s", file.filename, exc)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Upload failed filename=%s", file.filename)
        raise HTTPException(status_code=500, detail=f"Upload failed: {exc}") from exc

    return result
