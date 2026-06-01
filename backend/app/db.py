from __future__ import annotations

import re
import json
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from uuid import uuid4

import pandas as pd
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from .config import settings


engine: Engine = create_engine(settings.supabase_sqlalchemy_url, pool_pre_ping=True, future=True)
logger = logging.getLogger(__name__)
ROLE_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
IDENTIFIER_RE = re.compile(r"[^a-zA-Z0-9_]+")
SAFE_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
GENERIC_DESCRIPTION_HINTS = {
    "date": "date or timestamp field",
    "time": "time-based field",
    "year": "year value",
    "month": "month value",
    "week": "week value",
    "day": "day value",
    "region": "geographic region",
    "country": "country name",
    "city": "city name",
    "state": "state or province",
    "customer": "customer identifier or name",
    "client": "client identifier or name",
    "product": "product identifier or name",
    "category": "category or grouping field",
    "segment": "business segment or grouping",
    "status": "status indicator",
    "type": "type or classification",
    "amount": "numeric amount",
    "sales": "sales amount or measure",
    "revenue": "revenue amount",
    "price": "price value",
    "cost": "cost amount",
    "profit": "profit amount",
    "qty": "quantity measure",
    "quantity": "quantity measure",
    "count": "count measure",
    "rate": "rate or percentage",
    "score": "score or rating",
    "name": "display name or label",
    "id": "record identifier",
    "code": "reference code",
}


def _is_missing_like(value: Any) -> bool:
    if value is None:
        return True
    try:
        if pd.isna(value):
            return True
    except Exception:
        pass
    text_value = str(value).strip()
    return not text_value or text_value.lower() == "nat"


def _normalize_cell_value(value: Any) -> Any:
    if _is_missing_like(value):
        return None
    if isinstance(value, datetime):
        return value
    if hasattr(value, "item") and not isinstance(value, (str, bytes, dict, list, tuple, set)):
        try:
            return value.item()
        except Exception:
            pass
    return value


def _stringify_example_value(value: Any) -> str | None:
    value = _normalize_cell_value(value)
    if value is None:
        return None
    if isinstance(value, datetime):
        try:
            return pd.Timestamp(value).tz_convert(timezone.utc).isoformat()
        except Exception:
            return value.isoformat() if hasattr(value, "isoformat") else str(value)
    return str(value).strip() or None


def _dataframe_to_records(df: pd.DataFrame, limit: int | None = None) -> List[Dict[str, Any]]:
    rows_df = df.head(limit) if limit is not None else df
    records: List[Dict[str, Any]] = []
    columns = list(rows_df.columns)
    for row in rows_df.itertuples(index=False, name=None):
        record: Dict[str, Any] = {}
        for column_name, value in zip(columns, row):
            record[column_name] = _normalize_cell_value(value)
        records.append(record)
    return records


def _datasets_uses_legacy_columns() -> bool:
    sql = text(
        """
        SELECT column_name
        FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'datasets'
        """
    )
    with engine.connect() as conn:
        cols = {row[0] for row in conn.execute(sql).all()}
    return "dataset_key" in cols and "source_table" in cols


def _dataset_metadata_columns() -> set[str]:
    sql = text(
        """
        SELECT column_name
        FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'dataset_metadata'
        """
    )
    with engine.connect() as conn:
        return {row[0] for row in conn.execute(sql).all()}


def _dataset_metadata_key_column() -> str:
    cols = _dataset_metadata_columns()
    if "dataset_id" in cols:
        return "dataset_id"
    if "dataset_key" in cols:
        return "dataset_key"
    raise RuntimeError("dataset_metadata table is missing dataset_id/dataset_key column")


def _normalize_json_list(value: Any) -> List[Dict[str, Any]]:
    if not value:
        return []
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return []
    if isinstance(value, list):
        return [dict(item) for item in value if isinstance(item, dict)]
    return []


def _generate_column_description(column_name: str, data_type: str) -> str:
    normalized = (column_name or "").strip().lower().replace("_", " ")
    label = normalized.replace(" id", " identifier").strip() or "column"
    for token, description in GENERIC_DESCRIPTION_HINTS.items():
        if token in normalized:
            return f"{label} ({data_type}): {description}"
    if "int" in data_type or "double" in data_type or "numeric" in data_type:
        return f"{label} ({data_type}): numeric measure used in analysis"
    if "time" in data_type or "date" in data_type:
        return f"{label} ({data_type}): date or time field used for trends"
    if "bool" in data_type:
        return f"{label} ({data_type}): yes/no or true/false indicator"
    return f"{label} ({data_type}): source field from the selected dataset"


