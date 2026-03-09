from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Tuple

import httpx
from pydantic import BaseModel, ValidationError

from shared.contracts import ChartSpec, GroqStageAOutput
from shared.prompts import STAGE_A_REPAIR_CHARTS_PROMPT, STAGE_A_SYSTEM_PROMPT, STAGE_B_SYSTEM_PROMPT

from .config import settings


class LLMError(RuntimeError):
    pass


def _extract_json(content: str) -> Dict[str, Any]:
    match = re.search(r"\{[\s\S]*\}", content)
    if not match:
        raise LLMError("Model did not return JSON")
    try:
        return json.loads(match.group(0))
    except json.JSONDecodeError as exc:
        raise LLMError(f"Invalid JSON from model: {exc}") from exc


async def call_groq_stage_a(
    question: str,
    question_language: str,
    table_name: str,
    columns: List[Dict[str, str]],
    sample_rows: List[Dict[str, Any]],
    max_rows: int,
    max_cols: int,
    min_charts: int,
    max_charts: int,
    strict_retry: bool = False,
) -> GroqStageAOutput:
    col_names = [c["column_name"] for c in columns]
    sys_prompt = STAGE_A_SYSTEM_PROMPT.format(
        table_name=table_name,
        allowed_columns=", ".join(col_names),
        max_rows=max_rows,
        max_cols=max_cols,
        min_charts=min_charts,
        max_charts=max_charts,
        question_language=question_language,
    )
    if strict_retry:
        sys_prompt += "\nExtra strict mode: avoid complex SQL; prefer simple aggregates with explicit aliases."

    user_prompt = {
        "question": question,
        "question_language": question_language,
        "schema": columns,
        "sample_rows": sample_rows,
    }

    payload = {
        "model": settings.groq_model,
        "temperature": 0.1,
        "messages": [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": json.dumps(user_prompt, default=str)},
        ],
    }

    async with httpx.AsyncClient(timeout=settings.request_timeout_seconds) as client:
        response = await client.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {settings.groq_api_key}"},
            json=payload,
        )
    if response.status_code >= 400:
        raise LLMError(f"Groq call failed: {response.text}")

    content = response.json()["choices"][0]["message"]["content"]
    parsed = _extract_json(content)
    try:
        return GroqStageAOutput.model_validate(parsed)
    except ValidationError as exc:
        raise LLMError(f"Groq structured output invalid: {exc}") from exc


async def regenerate_chart_specs(
    result_columns: List[str],
    existing_specs: List[ChartSpec],
    min_charts: int,
    max_charts: int,
) -> List[ChartSpec]:
    payload = {
        "model": settings.groq_model,
        "temperature": 0.1,
        "messages": [
            {
                "role": "system",
                "content": STAGE_A_REPAIR_CHARTS_PROMPT.format(
                    result_columns=", ".join(result_columns),
                    min_charts=min_charts,
                    max_charts=max_charts,
                ),
            },
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "existing_chart_specs": [c.model_dump() for c in existing_specs],
                        "result_columns": result_columns,
                    },
                    default=str,
                ),
            },
        ],
    }

    async with httpx.AsyncClient(timeout=settings.request_timeout_seconds) as client:
        response = await client.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {settings.groq_api_key}"},
            json=payload,
        )
    if response.status_code >= 400:
        raise LLMError(f"Groq chart repair failed: {response.text}")

    content = response.json()["choices"][0]["message"]["content"]
    parsed = _extract_json(content)
    specs_data = parsed.get("chart_specs", [])
    return [ChartSpec.model_validate(item) for item in specs_data]


async def call_openai_summary(
    question: str,
    language: str,
    result_columns: List[str],
    result_rows: List[Dict[str, Any]],
) -> Tuple[str, int]:
    payload = {
        "model": settings.openai_model,
        "temperature": 0.2,
        "messages": [
            {
                "role": "system",
                "content": STAGE_B_SYSTEM_PROMPT.format(language=language),
            },
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "question": question,
                        "result_columns": result_columns,
                        "result_rows": result_rows,
                    },
                    default=str,
                ),
            },
        ],
    }

    async with httpx.AsyncClient(timeout=settings.request_timeout_seconds) as client:
        response = await client.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {settings.openai_api_key}"},
            json=payload,
        )
    if response.status_code >= 400:
        raise LLMError(f"OpenAI call failed: {response.text}")

    body = response.json()
    text = body["choices"][0]["message"]["content"].strip()
    total_tokens = body.get("usage", {}).get("total_tokens", 0)
    return text, total_tokens


def validate_or_repair_chart_specs(
    specs: List[ChartSpec],
    result_columns: List[str],
    min_charts: int,
    max_charts: int,
) -> Tuple[bool, List[str]]:
    errors: List[str] = []
    if len(specs) < min_charts or len(specs) > max_charts:
        errors.append(f"Chart count must be between {min_charts} and {max_charts}.")

    col_set = set(result_columns)
    for i, spec in enumerate(specs, start=1):
        if spec.x and spec.x not in col_set:
            errors.append(f"Chart {i}: x '{spec.x}' not found in result columns")
        if spec.y and spec.y not in col_set:
            errors.append(f"Chart {i}: y '{spec.y}' not found in result columns")

    return len(errors) == 0, errors
