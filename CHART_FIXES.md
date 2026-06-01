# Chart Pipeline — Bug Fixes for Developer

This document lists confirmed bugs in the chart generation and rendering pipeline,
with exact file locations, root cause, and safe fix instructions.

All fixes are scoped to chart logic only. No architectural changes required.

---

## Fix 1: Enforce required `x`/`y` per chart type in `ChartSpec`

**File:** `shared/contracts.py` lines 16-20
**Bug:** `x` and `y` are `Optional[str] = None` for all chart types. Line, bar, and pie
charts require both, but the model allows `None` — specs pass Pydantic validation yet
fail silently at render time.

**Fix:**
Add a `@model_validator(mode="after")` to `ChartSpec`:

```python
from pydantic import model_validator

class ChartSpec(BaseModel):
    chart_type: ChartType
    title: str = Field(min_length=1, max_length=120)
    x: Optional[str] = None
    y: Optional[str] = None

    @model_validator(mode="after")
    def _require_xy_for_visual_charts(self) -> "ChartSpec":
        if self.chart_type in (ChartType.line, ChartType.bar, ChartType.pie):
            if not self.x or not self.y:
                raise ValueError(
                    f"chart_type '{self.chart_type.value}' requires both x and y columns"
                )
        return self
```

**Why safe:** Only adds stricter validation. Existing valid specs are unaffected.
Invalid specs that would have failed at render time now fail earlier with a clear message,
triggering the existing repair flow in `main.py:465-483`.

---

## Fix 2: Fix `_pick_xy_for_chart()` numeric detection

**File:** `backend/app/main.py` lines 138-159
**Bug:** The function marks a column as numeric after the **first** successful
`float()` conversion and immediately `break`s. It does not check remaining rows.
A column like `["100", "200", "N/A"]` is classified as numeric based on row 1 alone.

Current code (lines 143-154):
```python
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
            break                        # <-- exits after first success
```

**Fix — check a sample of rows (up to 20):**

```python
def _pick_xy_for_chart(
    result_rows: List[Dict[str, Any]], result_columns: List[str]
) -> tuple[str | None, str | None]:
    if not result_rows or not result_columns:
        return None, None

    sample = result_rows[:20]
    numeric_cols: List[str] = []
    for col in result_columns:
        non_null = [row[col] for row in sample if row.get(col) is not None]
        if not non_null:
            continue
        try:
            for v in non_null:
                float(v)
        except (TypeError, ValueError):
            pass  # not numeric
        else:
            numeric_cols.append(col)

    dim_cols = [c for c in result_columns if c not in numeric_cols]
    x_col = dim_cols[0] if dim_cols else result_columns[0]
    y_col = (
        numeric_cols[0]
        if numeric_cols
        else (result_columns[1] if len(result_columns) > 1 else None)
    )
    return x_col, y_col
```

**Why safe:** Only changes the internal helper used when auto-adding user-requested
chart types. Existing Groq-generated specs are unaffected.

---

## Fix 3: Guard division by zero in bar chart label validation

**File:** `frontend/app.py` lines 413-416 (grouped-region path) and lines 450-453
(non-grouped path)
**Bug:** `label_values.abs() / y_values.abs()` divides without checking for zeros.
Pandas produces `inf` for zero denominators, which can cause unexpected behavior.

**Fix — add zero guard to both occurrences:**

Replace (lines 413-416, first occurrence):
```python
nonzero_mask = y_values.abs() > 0
ratio_issue = bool(
    (nonzero_mask & ((label_values.abs() / y_values.abs()) > 10)).any()
)
```

With:
```python
nonzero_mask = y_values.abs() > 0
safe_ratio = label_values.abs() / y_values.abs().replace(0, float("nan"))
ratio_issue = bool((nonzero_mask & (safe_ratio > 10)).any())
```

Apply the same change to the second occurrence at lines 450-453.

**Why safe:** Only affects the label-display toggle decision. Chart data itself is unchanged.

---

## Fix 4: Validate `chart_type` against enum in frontend

**File:** `frontend/app.py` line 351
**Bug:** `ctype = spec.get("chart_type")` is used as a raw string. If a value outside
`{"line", "bar", "pie", "table"}` arrives (e.g. from a malformed API response),
the entire `if/elif` chain falls through to `st.caption("Skipped invalid chart spec")`.

