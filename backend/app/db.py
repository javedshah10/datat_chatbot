from __future__ import annotations

from typing import Any, Dict, List, Optional

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from .config import settings


engine: Engine = create_engine(settings.supabase_db_url, pool_pre_ping=True, future=True)


def fetch_datasets() -> List[Dict[str, Any]]:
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
        rows = conn.execute(sql).mappings().all()
    return [dict(r) for r in rows]


def insert_interaction_log(payload: Dict[str, Any]) -> str:
    sql = text(
        """
        INSERT INTO interaction_logs (
            dataset_id,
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
            id,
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
