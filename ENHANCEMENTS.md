# UX Enhancements — Data Chatbot MVP

## 1. History Retrieve & Refresh (April 2026)

**Problem:** History panel displayed past interactions as a flat DataFrame table with no way to view results.

**Feature:** Each history entry renders as a compact card showing the question, row count, date, and feedback badge.
Two actions per card:
- **Retrieve** — instantly shows the cached answer, table, charts, and SQL from the original interaction.
- **Refresh** — re-runs the original question via `POST /ask` so results reflect current dataset state.

**Technical:**
| File | Change |
|------|--------|
| `backend/app/db.py` | Added `fetch_interaction_detail()` — loads full `interaction_logs` row, unpacks JSON fields (`result_preview`, `chart_specs`) |
| `backend/app/main.py` | Added `GET /history/{interaction_id}` — returns `InteractionDetail` shape matching `AskResponse` |
| `shared/contracts.py` | Added `InteractionDetail` Pydantic model |
| `frontend/app.py` | Rewrote history panel: DataFrame -> card list; added `fetch_interaction_detail()` cache; `_render_result_view()` helper shared by Retrieve and main analysis |

---

## 2. Streaming / Progressive Output (April 2026)

**Problem:** A single spinner during the entire 3-15s request - users had no feedback on what was happening.

**Feature:** Progressive UI updates during `/ask`:
1. "Generating SQL..." -> "Executing query..." -> "Generating answer..."
2. Answer text streams token-by-token as OpenAI returns chunks
3. Result table and charts appear as soon as data is available

**Technical:**
| File | Change |
|------|--------|
| `backend/app/llm.py` | Added `call_openai_summary_stream()` — async generator using OpenAI `stream: true` API, yields `(chunk, error)` |
| `backend/app/main.py` | Added `_sse_generator()` — yields JSON-line events: `status`, `sql_complete`, `table`, `charts`, `answer_chunk`, `complete`, `error`; `POST /ask/stream` endpoint via `StreamingResponse` with `text/event-stream` |
| `frontend/app.py` | Added `stream_api_post()` generator — consumes SSE via `requests.post(stream=True)`; replaced spinner with progressive rendering using `st.session_state` accumulator |

SSE event contract:
```json
{"type": "status", "message": "Generating SQL..."}
{"type": "sql_complete", "sql": "..."}
{"type": "table", "columns": [...], "rows": [...]}
{"type": "charts", "specs": [{...}]}
{"type": "answer_chunk", "text": "..."}
{"type": "complete", "interaction_id": "...", "answer": "..."}
{"type": "error", "message": "..."}
```

---

## 3. Suggested Questions / Quick Prompts (April 2026)

**Problem:** Blank question textarea with no guidance - users didn't know what to ask.

**Feature:** When the dataset schema is loaded, generates up to 6 suggested questions based on actual column types (numeric, date, text categories). Questions appear as pill buttons below the input. Clicking one auto-fills the textarea.

**Technical:**
| File | Change |
|------|--------|
| `frontend/app.py` | Added `_generate_suggested_questions(schema)` — classifies columns by `data_type`, builds templates (aggregation, top-N, trend, breakdown, comparison); renders as Streamlit pill buttons that write to `st.session_state.question_input` |

No backend changes required.

---

## 4. Column Auto-Descriptions (April 2026)

**Problem:** Column descriptions were empty for legacy datasets. Users had no way to understand what each field meant or to edit descriptions.

**Feature:** Auto-generated descriptions based on column name and data type (e.g., `region (text): geographic region`). Users can review and edit descriptions in the schema panel, then save them. Descriptions are included in the Groq prompt for better SQL generation.

