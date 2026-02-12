from __future__ import annotations

from enum import Enum
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, field_validator


class ChartType(str, Enum):
    line = "line"
    bar = "bar"
    pie = "pie"
    table = "table"


class ChartSpec(BaseModel):
    chart_type: ChartType
    title: str = Field(min_length=1, max_length=120)
    x: Optional[str] = None
    y: Optional[str] = None


class GroqStageAOutput(BaseModel):
    sql: str = Field(min_length=1)
    chart_specs: List[ChartSpec]
    assumptions: List[str] = Field(default_factory=list)

    @field_validator("chart_specs")
    @classmethod
    def _chart_bounds(cls, value: List[ChartSpec]) -> List[ChartSpec]:
        if not value:
            raise ValueError("at least one chart is required")
        return value


class AskRequest(BaseModel):
    dataset_id: str
    question: str = Field(min_length=2, max_length=1000)
    language: str = Field(default="English", min_length=2, max_length=64)


class AskResponse(BaseModel):
    interaction_id: str
    dataset_id: str
    answer_text: str
    result_columns: List[str]
    result_rows: List[Dict[str, Any]]
    result_row_count: int
    result_col_count: int
    chart_specs: List[ChartSpec]
    trust: Dict[str, Any]


class FeedbackRequest(BaseModel):
    interaction_id: str
    rating: Literal["up", "down"]
    reason: Optional[str] = Field(default=None, max_length=300)


class DatasetItem(BaseModel):
    id: str
    display_name: str
    table_name: str
    description: Optional[str]


class DatasetSchemaResponse(BaseModel):
    dataset_id: str
    display_name: str
    table_name: str
    columns: List[Dict[str, str]]
    sample_rows: List[Dict[str, Any]]


class HistoryItem(BaseModel):
    id: str
    created_at: str
    dataset_id: str
    user_question: str
    final_answer_text: Optional[str]
    result_row_count: Optional[int]
    result_col_count: Optional[int]
    feedback_rating: Optional[str]
    feedback_reason: Optional[str]


class ErrorType(str, Enum):
    validation = "validation"
    sql = "sql"
    llm = "llm"
    internal = "internal"