def _fetch_dataset_metadata_items(dataset_id: str) -> List[Dict[str, Any]]:
    metadata_key = _dataset_metadata_key_column()
    sql = text(
        f"""
        SELECT columns
        FROM public.dataset_metadata
        WHERE {metadata_key} = :dataset_id
        """
    )
    with engine.connect() as conn:
        row = conn.execute(sql, {"dataset_id": dataset_id}).mappings().first()
    return _normalize_json_list(row["columns"]) if row and "columns" in row else []


def _upsert_dataset_metadata(dataset_id: str, columns: List[Dict[str, Any]]) -> None:
    metadata_cols = _dataset_metadata_columns()
    if "dataset_id" in metadata_cols:
        metadata_key = "dataset_id"
    elif "dataset_key" in metadata_cols:
        metadata_key = "dataset_key"
    else:
        raise RuntimeError("dataset_metadata table is missing dataset_id/dataset_key column")
    update_set = "columns = EXCLUDED.columns"
    if "updated_at" in metadata_cols:
        update_set += ", updated_at = now()"
    sql = text(
        f"""
        INSERT INTO public.dataset_metadata ({metadata_key}, columns)
        VALUES (:dataset_ref, CAST(:columns AS jsonb))
        ON CONFLICT ({metadata_key}) DO UPDATE
        SET {update_set}
        """
    )
    with engine.begin() as conn:
        conn.execute(sql, {"dataset_ref": dataset_id, "columns": json.dumps(columns)})


def fetch_datasets() -> List[Dict[str, Any]]:
    if _datasets_uses_legacy_columns():
        sql = text(
            """
            SELECT
                dataset_key AS id,
                display_name,
                source_table AS table_name,
                description
            FROM datasets
            ORDER BY display_name
            """
        )
    else:
        sql = text(
            """
            SELECT id, display_name, table_name, description
            FROM datasets
            ORDER BY display_name
            """
        )
    with engine.connect() as conn:
        rows = conn.execute(sql).mappings().all()
    return [dict(r) for r in rows]


def dataset_display_name_exists(display_name: str, exclude_dataset_id: str | None = None) -> bool:
    if not display_name or not display_name.strip():
        return False
    params: Dict[str, Any] = {"display_name": display_name.strip()}
    if _datasets_uses_legacy_columns():
        sql_text = """
            SELECT 1
            FROM datasets
            WHERE lower(display_name) = lower(:display_name)
        """
        if exclude_dataset_id:
            sql_text += " AND dataset_key <> :exclude_dataset_id"
            params["exclude_dataset_id"] = exclude_dataset_id
    else:
        sql_text = """
            SELECT 1
            FROM datasets
            WHERE lower(display_name) = lower(:display_name)
        """
        if exclude_dataset_id:
            sql_text += " AND id <> :exclude_dataset_id"
            params["exclude_dataset_id"] = exclude_dataset_id
    sql = text(sql_text + " LIMIT 1")
    with engine.connect() as conn:
        row = conn.execute(sql, params).first()
    return row is not None


def fetch_dataset(dataset_id: str) -> Optional[Dict[str, Any]]:
    if _datasets_uses_legacy_columns():
        sql = text(
            """
            SELECT
                dataset_key AS id,
                display_name,
                source_table AS table_name,
                description
            FROM datasets
            WHERE dataset_key = :dataset_id
            """
        )
    else:
        sql = text(
            """
            SELECT id, display_name, table_name, description
            FROM datasets
            WHERE id = :dataset_id
            """
        )
    with engine.connect() as conn:
        row = conn.execute(sql, {"dataset_id": dataset_id}).mappings().first()
    return dict(row) if row else None


