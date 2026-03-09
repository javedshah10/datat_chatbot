from __future__ import annotations

import re
import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from uuid import uuid4

try:
    import fireducks.pandas as pd
except Exception:  # pragma: no cover
    import pandas as pd
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from .config import settings


engine: Engine = create_engine(settings.supabase_sqlalchemy_url, pool_pre_ping=True, future=True)
ROLE_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
IDENTIFIER_RE = re.compile(r"[^a-zA-Z0-9_]+")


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


def fetch_table_columns(table_name: str) -> List[Dict[str, str]]:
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
    return [dict(r) for r in rows]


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
        SELECT
            id::text AS id,
            created_at,
            dataset_id,
            user_question,
            final_answer_text,
            result_row_count,
            result_col_count,
            feedback_rating,
            feedback_reason
        FROM interaction_logs
        WHERE dataset_id = :dataset_id
        ORDER BY created_at DESC
        LIMIT :limit
        """
    )
    with engine.connect() as conn:
        rows = conn.execute(sql, {"dataset_id": dataset_id, "limit": limit}).mappings().all()
    return [dict(r) for r in rows]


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


def _infer_and_convert_series(series: pd.Series) -> tuple[str, pd.Series]:
    s = series.copy()
    non_null = s.dropna()
    if non_null.empty:
        return "text", s.astype(object)

    numeric = pd.to_numeric(non_null, errors="coerce")
    if numeric.notna().all():
        if (numeric % 1 == 0).all():
            converted = pd.to_numeric(s, errors="coerce").astype("Int64")
            return "bigint", converted
        converted = pd.to_numeric(s, errors="coerce")
        return "double precision", converted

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
        return "boolean", converted

    dt = pd.to_datetime(non_null, errors="coerce", utc=True)
    success_rate = float(dt.notna().mean())
    if success_rate >= 0.95:
        converted = pd.to_datetime(s, errors="coerce", utc=True)
        return "timestamptz", converted

    return "text", s.astype(str).where(series.notna(), None)


def create_uploaded_dataset(
    display_name: str,
    description: str | None,
    df: pd.DataFrame,
) -> Dict[str, Any]:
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
    for col in sanitized_cols:
        inferred_type, converted = _infer_and_convert_series(norm_df[col])
        col_types[col] = inferred_type
        norm_df[col] = converted

    dataset_id = f"upload_{uuid4().hex[:10]}"
    table_name = f"uploaded_{uuid4().hex[:16]}"

    col_defs = ", ".join([f'"{c}" {col_types[c]}' for c in sanitized_cols])
    create_sql = text(f'CREATE TABLE "{table_name}" ({col_defs})')

    insert_cols = ", ".join([f'"{c}"' for c in sanitized_cols])
    value_cols = ", ".join([f":{c}" for c in sanitized_cols])
    insert_sql = text(f'INSERT INTO "{table_name}" ({insert_cols}) VALUES ({value_cols})')

    records = norm_df.where(pd.notna(norm_df), None).to_dict(orient="records")
    column_metadata: List[Dict[str, Any]] = []
    for orig, clean in zip(original_cols, sanitized_cols):
        sample_value = None
        for v in norm_df[clean].tolist():
            if v is not None and str(v).strip() != "":
                if isinstance(v, datetime):
                    sample_value = v.astimezone(timezone.utc).isoformat()
                else:
                    sample_value = str(v)
                break
        column_metadata.append(
            {
                "column_name": clean,
                "original_column_name": str(orig),
                "data_type": col_types[clean],
                "description": "",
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
                    "display_name": display_name.strip(),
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
                    "display_name": display_name.strip(),
                    "table_name": table_name,
                    "description": (description or "").strip() or None,
                },
            )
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
        conn.execute(
            text(
                f"""
                INSERT INTO public.dataset_metadata ({metadata_key}, columns)
                VALUES (:dataset_ref, CAST(:columns AS jsonb))
                ON CONFLICT ({metadata_key}) DO UPDATE
                SET {update_set}
                """
            ),
            {
                "dataset_ref": dataset_id,
                "columns": json.dumps(column_metadata),
            },
        )

    sample_rows = norm_df.head(8).where(pd.notna(norm_df), None).to_dict(orient="records")
    return {
        "dataset_id": dataset_id,
        "display_name": display_name.strip(),
        "table_name": table_name,
        "row_count": int(len(norm_df)),
        "column_count": int(len(norm_df.columns)),
        "columns": column_metadata,
        "sample_rows": sample_rows,
    }
