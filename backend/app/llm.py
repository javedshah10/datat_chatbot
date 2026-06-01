from __future__ import annotations

import json
import re
from typing import Any, AsyncGenerator, Dict, List, Tuple

import httpx
from pydantic import BaseModel, ValidationError

from shared.contracts import ChartSpec, GroqStageAOutput
from shared.prompts import STAGE_A_REPAIR_CHARTS_PROMPT, STAGE_A_SYSTEM_PROMPT, STAGE_B_SYSTEM_PROMPT

from .config import settings


class LLMError(RuntimeError):
    pass


def _provider_config(provider: str, model: str | None = None) -> Dict[str, str]:
    provider_name = (provider or "groq").strip().lower()
    if provider_name == "groq":
        return {
            "provider": "groq",
            "base_url": "https://api.groq.com/openai/v1/chat/completions",
            "api_key": settings.groq_api_key,
            "model": (model or settings.groq_model).strip(),
        }
    if provider_name == "deepseek":
        return {
            "provider": "deepseek",
            "base_url": settings.deepseek_base_url.rstrip("/") + "/chat/completions",
            "api_key": settings.deepseek_api_key,
            "model": (model or settings.deepseek_model).strip(),
        }
    raise LLMError(f"Unsupported provider: {provider}")


async def _chat_completion(
    *,
    provider: str,
    model: str | None,
    messages: List[Dict[str, Any]],
    temperature: float,
    stream: bool = False,
):
    cfg = _provider_config(provider, model)
    if not cfg["api_key"]:
        raise LLMError(f"Missing API key for provider: {cfg['provider']}")
    payload = {
        "model": cfg["model"],
        "temperature": temperature,
        "messages": messages,
    }
    if stream:
        payload["stream"] = True

    client = httpx.AsyncClient(timeout=settings.request_timeout_seconds)
    if stream:
        return cfg, client, payload

    async with client:
        response = await client.post(
            cfg["base_url"],
            headers={"Authorization": f"Bearer {cfg['api_key']}"},
            json=payload,
        )
    if response.status_code >= 400:
        raise LLMError(f"{cfg['provider'].title()} call failed: {response.text}")
    return response


def _extract_json(content: str) -> Dict[str, Any]:
    cleaned = re.sub(r"<think>[\s\S]*?</think>", "", content or "", flags=re.IGNORECASE).strip()
    match = re.search(r"\{[\s\S]*\}", cleaned)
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
    provider: str = "groq",
    model: str | None = None,
    strict_retry: bool = False,
) -> GroqStageAOutput:
    col_names = [c["column_name"] for c in columns]
    column_context = "\n".join(
        "- {name} ({data_type}): {description}{example}".format(
            name=c["column_name"],
            data_type=c["data_type"],
            description=str(c.get("description") or "").strip() or "No description provided",
            example=f" | example: {c.get('example_value')}" if c.get("example_value") not in (None, "") else "",
        )
        for c in columns
    )
    sys_prompt = STAGE_A_SYSTEM_PROMPT.format(
        table_name=table_name,
        allowed_columns=", ".join(col_names),
        column_context=column_context,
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

    response = await _chat_completion(
        provider=provider,
        model=model,
        temperature=0.1,
        messages=[
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": json.dumps(user_prompt, default=str)},
        ],
    )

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
    question: str = "",
    provider: str = "groq",
    model: str | None = None,
) -> List[ChartSpec]:
    response = await _chat_completion(
        provider=provider,
        model=model,
        temperature=0.1,
        messages=[
            {
                "role": "system",
                "content": STAGE_A_REPAIR_CHARTS_PROMPT.format(
                    result_columns=", ".join(result_columns),
                    min_charts=min_charts,
                    max_charts=max_charts,
                    question=question,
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
    )

    content = response.json()["choices"][0]["message"]["content"]
    parsed = _extract_json(content)
    specs_data = parsed.get("chart_specs", [])
    return [ChartSpec.model_validate(item) for item in specs_data]


async def call_openai_summary(
    question: str,
    language: str,
    result_columns: List[str],
    result_rows: List[Dict[str, Any]],
    provider: str = "groq",
    model: str | None = None,
) -> Tuple[str, int]:
    response = await _chat_completion(
        provider=provider,
        model=model,
        temperature=0.2,
        messages=[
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
    )

    body = response.json()
    text = body["choices"][0]["message"]["content"].strip()
    total_tokens = body.get("usage", {}).get("total_tokens", 0)
    return text, total_tokens


async def call_openai_summary_stream(
    question: str,
    language: str,
    result_columns: List[str],
    result_rows: List[Dict[str, Any]],
    provider: str = "groq",
    model: str | None = None,
) -> AsyncGenerator[Tuple[str, str | None], None]:
    cfg, client, payload = await _chat_completion(
        provider=provider,
        model=model,
        temperature=0.2,
        stream=True,
        messages=[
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
    )

    async with client:
        async with client.stream(
            "POST",
            cfg["base_url"],
            headers={"Authorization": f"Bearer {cfg['api_key']}"},
            json=payload,
        ) as response:
            if response.status_code >= 400:
                body = await response.aread()
                yield "", f"{cfg['provider'].title()} stream failed: {body.decode(errors='replace')}"
                return
            async for line in response.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    parsed = json.loads(data)
                except json.JSONDecodeError:
                    continue
                delta = parsed.get("choices", [{}])[0].get("delta", {}).get("content", "")
                if delta:
                    yield delta, None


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
    visual_types = {"line", "bar", "pie"}
    for i, spec in enumerate(specs, start=1):
        if spec.chart_type.value in visual_types:
            if not spec.x:
                errors.append(f"Chart {i}: type '{spec.chart_type.value}' requires x column")
            if not spec.y:
                errors.append(f"Chart {i}: type '{spec.chart_type.value}' requires y column")
        if spec.x and spec.x not in col_set:
            errors.append(f"Chart {i}: x '{spec.x}' not found in result columns")
        if spec.y and spec.y not in col_set:
            errors.append(f"Chart {i}: y '{spec.y}' not found in result columns")

    return len(errors) == 0, errors
