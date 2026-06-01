# Data Chatbot MVP - Technical Specification

## 1. Purpose
Data Chatbot MVP enables users to query selected datasets in natural language, execute safe read-only SQL on Supabase Postgres, and receive:
- tabular results,
- visual charts,
- narrative insights in selected language.

## 2. System Architecture
- Frontend: Streamlit
- Backend: FastAPI
- Database: Supabase Postgres
- LLM providers:
  - Groq
  - DeepSeek

Repository root:
- `/root/chatbot/db_chatbot/datat_chatbot`

## 3. Main Code Locations
- Frontend app: `frontend/app.py`
- Backend API: `backend/app/main.py`
- DB/data layer: `backend/app/db.py`
- LLM client/orchestration: `backend/app/llm.py`
- SQL safety guardrails: `backend/app/sql_guardrails.py`
- API/data contracts: `shared/contracts.py`
- Runtime settings: `backend/app/config.py`
- Environment file: `.env`

## 4. Backend API Surface
- `GET /health`
  - Returns status and `test_mode` flag.
- `GET /datasets`
  - Returns registered datasets.
- `GET /datasets/{dataset_id}/schema`
  - Returns column schema and sample rows.
- `GET /datasets/{dataset_id}/download`
  - Returns CSV export.
- `GET /history?dataset_id=...&limit=...`
  - Returns recent interaction logs for dataset.
- `GET /history/{interaction_id}`
  - Returns full stored interaction detail for retrieval UX.
- `GET /kpi`
  - Returns operational KPI summary from interaction logs.
- `POST /ask`
  - Main analysis endpoint.
- `POST /ask/stream`
  - Streaming analysis endpoint returning SSE events.
- `POST /feedback`
  - Saves thumbs up/down and optional reason.
- `POST /datasets/upload`
  - CSV upload to create new dataset table + metadata.
- `PUT /datasets/{dataset_id}/columns`
  - Saves edited column descriptions into dataset metadata.
- `POST /auth/login`
  - App-level login for configured demo/admin users.
- `DELETE /datasets/{dataset_id}`
  - Admin-only delete for uploaded datasets.

## 5. Request Workflow (`/ask`)
1. Frontend sends:
   - `dataset_id`
   - `question`
   - `language`
   - `provider`
   - `model`
2. Backend validates:
   - question word limit (50 words),
   - test-mode IP usage policy,
   - data-related intent gate.
3. Backend loads selected dataset schema + sample rows.
4. Stage A (selected provider/model) generates:
   - SQL query,
   - chart specs.
5. SQL guardrails enforce:
   - single statement,
   - SELECT/UNION SELECT only,
   - one allowed table only,
   - no `SELECT *`,
   - allowed columns only,
   - row/column limits.
6. Backend executes SQL via read-only transaction.
7. On failure, backend performs strict retry (Stage A).
8. Chart specs are validated/repaired against result columns.
9. Stage B (selected provider/model) generates final narrative answer.
10. Backend logs interaction in `interaction_logs`.
11. Frontend renders:
   - answer text,
   - result table,
   - charts,
   - trust panel (enforced SQL),
   - feedback controls.

## 6. Streaming Workflow (`/ask/stream`)
1. Frontend sends the same payload used by `/ask`.
2. Backend emits server-sent events as JSON lines.
3. Event sequence includes:
   - `status`
   - `sql_complete`
   - `table`
   - `charts`
   - `answer_chunk`
   - `complete`
   - `error`
4. Frontend progressively updates status text, SQL trust panel, result table, charts, and streamed answer text.

Example event payloads:
```json
{"type":"status","message":"Generating SQL..."}
{"type":"sql_complete","sql":"select ..."}
{"type":"table","columns":["region","sales"],"rows":[{"region":"North","sales":10}]}
{"type":"charts","specs":[{"chart_type":"bar","title":"Bar chart","x":"region","y":"sales"}]}
{"type":"answer_chunk","text":"North region "}
{"type":"complete","interaction_id":"...","answer":"North region led sales.","columns":["region","sales"],"rows":[...],"charts":[...],"sql":"select ..."}
```

## 7. SQL Safety and Access Controls
Implemented in `backend/app/sql_guardrails.py` and `backend/app/db.py`:
- Parse SQL AST using `sqlglot`.
- Reject unsafe/invalid patterns.
- Clamp rows/columns.
- Execute with:
  - `SET TRANSACTION READ ONLY`.
- Optional defense in depth:
  - `SET LOCAL ROLE "<restricted_query_role>"` if configured.

## 8. LLM Pipeline
### Stage A (Provider-Selectable)
Input:
- question,
- language,
- table name,
- schema,
- sample rows,
- limits.

Schema context includes:
- column name
- data type
- human-readable description
- example value when available

Supported providers/models in current UI:
- Groq:
  - `openai/gpt-oss-120b`
  - `qwen/qwen3-32b`
- DeepSeek:
  - `deepseek-v4-flash`

Output (`GroqStageAOutput`):
- `sql`,
- `chart_specs`,
- assumptions.

### Stage B (Provider-Selectable)
Input:
- question,
- language,
- result columns,
- result rows.