**Fix — add validation and a clear log at the top of `render_chart()`:**

```python
def render_chart(df: pd.DataFrame, spec: Dict[str, Any], idx: int) -> None:
    VALID_TYPES = {"line", "bar", "pie", "table"}
    ctype = spec.get("chart_type")
    if ctype not in VALID_TYPES:
        st.caption(f"Unsupported chart type '{ctype}' — skipping chart {idx}.")
        logger.warning("Skipped chart %d: unsupported chart_type '%s'", idx, ctype)
        return

    title = spec.get("title") or f"Chart {idx}"
    x = spec.get("x")
    y = spec.get("y")
    # ... rest unchanged
```

**Why safe:** Only adds an early-return guard. All currently valid types pass through unchanged.

---

## Fix 5: Validate Groq chart specs before appending user-requested types

**File:** `backend/app/main.py` lines 420-486
**Bug:** User-requested chart types are appended (lines 431-457), and **then**
`validate_or_repair_chart_specs()` is called (line 459). If the appended specs
cause validation failure, the repair function may discard both Groq-generated
and user-requested specs, since it lacks the original question context.

**Fix — validate Groq specs first, then append requested types, then re-validate:**

```python
# --- Step 1: validate Groq-generated specs against result columns ---
chart_specs = stage_a.chart_specs

if result_rows:
    result_columns = list(result_rows[0].keys())[: settings.max_cols]
    # ... existing column trimming logic ...
    result_rows = [{k: row.get(k) for k in result_columns} for row in result_rows[: settings.max_rows]]
else:
    result_columns = []
    chart_specs = [ChartSpec(chart_type="table", title="No data to chart")]

# Validate Groq specs first (before adding requested types)
charts_ok, chart_errors = validate_or_repair_chart_specs(
    chart_specs,
    result_columns=result_columns,
    min_charts=0,            # allow under-count here; we may add more below
    max_charts=settings.max_charts,
)
if not charts_ok:
    try:
        repaired = await regenerate_chart_specs(
            result_columns=result_columns,
            existing_specs=chart_specs,
            min_charts=settings.min_charts,
            max_charts=settings.max_charts,
        )
        ok2, _ = validate_or_repair_chart_specs(
            repaired,
            result_columns=result_columns,
            min_charts=0,
            max_charts=settings.max_charts,
        )
        if ok2:
            chart_specs = repaired
            enforcement_notes.append("Regenerated chart specs to match enforced result columns.")
        else:
            # keep only specs whose x/y exist in result_columns
            col_set = set(result_columns)
            chart_specs = [
                s for s in chart_specs
                if (not s.x or s.x in col_set) and (not s.y or s.y in col_set)
            ]
            enforcement_notes.append("Some chart specs were invalid and could not be fully repaired.")
    except Exception:
        col_set = set(result_columns)
        chart_specs = [
            s for s in chart_specs
            if (not s.x or s.x in col_set) and (not s.y or s.y in col_set)
        ]

# --- Step 2: add user-requested chart types (existing logic, unchanged) ---
requested_types = _requested_chart_types(payload.question)
if requested_types and result_rows and result_columns:
    existing_types = {c.chart_type.value for c in chart_specs}
    x_col, y_col = _pick_xy_for_chart(result_rows, result_columns)
    for req_type in requested_types:
        if req_type in existing_types:
            continue
        if req_type in {"bar", "pie", "line"} and x_col and y_col:
            chart_specs.append(
                ChartSpec(chart_type=req_type, title=f"{req_type.title()} chart", x=x_col, y=y_col)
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

# --- Step 3: final count check ---
if len(chart_specs) < settings.min_charts:
    enforcement_notes.append(f"Chart count ({len(chart_specs)}) below minimum ({settings.min_charts}).")
```

**Why safe:** Same validation and repair functions are used. The only change is order
of operations — validate first, append second. No new external calls introduced.

---

## Fix 6: Add `x`/`y` requirement check in `validate_or_repair_chart_specs()`

**File:** `backend/app/llm.py` lines 177-194
**Bug:** Validation only checks if `x`/`y` columns exist in `result_columns`. It does
not check whether visual chart types (line/bar/pie) actually have `x` and `y` set.