**Technical:**
| File | Change |
|------|--------|
| `backend/app/db.py` | Added `_generate_column_description()` — maps common column names + data type hints to human-readable descriptions; enriched `fetch_table_columns()` to include descriptions; added `save_column_descriptions()` to persist edits to `dataset_metadata` JSONB |
| `backend/app/main.py` | Added `PUT /datasets/{dataset_id}/columns` — accepts `{"columns": [{"column_name": ..., "description": ...}, ...]}`; `create_uploaded_dataset()` now auto-generates descriptions on upload |
| `backend/app/llm.py` | Updated `call_groq_stage_a` to format columns as `name (type): description` in the Groq prompt |
| `shared/prompts.py` | `STAGE_A_SYSTEM_PROMPT` updated to instruct Groq to use column descriptions for semantic understanding |
| `frontend/app.py` | Replaced read-only column table with `st.data_editor` — `description` column is editable; "Save Descriptions" button calls PUT endpoint; `api_put_json()` helper added |

---

## 5. Dashboard-Style Multi-Chart Layout (April 2026)

**Problem:** With 2+ charts returned, stacking them vertically produced a long scroll - hard to scan at a glance.

**Feature:** When results include multiple chart types (bar + pie + line), the layout switches to a compact dashboard view inspired by modern BI dashboards:
1. Answer text (full width)
2. Charts rendered side-by-side in a 2-column grid, each in a bordered card
3. Summary metrics shown after charts, starting with `Rows` and `Columns`
4. Full result table inside a collapsed expander

Single-chart results retain the original flat vertical layout.

**Technical:**
| File | Change |
|------|--------|
| `frontend/app.py` | Added helpers `_should_exclude_for_kpi`, `_try_numeric`, `_is_highly_unique`, `_format_number`, `_compute_kpi_cards`, `_sort_charts_for_dashboard`, `_render_dashboard_view`; updated `_render_result_view()` to route to dashboard when 2+ visual charts; added dashboard CSS (`.kpi-row`, `.kpi-card`, etc.); simplified KPI logic to emphasize `Rows`, `Columns`, and only meaningful aggregates |

Safety heuristics in KPI derivation:
- Columns with `id`, `serial`, `code`, `rate`, `pct`, `ratio` in name are excluded from aggregation
- >95% unique columns skipped (likely identifiers)
- First two cards are always `Rows` and `Columns`
- Optional additional cards are limited to meaningful `Sum`, `Avg`, and non-trivial `distinct` metrics
- Charts sorted by priority: bar -> pie -> line
- Max 4 KPI cards displayed

---

## 6. Provider Selection and Upload Date Conversion (May-June 2026)

**Problem:** Model/provider choice was fixed in code, and uploads with date-like text columns required implicit inference with no user control.

**Feature:** The app now exposes a simple provider/model selector in the question UI and a simple upload checkbox for date-like text conversion.

Provider behavior:
- Default provider: `Groq`
- Default Groq model: `openai/gpt-oss-120b`
- Supported Groq models:
  - `openai/gpt-oss-120b`
  - `qwen/qwen3-32b`
- Supported DeepSeek models:
  - `deepseek-v4-flash`

Upload behavior:
- Checkbox:
  - `Convert detected date-like text columns to proper datetime`
- When enabled, highly date-like text columns are stored as `timestamptz`
- When disabled, those columns remain text and upload warnings explain that choice

**Technical:**
| File | Change |
|------|--------|
| `shared/contracts.py` | Added `provider` and `model` fields to `AskRequest` |
| `backend/app/config.py` | Added DeepSeek config keys (`DEEPSEEK_API_KEY`, `DEEPSEEK_MODEL`, `DEEPSEEK_BASE_URL`) |
| `backend/app/llm.py` | Replaced hardcoded provider calls with a minimal provider switch for Groq and DeepSeek; added `<think>...</think>` stripping before JSON parse |
| `backend/app/main.py` | Threaded provider/model selection through `/ask` and `/ask/stream`; upload endpoint accepts `convert_date_like_text` |
| `backend/app/db.py` | Upload type inference now respects the date-conversion flag and can return warnings when date-like columns are kept as text |
| `frontend/app.py` | Added Provider/Model dropdowns and upload date-conversion checkbox |
| `.env.example` | Documented DeepSeek environment variables |