Output:
- final user-facing narrative text.

Streaming variant:
- `call_openai_summary_stream()` yields incremental answer chunks for `/ask/stream`.

## 9. Upload Functionality (Phase 1)
Endpoint: `POST /datasets/upload`

Behavior:
- accepts `.csv` only,
- validates non-empty file,
- enforces size limit via `UPLOAD_MAX_MB`,
- parses CSV,
- sanitizes column identifiers,
- infers data types,
- supports a simple upload-time option to convert highly date-like text columns into proper datetime columns,
- creates physical table (`uploaded_<uuid>`),
- batch inserts rows,
- registers dataset in `public.datasets`,
- registers metadata in `public.dataset_metadata`.

Compatibility handling:
- `datasets` supports both schemas:
  - modern: `id`, `table_name`
  - legacy: `dataset_key`, `source_table`
- `dataset_metadata` supports both key variants:
  - `dataset_id` or `dataset_key`
- `updated_at` update is conditional if column exists.

Metadata behavior:
- upload auto-generates per-column descriptions,
- descriptions are stored in `dataset_metadata.columns`,
- saved description edits overwrite only description values while preserving other metadata fields.
- upload response may include warnings, for example when date-like text columns are intentionally kept as text.

## 10. Data Type Inference Rules
For uploaded columns (`backend/app/db.py`):
- integer-like numeric -> `bigint`
- decimal numeric -> `double precision`
- boolean-like values (`true/false/1/0/yes/no/y/n`) -> `boolean`
- datetime parse success >= 95% -> `timestamptz` when date conversion is enabled at upload time
- fallback -> `text`

## 11. Frontend UX and Behavior
Implemented in `frontend/app.py`:
- app login gate when auth is configured,
- dataset selector,
- provider/model selectors,
- upload panel,
- schema/sample preview,
- editable column descriptions via `st.data_editor`,
- suggested-question buttons derived from loaded schema,
- question input + language selector,
- run analysis,
- progressive streaming analysis UI,
- result table,
- chart rendering (line/bar/pie/table),
- dashboard-style multi-chart layout when 2+ visual charts are present,
- summary metrics cards rendered below charts, beginning with `Rows` and `Columns`,
- trust panel,
- feedback panel,
- recent history card panel with retrieve/refresh actions,
- admin-only uploaded-dataset delete action.

Performance-related behavior:
- `st.cache_data` for datasets/schema/history/download,
- lazy loading for schema and history sections,
- chart rendering uses pandas-native conversion for Plotly compatibility.

History interaction behavior:
- `Retrieve` loads stored answer, result preview, chart specs, and SQL from `interaction_logs`,
- `Refresh` re-runs the original question against the current dataset state.
- repeated questions are deduplicated in recent history per dataset, keeping the latest entry.

## 12. Operational Policies
- Question word limit: 50.
- Test mode rate limit:
  - max 7 requests per IP per 10 hours.
- Localhost IP exemption:
  - `127.0.0.1`, `::1`.
- Prompt screening:
  - only obviously unrelated English prompts are refused early.
  - normal dataset questions are delegated to LLM + schema + SQL guardrails without a positive keyword allowlist.
- DB outage handling:
  - SQLAlchemy errors mapped to HTTP 503 with user-friendly message.

## 13. Storage Model
Primary tables used:
- `public.datasets`
- `public.dataset_metadata`
- `public.interaction_logs`

`interaction_logs` captures:
- question,
- requester IP,
- generated/enforced SQL,
- result counts and preview,
- chart specs,
- final answer,
- models used,
- latency metrics,
- feedback,
- error classification.

`dataset_metadata.columns` stores per-column objects including:
- `column_name`
- `original_column_name`
- `data_type`
- `description`
- `example_value`

## 14. Configuration
Settings loaded from `.env` (preferred over ambient shell env for stability) in `backend/app/config.py`.

Important keys:
- `SUPABASE_DB_URL`
- `GROQ_API_KEY`
- `DEEPSEEK_API_KEY`
- `OPENAI_API_KEY` (if used in your deployment)
- `GROQ_MODEL`
- `DEEPSEEK_MODEL`
- `DEEPSEEK_BASE_URL`
- `OPENAI_MODEL`
- `TEST_MODE`
- `MAX_ROWS`, `MAX_COLS`, `MIN_CHARTS`, `MAX_CHARTS`
- `REQUEST_TIMEOUT_SECONDS`
- `UPLOAD_MAX_MB`
- `RESTRICTED_QUERY_ROLE` (optional)
- `APP_ADMIN_USER`, `APP_ADMIN_PASSWORD`
- `APP_DEMO_USER`, `APP_DEMO_PASSWORD`

## 15. Known Limits / Current Scope
- Upload supports CSV only.
- Dataset-level upload description is still optional in upload flow.
- SQL generation quality depends on schema clarity and user prompt specificity.
- Chart generation is constrained by result columns returned after guardrails.

## 16. End-to-End Functional Summary
The current app provides a controlled NL analytics workflow: dataset selection -> safe SQL generation/execution -> chart + narrative output -> interaction logging and feedback, with test-mode protections and schema-compatible upload support.