**Fix — add type-specific requirement check after line 192:**

```python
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
```

**Why safe:** Only adds stricter checks. Valid specs still pass. Invalid specs that
would have failed at render time now trigger repair earlier.

---

## Fix 7: Improve Groq prompt with chart-type guidance

**File:** `shared/prompts.py` lines 25-26
**Bug:** The Stage A prompt tells Groq `"chart_type": "line|bar|pie|table"` with no
guidance on when each type is appropriate, or that line/bar/pie require both `x` and `y`.

**Fix — replace lines 25-26 with:**

```
- Charts must reference only result columns from your SQL SELECT.
- Return between {min_charts} and {max_charts} charts.
- Chart type rules:
  - "line": use for trends over a sequential dimension (e.g., date, month). Requires x and y.
  - "bar": use for comparing categories or ranked values. Requires x and y.
  - "pie": use for showing proportions of a whole when the dimension has <= 8 distinct values. Requires x (category) and y (numeric value).
  - "table": use to show raw or detailed results. x and y are optional.
- x must be a dimension/category column; y must be a numeric/measure column.
- Always set x and y for line, bar, and pie charts.
```

**Why safe:** Prompt-only change. No code behavior changes. Improves Groq output quality
so fewer specs need repair.

---

## Fix 8: Improve chart repair prompt with question context

**File:** `backend/app/llm.py` lines 88-131 and `shared/prompts.py` lines 31-44
**Bug:** `regenerate_chart_specs()` does not receive the original user question.
The repair prompt has no context about user intent, so it may produce generic charts.

**Fix:**

1. Update `STAGE_A_REPAIR_CHARTS_PROMPT` in `shared/prompts.py`:

```python
STAGE_A_REPAIR_CHARTS_PROMPT = """
Fix chart specs only. Do not provide SQL.
Return JSON with exactly:
{{
  "chart_specs": [
    {{"chart_type": "line|bar|pie|table", "title": "...", "x": "...", "y": "..."}}
  ]
}}

Constraints:
- Use ONLY these result columns: {result_columns}
- Use between {min_charts} and {max_charts} charts.
- Original user question for context: {question}
- line/bar/pie charts require both x and y. table charts do not.
- No markdown. JSON only.
""".strip()
```

2. Update `regenerate_chart_specs()` in `backend/app/llm.py` to accept and pass `question`:

```python
async def regenerate_chart_specs(
    result_columns: List[str],
    existing_specs: List[ChartSpec],
    min_charts: int,
    max_charts: int,
    question: str = "",          # <-- add parameter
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
                    question=question,            # <-- pass it
                ),
            },
            # ... user message unchanged
        ],
    }
    # ... rest unchanged
```

3. Update the call site in `backend/app/main.py` to pass `question=payload.question`.

**Why safe:** Adds an optional parameter with a default. Existing callers work unchanged.
Repair prompt gets more context, producing better-fit charts.

---

## Fix 9: Remove hardcoded region auto-grouping in bar charts

**File:** `frontend/app.py` lines 376-391
**Bug:** Bar chart rendering auto-detects a "region" column by scanning for hardcoded
names (`region`, `area`, `zone`, `country`, etc.) and groups the data by it — even if
the chart spec did not request grouping. This silently transforms the data.

**Fix — remove the auto-detection and only use the chart spec's `x` and `y`:**

Replace lines 375-468 (the entire `elif ctype == "bar"` block) with a simplified version
that does NOT scan for region columns:

```python
    elif ctype == "bar" and x and y and x in df.columns and y in df.columns:
        bar_df = df[[x, y]].copy()
        numeric_y = pd.to_numeric(bar_df[y], errors="coerce")
        if numeric_y.isna().any():
            labels_enabled = False
        bar_df = bar_df.loc[numeric_y.notna()].copy()
        bar_df[y] = numeric_y.loc[numeric_y.notna()]
        if bar_df[x].duplicated().any():
            bar_df = bar_df.groupby(x, as_index=False)[y].sum()
        if bar_df.empty:
            st.caption(f"Skipped invalid bar chart spec: y='{y}' is not numeric")
            logger.warning("Skipped bar chart '%s': y column '%s' has no numeric values.", title, y)
            return

        if labels_enabled:
            label_values = bar_df[y].astype(float)
            y_values = bar_df[y].astype(float)
            nonzero_mask = y_values.abs() > 0
            safe_ratio = label_values.abs() / y_values.abs().replace(0, float("nan"))
            ratio_issue = bool((nonzero_mask & (safe_ratio > 10)).any())
            mismatch_issue = bool((label_values != y_values).any())
            if mismatch_issue or ratio_issue:
                labels_enabled = False

        fig = px.bar(
            _to_plotly_df(bar_df),
            x=x,
            y=y,
            color=x,
            title=title,
            color_discrete_sequence=px.colors.qualitative.T10,
        )
        fig.update_layout(showlegend=False)
        fig.update_traces(hovertemplate=f"{x}: %{{x}}<br>{y}: %{{y}}<extra></extra>")

        if labels_enabled:
            fig.update_traces(texttemplate="%{y}", textposition="outside", cliponaxis=False)
        else:
            fig.update_traces(textposition="none")

        fig.update_layout(
            margin=dict(l=12, r=12, t=56, b=12),
            title=dict(font=dict(size=16)),
            xaxis=dict(title=None, tickangle=-20, automargin=True),
            yaxis=dict(title=None, automargin=True),
            bargap=0.25,
        )
        st.plotly_chart(fig, use_container_width=True)
```

**Why safe:** If users want grouped bar charts, the Groq-generated SQL should produce
the grouped result. The frontend should render exactly what the spec says, not
re-interpret the data.

**Alternative (if region grouping is a desired feature):** Instead of removing it,
make it opt-in by adding a `color` field to `ChartSpec` and only group when it is
explicitly set by Groq.

---

## Fix 10: Log reason when chart spec is skipped

**File:** `frontend/app.py` line 509
**Bug:** When a chart spec doesn't match any known type or is missing required columns,
the user sees `"Skipped invalid chart spec: {spec}"` with no useful detail.

**Fix — add specific skip reasons before the final fallback:**

```python
    elif ctype in ("line", "bar", "pie"):
        missing = []
        if not x:
            missing.append("x")
        elif x not in df.columns:
            missing.append(f"x='{x}' (not in result)")
        if not y:
            missing.append("y")
        elif y not in df.columns:
            missing.append(f"y='{y}' (not in result)")
        st.caption(f"Skipped {ctype} chart '{title}': missing {', '.join(missing)}")
        logger.warning("Skipped %s chart '%s': missing columns %s", ctype, title, missing)
    else:
        st.caption(f"Skipped chart spec with unsupported type: {spec}")
        logger.warning("Skipped chart %d: unrecognized spec %s", idx, spec)
```

Place this block between the `elif ctype == "table"` block and the final `else`.

**Why safe:** Only affects error/skip display. No chart data or rendering logic changes.

---

## Summary Table

| Fix | File(s) | Severity | Risk |
|-----|---------|----------|------|
| 1. Enforce x/y per chart type | `shared/contracts.py` | Critical | Low — stricter validation only |
| 2. Fix numeric detection | `backend/app/main.py` | Critical | Low — internal helper only |
| 3. Guard division by zero | `frontend/app.py` | High | Minimal — label toggle logic |
| 4. Validate chart_type in frontend | `frontend/app.py` | High | Minimal — early-return guard |
| 5. Validate before appending | `backend/app/main.py` | High | Low — same functions, reordered |
| 6. Add x/y check in validation | `backend/app/llm.py` | High | Low — additive check |
| 7. Improve Groq prompt | `shared/prompts.py` | Medium | None — prompt text only |
| 8. Add question to repair prompt | `shared/prompts.py`, `backend/app/llm.py` | Medium | Low — optional param |
| 9. Remove region auto-grouping | `frontend/app.py` | High | Medium — behavior change |
| 10. Log skip reasons | `frontend/app.py` | Low | None — display only |

**Recommended order:** Fix 1 and 6 together (validation), then 2 (detection), then 3 and 4
(frontend guards), then 5 (reorder), then 7 and 8 (prompts), then 9 (region), then 10 (logging).
