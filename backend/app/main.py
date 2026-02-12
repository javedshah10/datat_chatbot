from __future__ import annotations

import json
import time
from typing import Any, Dict, List

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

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
    execute_sql,
    fetch_dataset,
    fetch_datasets,
    fetch_history,
    fetch_sample_rows,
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

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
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
    sample_rows = fetch_sample_rows(ds["table_name"], limit=5)
    return DatasetSchemaResponse(
        dataset_id=ds["id"],
        display_name=ds["display_name"],
        table_name=ds["table_name"],
        columns=columns,
        sample_rows=sample_rows,
    )


@app.get("/history", response_model=List[HistoryItem])
def get_history(dataset_id: str = Query(...), limit: int = Query(10, ge=1, le=50)) -> List[HistoryItem]:
    items = fetch_history(dataset_id=dataset_id, limit=limit)
    return [HistoryItem.model_validate({**item, "created_at": str(item["created_at"])}) for item in items]


@app.post("/feedback")
def post_feedback(payload: FeedbackRequest) -> Dict[str, str]:
    ok = update_feedback(payload.interaction_id, payload.rating, payload.reason)
    if not ok:
        raise HTTPException(status_code=404, detail="Interaction not found")
    return {"status": "saved"}


@app.post("/ask", response_model=AskResponse)
async def ask(payload: AskRequest) -> AskResponse:
    t0 = time.perf_counter()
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
                    "user_question": payload.question,
                    "groq_sql": groq_sql,
                    "enforced_sql": enforced_sql,
                    "result_row_count": 0,
                    "result_col_count": 0,
                    "result_preview": json.dumps([]),
                    "chart_specs": json.dumps([]),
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
                    "groq_sql": groq_sql,
                    "enforced_sql": enforced_sql,
                    "enforcement_note": "; ".join(enforcement_notes) if enforcement_notes else "No enforcement adjustments applied.",
                    "row_count": 0,
                    "col_count": 0,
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
            "user_question": payload.question,
            "groq_sql": groq_sql,
            "enforced_sql": enforced_sql,
            "result_row_count": row_count,
            "result_col_count": col_count,
            "result_preview": json.dumps(result_rows[:5]),
            "chart_specs": json.dumps([c.model_dump() for c in chart_specs]),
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
            "groq_sql": groq_sql,
            "enforced_sql": enforced_sql,
            "enforcement_note": "; ".join(enforcement_notes) if enforcement_notes else "No enforcement adjustments applied.",
            "row_count": row_count,
            "col_count": col_count,
            "contract": f"SELECT-only, <= {settings.max_rows} rows, <= {settings.max_cols} cols",
            "test_mode": settings.test_mode,
        },
    )


@app.post("/datasets/upload")
def upload_placeholder() -> Dict[str, str]:
    if settings.test_mode:
        raise HTTPException(status_code=403, detail="TEST MODE: uploads are disabled")
    raise HTTPException(status_code=501, detail="Upload flow not implemented yet")