def fetch_table_columns(table_name: str, dataset_id: str | None = None) -> List[Dict[str, Any]]:
    sql = text(
        """
        SELECT column_name, data_type
        FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = :table_name
        ORDER BY ordinal_position
        """
    )
    with engine.connect() as conn:
        rows = conn.execute(sql, {"table_name": table_name}).mappings().all()
    metadata_lookup = {
        item.get("column_name"): item for item in _fetch_dataset_metadata_items(dataset_id)
    } if dataset_id else {}
    merged: List[Dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        meta = metadata_lookup.get(item["column_name"], {})
        item["description"] = (
            str(meta.get("description") or "").strip()
            or _generate_column_description(item["column_name"], item["data_type"])
        )
        item["example_value"] = str(meta.get("example_value") or "")
        merged.append(item)
    return merged


def fetch_sample_rows(table_name: str, limit: int = 5) -> List[Dict[str, Any]]:
    safe_sql = text(f'SELECT * FROM "{table_name}" LIMIT :limit')
    with engine.connect() as conn:
        rows = conn.execute(safe_sql, {"limit": limit}).mappings().all()
    return [dict(r) for r in rows]


def execute_sql(sql_query: str) -> List[Dict[str, Any]]:
    sql = text(sql_query)
    with engine.connect() as conn:
        with conn.begin():
            # Force all LLM-generated SQL execution into read-only mode.
            conn.exec_driver_sql("SET TRANSACTION READ ONLY")

            # Optional defense-in-depth: run query as a restricted DB role.
            if settings.restricted_query_role:
                role_name = settings.restricted_query_role.strip()
                if not ROLE_NAME_RE.fullmatch(role_name):
                    raise ValueError("Invalid restricted_query_role: must be a simple SQL identifier")
                conn.exec_driver_sql(f'SET LOCAL ROLE "{role_name}"')

            rows = conn.execute(sql).mappings().all()
    return [dict(r) for r in rows]


def insert_interaction_log(payload: Dict[str, Any]) -> str:
    sql = text(
        """
        INSERT INTO interaction_logs (
            dataset_id,
            requester_ip,
            user_question,
            groq_sql,
            enforced_sql,
            result_row_count,
            result_col_count,
            result_preview,
            chart_specs,
            final_answer_text,
            models_used,
            latency_ms_total,
            latency_ms_sql,
            latency_ms_llm,
            error_type,
            error_message
        )
        VALUES (
            :dataset_id,
            :requester_ip,
            :user_question,
            :groq_sql,
            :enforced_sql,
            :result_row_count,
            :result_col_count,
            CAST(:result_preview AS jsonb),
            CAST(:chart_specs AS jsonb),
            :final_answer_text,
            CAST(:models_used AS jsonb),
            :latency_ms_total,
            :latency_ms_sql,
            :latency_ms_llm,
            :error_type,
            :error_message
        )
        RETURNING id
        """
    )
    with engine.begin() as conn:
        row = conn.execute(sql, payload).first()
    return str(row[0])


def update_feedback(interaction_id: str, rating: str, reason: Optional[str]) -> bool:
    sql = text(
        """
        UPDATE interaction_logs
        SET feedback_rating = :rating,
            feedback_reason = :reason
        WHERE id = :interaction_id
        """
    )
    with engine.begin() as conn:
        result = conn.execute(sql, {"interaction_id": interaction_id, "rating": rating, "reason": reason})
    return result.rowcount > 0


def fetch_history(dataset_id: str, limit: int = 10) -> List[Dict[str, Any]]:
    sql = text(
        """
        WITH ranked AS (
            SELECT
                id::text AS id,
                created_at,
                dataset_id,
                user_question,
                final_answer_text,
                result_row_count,
                result_col_count,
                feedback_rating,
                feedback_reason,
                ROW_NUMBER() OVER (
                    PARTITION BY dataset_id, lower(trim(user_question))
                    ORDER BY created_at DESC, id DESC
                ) AS rn
            FROM interaction_logs
            WHERE dataset_id = :dataset_id
        )
        SELECT
            id,
            created_at,
            dataset_id,
            user_question,
            final_answer_text,
            result_row_count,
            result_col_count,
            feedback_rating,
            feedback_reason
        FROM ranked
        WHERE rn = 1
        ORDER BY created_at DESC
        LIMIT :limit
        """
    )
    with engine.connect() as conn:
        rows = conn.execute(sql, {"dataset_id": dataset_id, "limit": limit}).mappings().all()
    return [dict(r) for r in rows]


def fetch_interaction_detail(interaction_id: str) -> Optional[Dict[str, Any]]:
    sql = text(
        """
        SELECT
            id::text AS interaction_id,
            created_at,
            dataset_id,
            user_question,
            enforced_sql,
            final_answer_text,
            result_row_count,
            result_col_count,
            result_preview,
            chart_specs,
            feedback_rating,
            feedback_reason
        FROM interaction_logs
        WHERE id = :interaction_id
        """
    )
    with engine.connect() as conn:
        row = conn.execute(sql, {"interaction_id": interaction_id}).mappings().first()
    if not row:
        return None
    result_rows = _normalize_json_list(row.get("result_preview"))
    chart_specs = _normalize_json_list(row.get("chart_specs"))
    result_columns = list(result_rows[0].keys()) if result_rows else []
    return {
        "interaction_id": row["interaction_id"],
        "dataset_id": row["dataset_id"],
        "created_at": str(row["created_at"]),
        "user_question": row["user_question"],
        "answer_text": row.get("final_answer_text") or "",
        "result_columns": result_columns,
        "result_rows": result_rows,
        "result_row_count": int(row.get("result_row_count") or 0),
        "result_col_count": int(row.get("result_col_count") or len(result_columns)),
        "chart_specs": chart_specs,
        "trust": {"enforced_sql": row.get("enforced_sql") or ""},
        "verification": {},
        "feedback_rating": row.get("feedback_rating"),
        "feedback_reason": row.get("feedback_reason"),
    }


def save_column_descriptions(dataset_id: str, columns: List[Dict[str, Any]]) -> None:
    ds = fetch_dataset(dataset_id)
    if not ds:
        raise ValueError("Dataset not found")
    raw_columns = fetch_table_columns(ds["table_name"])
    requested = {
        str(item.get("column_name")): str(item.get("description") or "").strip()
        for item in columns
        if item.get("column_name")
    }
    existing_lookup = {item.get("column_name"): item for item in _fetch_dataset_metadata_items(dataset_id)}
    merged: List[Dict[str, Any]] = []
    for col in raw_columns:
        current = existing_lookup.get(col["column_name"], {})
        merged.append(
            {
                "column_name": col["column_name"],
                "original_column_name": current.get("original_column_name") or col["column_name"],
                "data_type": col["data_type"],
                "description": requested.get(col["column_name"])
                or str(current.get("description") or "").strip()
                or _generate_column_description(col["column_name"], col["data_type"]),
                "example_value": current.get("example_value"),
            }
        )
    _upsert_dataset_metadata(dataset_id, merged)


def delete_uploaded_dataset(dataset_id: str) -> Dict[str, Any]:
    ds = fetch_dataset(dataset_id)
    if not ds:
        raise ValueError("Dataset not found")

    table_name = str(ds["table_name"])
    if not dataset_id.startswith("upload_") or not table_name.startswith("uploaded_"):
        raise ValueError("Only uploaded datasets can be deleted.")
    if not SAFE_IDENTIFIER_RE.fullmatch(table_name):
        raise ValueError("Unsafe table name for deletion.")

    dataset_delete_sql = (
        text("DELETE FROM public.datasets WHERE dataset_key = :dataset_id")
        if _datasets_uses_legacy_columns()
        else text("DELETE FROM public.datasets WHERE id = :dataset_id")
    )
    metadata_key = _dataset_metadata_key_column()
    metadata_delete_sql = text(f"DELETE FROM public.dataset_metadata WHERE {metadata_key} = :dataset_id")
    drop_sql = text(f'DROP TABLE IF EXISTS "{table_name}"')

    with engine.begin() as conn:
        conn.execute(text("DELETE FROM public.interaction_logs WHERE dataset_id = :dataset_id"), {"dataset_id": dataset_id})
        conn.execute(metadata_delete_sql, {"dataset_id": dataset_id})
        conn.execute(dataset_delete_sql, {"dataset_id": dataset_id})
        conn.execute(drop_sql)

    return {
        "dataset_id": dataset_id,
        "display_name": ds["display_name"],
        "table_name": table_name,
    }


def fetch_kpi(dataset_id: Optional[str] = None) -> Dict[str, Any]:
    where_clause = "WHERE dataset_id = :dataset_id" if dataset_id else ""
    params: Dict[str, Any] = {"dataset_id": dataset_id} if dataset_id else {}
    sql = text(
        f"""
        WITH base AS (
            SELECT *
            FROM interaction_logs
            {where_clause}
        ),
        scored AS (
            SELECT
                COUNT(*)::int AS total_interactions,
                COUNT(*) FILTER (WHERE error_type IS NOT NULL)::int AS total_errors,
                COUNT(*) FILTER (WHERE feedback_rating = 'up')::int AS thumbs_up,
                COUNT(*) FILTER (WHERE feedback_rating = 'down')::int AS thumbs_down,
                COUNT(*) FILTER (
                    WHERE result_row_count IS NOT NULL
                      AND result_row_count > 0
                      AND error_type IS NULL
                )::int AS successful_responses,
                COALESCE(ROUND(AVG(latency_ms_total)::numeric, 2), 0) AS avg_latency_ms
            FROM base
        ),
        pct AS (
            SELECT
                COALESCE(
                    percentile_cont(0.50) WITHIN GROUP (ORDER BY latency_ms_total)
                        FILTER (WHERE latency_ms_total IS NOT NULL),
                    0
                ) AS p50_latency_ms,
                COALESCE(
                    percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms_total)
                        FILTER (WHERE latency_ms_total IS NOT NULL),
                    0
                ) AS p95_latency_ms
            FROM base
        )
        SELECT
            s.total_interactions,
            s.total_errors,
            s.thumbs_up,
            s.thumbs_down,
            s.successful_responses,
            CASE
                WHEN (s.thumbs_up + s.thumbs_down) = 0 THEN 0
                ELSE ROUND((s.thumbs_up::numeric / (s.thumbs_up + s.thumbs_down)) * 100, 2)
            END AS thumbs_up_rate_pct,
            CASE
                WHEN s.total_interactions = 0 THEN 0
                ELSE ROUND((s.successful_responses::numeric / s.total_interactions) * 100, 2)
            END AS success_rate_pct,
            s.avg_latency_ms,
            ROUND(p.p50_latency_ms::numeric, 2) AS p50_latency_ms,
            ROUND(p.p95_latency_ms::numeric, 2) AS p95_latency_ms
        FROM scored s
        CROSS JOIN pct p
        """
    )
    with engine.connect() as conn:
        row = conn.execute(sql, params).mappings().first()
    return dict(row) if row else {}


def ensure_interaction_logs_columns() -> None:
    sql = text(
        """
        ALTER TABLE public.interaction_logs
        ADD COLUMN IF NOT EXISTS requester_ip text
        """
    )
    with engine.begin() as conn:
        conn.execute(sql)


def count_recent_requests_by_ip(requester_ip: str, window_hours: int = 10) -> int:
    sql = text(
        """
        SELECT COUNT(*)::int AS c
        FROM public.interaction_logs
        WHERE requester_ip = :requester_ip
          AND created_at >= now() - make_interval(hours => :window_hours)
        """
    )
    with engine.connect() as conn:
        row = conn.execute(sql, {"requester_ip": requester_ip, "window_hours": window_hours}).mappings().first()
    return int(row["c"]) if row else 0


def fetch_table_rows(table_name: str) -> List[Dict[str, Any]]:
    safe_sql = text(f'SELECT * FROM "{table_name}"')
    with engine.connect() as conn:
        rows = conn.execute(safe_sql).mappings().all()
    return [dict(r) for r in rows]


def _sanitize_identifier(name: str, fallback: str) -> str:
    cleaned = IDENTIFIER_RE.sub("_", (name or "").strip()).strip("_").lower()
    if not cleaned:
        cleaned = fallback
    if cleaned[0].isdigit():
        cleaned = f"c_{cleaned}"
    return cleaned[:63]


def _infer_and_convert_series(series: pd.Series, convert_date_like_text: bool = True) -> tuple[str, pd.Series, bool]:
    s = series.copy()
    non_null = s.dropna()
    if non_null.empty:
        return "text", s.astype(object), False

    numeric = pd.to_numeric(non_null, errors="coerce")
    if numeric.notna().all():
        if (numeric % 1 == 0).all():
            converted = pd.to_numeric(s, errors="coerce").astype("Int64")
            return "bigint", converted, False
        converted = pd.to_numeric(s, errors="coerce")
        return "double precision", converted, False

    lower_vals = non_null.astype(str).str.strip().str.lower()
    bool_map = {
        "true": True,
        "false": False,
        "1": True,
        "0": False,
        "yes": True,
        "no": False,
        "y": True,
        "n": False,
    }
    if lower_vals.isin(bool_map.keys()).all():
        converted = s.astype(str).str.strip().str.lower().map(bool_map)
        converted = converted.where(series.notna(), None)
        return "boolean", converted, False

    dt = pd.to_datetime(non_null, errors="coerce", utc=True)
    success_rate = float(dt.notna().mean())
    if success_rate >= 0.95:
        if convert_date_like_text:
            converted = pd.to_datetime(s, errors="coerce", utc=True)
            return "timestamptz", converted, True
        return "text", s.astype(str).where(series.notna(), None), True

    return "text", s.astype(str).where(series.notna(), None), False


def create_uploaded_dataset(
    display_name: str,
    description: str | None,
    df: pd.DataFrame,
    convert_date_like_text: bool = True,
) -> Dict[str, Any]:
    df = pd.DataFrame(df).copy()
    display_name = display_name.strip()
    if dataset_display_name_exists(display_name):
        raise ValueError("A dataset with this name already exists. Use a different dataset name.")
    if df.empty:
        raise ValueError("Uploaded file contains no data rows.")
    if len(df.columns) == 0:
        raise ValueError("Uploaded file contains no columns.")
    if len(df.columns) > 120:
        raise ValueError("Too many columns (max 120).")
    if len(df) > 200000:
        raise ValueError("Too many rows (max 200,000 in phase 1).")

    sanitized_cols: List[str] = []
    used: set[str] = set()
    original_cols = list(df.columns)
    for idx, col in enumerate(original_cols, start=1):
        base = _sanitize_identifier(str(col), fallback=f"column_{idx}")
        name = base
        suffix = 1
        while name in used:
            suffix += 1
            trimmed = base[: max(1, 63 - len(str(suffix)) - 1)]
            name = f"{trimmed}_{suffix}"
        used.add(name)
        sanitized_cols.append(name)

    norm_df = df.copy()
    norm_df.columns = sanitized_cols

    col_types: Dict[str, str] = {}
    kept_as_text_date_columns: List[str] = []
    for col in sanitized_cols:
        inferred_type, converted, is_date_like_text = _infer_and_convert_series(
            norm_df[col],
            convert_date_like_text=convert_date_like_text,
        )
        col_types[col] = inferred_type
        norm_df[col] = converted
        if is_date_like_text and inferred_type == "text":
            kept_as_text_date_columns.append(col)

    dataset_id = f"upload_{uuid4().hex[:10]}"
    table_name = f"uploaded_{uuid4().hex[:16]}"

    col_defs = ", ".join([f'"{c}" {col_types[c]}' for c in sanitized_cols])
    create_sql = text(f'CREATE TABLE "{table_name}" ({col_defs})')

    insert_cols = ", ".join([f'"{c}"' for c in sanitized_cols])
    value_cols = ", ".join([f":{c}" for c in sanitized_cols])
    insert_sql = text(f'INSERT INTO "{table_name}" ({insert_cols}) VALUES ({value_cols})')

    records = _dataframe_to_records(norm_df)
    column_metadata: List[Dict[str, Any]] = []
    for orig, clean in zip(original_cols, sanitized_cols):
        sample_value = None
        for v in norm_df[clean].tolist():
            if _is_missing_like(v):
                continue
            sample_value = _stringify_example_value(v)
            break
        column_metadata.append(
            {
                "column_name": clean,
                "original_column_name": str(orig),
                "data_type": col_types[clean],
                "description": _generate_column_description(clean, col_types[clean]),
                "example_value": sample_value,
            }
        )

    with engine.begin() as conn:
        conn.execute(create_sql)
        batch_size = 2000
        for i in range(0, len(records), batch_size):
            conn.execute(insert_sql, records[i : i + batch_size])
        if _datasets_uses_legacy_columns():
            conn.execute(
                text(
                    """
                    INSERT INTO public.datasets (dataset_key, display_name, source_table, description)
                    VALUES (:id, :display_name, :table_name, :description)
                    """
                ),
                {
                    "id": dataset_id,
                    "display_name": display_name,
                    "table_name": table_name,
                    "description": (description or "").strip() or None,
                },
            )
        else:
            conn.execute(
                text(
                    """
                    INSERT INTO public.datasets (id, display_name, table_name, description)
                    VALUES (:id, :display_name, :table_name, :description)
                    """
                ),
                {
                    "id": dataset_id,
                    "display_name": display_name,
                    "table_name": table_name,
                    "description": (description or "").strip() or None,
                },
            )
    upload_warnings: List[str] = []
    if kept_as_text_date_columns:
        upload_warnings.append(
            "Detected date-like text columns kept as text: " + ", ".join(kept_as_text_date_columns)
        )
    try:
        _upsert_dataset_metadata(dataset_id, column_metadata)
    except Exception as exc:
        logger.exception("Dataset upload metadata sync failed dataset_id=%s table_name=%s", dataset_id, table_name)
        upload_warnings.append(
            "Dataset uploaded, but metadata sync failed. You can still use the dataset and edit column descriptions later."
        )

    sample_rows = _dataframe_to_records(norm_df, limit=8)
    return {
        "dataset_id": dataset_id,
        "display_name": display_name,
        "table_name": table_name,
        "row_count": int(len(norm_df)),
        "column_count": int(len(norm_df.columns)),
        "columns": column_metadata,
        "sample_rows": sample_rows,
        "warnings": upload_warnings,
    }
