from __future__ import annotations

import json
import logging
import re
import time
from io import StringIO
from typing import Any, Dict, List

try:
    import fireducks.pandas as pd
except Exception:  # pragma: no cover
    import pandas as pd
from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy.exc import SQLAlchemyError

from shared.contracts import (
    AskRequest,
    AskResponse,
    ChartSpec,
    DatasetItem,
    DatasetSchemaResponse,
    ErrorType,
    FeedbackRequest,
    HistoryItem,
)

from .config import settings
from .db import (
    create_uploaded_dataset,
    count_recent_requests_by_ip,
    ensure_interaction_logs_columns,
    execute_sql,
    fetch_dataset,
    fetch_datasets,
    fetch_kpi,
    fetch_history,
    fetch_sample_rows,
    fetch_table_rows,
    fetch_table_columns,
    insert_interaction_log,
    update_feedback,
)
from .llm import (
    LLMError,
    call_groq_stage_a,
    call_openai_summary,
    regenerate_chart_specs,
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

DATA_KEYWORDS = {
    "sales",
    "revenue",
    "qty",
    "quantity",
    "customer",
    "month",
    "week",
    "day",
    "trend",
    "top",
    "count",
    "average",
    "sum",
    "region",
    "delivery",
    "order",
    "dataset",
    "chart",
    "kpi",
    "analysis",
    "report",
    "insight",
    "insights",
    "summary",
    "summarize",
    "overview",
    "breakdown",
    "performance",
}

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


def _is_data_related(question: str, language: str = "English") -> bool:
    if (language or "").strip().lower() != "english":
        # Keyword gate is English-only; avoid false negatives for multilingual prompts.
        return True
    q = question.lower()
    if any(cue in q for cue in NON_DATA_CUES):
        return False
    return any(k in q for k in DATA_KEYWORDS)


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

    numeric_cols: List[str] = []
    for col in result_columns:
        for row in result_rows:
            val = row.get(col)
            if val is None:
                continue
            try:
                float(val)
            except (TypeError, ValueError):
                break
            else:
                numeric_cols.append(col)
                break

    dim_cols = [c for c in result_columns if c not in numeric_cols]
    x_col = dim_cols[0] if dim_cols else result_columns[0]
    y_col = numeric_cols[0] if numeric_cols else (result_columns[1] if len(result_columns) > 1 else None)
    return x_col, y_col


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
    return {"status": "ok", "test_mode": settings.test_mode}


@app.get("/datasets", response_model=List[DatasetItem])
def get_datasets() -> List[DatasetItem]:
    return [DatasetItem.model_validate(row) for row in fetch_datasets()]


@app.get("/datasets/{dataset_id}/schema", response_model=DatasetSchemaResponse)
def get_dataset_schema(dataset_id: str) -> DatasetSchemaResponse:
    ds = fetch_dataset(dataset_id)
    if not ds:
        raise HTTPException(status_code=404, detail="Dataset not found")

    columns = fetch_table_columns(ds["table_name"])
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
        )

    ds = fetch_dataset(payload.dataset_id)
    if not ds:
        raise HTTPException(status_code=404, detail="Dataset not found")

    columns = fetch_table_columns(ds["table_name"])
    if not columns:
        raise HTTPException(status_code=500, detail="Dataset schema unavailable")
    sample_rows = fetch_sample_rows(ds["table_name"], limit=5)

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

    charts_ok, chart_errors = validate_or_repair_chart_specs(
        chart_specs,
        result_columns=result_columns,
        min_charts=settings.min_charts,
        max_charts=settings.max_charts,
    )
    if not charts_ok:
        repaired = await regenerate_chart_specs(
            result_columns=result_columns,
            existing_specs=chart_specs,
            min_charts=settings.min_charts,
            max_charts=settings.max_charts,
        )
        charts_ok, _ = validate_or_repair_chart_specs(
            repaired,
            result_columns=result_columns,
            min_charts=settings.min_charts,
            max_charts=settings.max_charts,
        )
        if charts_ok:
            chart_specs = repaired
            enforcement_notes.append("Regenerated chart specs to match enforced result columns.")
        else:
            chart_specs = chart_specs[: settings.max_charts]
            enforcement_notes.append("Some chart specs were invalid and could not be fully repaired.")
            if chart_errors:
                enforcement_notes.append("; ".join(chart_errors))

    llm_start = time.perf_counter()
    answer_text, _ = await call_openai_summary(
        question=payload.question,
        language=payload.language,
        result_columns=result_columns,
        result_rows=result_rows,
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
        trust={
            "enforced_sql": enforced_sql,
        },
    )


@app.post("/datasets/upload")
async def upload_dataset(
    file: UploadFile = File(...),
    display_name: str = Form(...),
    description: str | None = Form(default=None),
) -> Dict[str, Any]:
    if not display_name or not display_name.strip():
        raise HTTPException(status_code=400, detail="display_name is required")
    if not file.filename:
        raise HTTPException(status_code=400, detail="A CSV file is required")
    if not file.filename.lower().endswith(".csv"):
        raise HTTPException(status_code=400, detail="Only CSV uploads are supported in phase 1")

    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Uploaded file is empty")
    max_upload_bytes = max(1, settings.upload_max_mb) * 1024 * 1024
    if len(raw_bytes) > max_upload_bytes:
        raise HTTPException(status_code=400, detail=f"File too large (max {settings.upload_max_mb} MB)")

    try:
        decoded = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        decoded = raw_bytes.decode("utf-8-sig", errors="replace")

    try:
        df = pd.read_csv(StringIO(decoded))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Could not parse CSV: {exc}") from exc

    try:
        result = create_uploaded_dataset(
            display_name=display_name,
            description=description,
            df=df,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Upload failed: {exc}") from exc

    return result
