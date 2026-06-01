# Data Chatbot MVP

Natural-language analytics app that converts user questions into safe SQL, executes on Supabase Postgres, and returns:
- table results,
- charts,
- narrative insights.

## Stack
- Frontend: Streamlit (`frontend/app.py`)
- Backend: FastAPI (`backend/app/main.py`)
- Database: Supabase Postgres
- SQL/Chart planning: provider-selectable (`backend/app/llm.py`)
- Narrative summary: provider-selectable (`backend/app/llm.py`)

## Repository Structure
- `backend/` API, orchestration, DB logic
- `frontend/` Streamlit UI
- `shared/` contracts and prompt templates
- `supabase/migrations/` SQL migrations
- `supabase/seeds/` seed metadata/demo data
- `TECH_SPEC.md` detailed technical specification

## Current API Endpoints
- `GET /health`
- `GET /datasets`
- `GET /datasets/{dataset_id}/schema`
- `GET /datasets/{dataset_id}/download`
- `GET /history?dataset_id=...&limit=...`
- `GET /history/{interaction_id}`
- `GET /kpi`
- `POST /ask`
- `POST /ask/stream`
- `POST /feedback`
- `POST /datasets/upload`
- `PUT /datasets/{dataset_id}/columns`
- `POST /auth/login`
- `DELETE /datasets/{dataset_id}`

## Core Functional Workflow
1. User selects dataset in Streamlit UI.
2. User asks a question (`/ask`) with selected output language.
3. Backend loads schema/sample rows for selected table.
4. Selected provider/model generates SQL + chart specs.
5. SQL guardrails validate/rewrite SQL.
6. SQL executes in read-only transaction.
7. Selected provider/model generates final narrative from result rows.
8. Backend logs interaction and returns table/charts/text.
9. Frontend renders answer, charts, trust SQL, feedback.

## Streaming UX
The app now supports progressive analysis via `POST /ask/stream`.

Event flow:
- `status`
- `sql_complete`
- `table`
- `charts`
- `answer_chunk`
- `complete`
- `error`

Frontend behavior:
- shows step-by-step status updates,
- renders table/charts before the full answer completes,
- streams answer text progressively into the final answer area.

## SQL Safety Guardrails
Implemented in `backend/app/sql_guardrails.py` and `backend/app/db.py`:
- single statement only
- only `SELECT` / `UNION SELECT`
- exactly one allowed table
- allowed columns only
- reject `SELECT *`
- enforce/clamp row and column limits
- chart specs validated against result columns
- SQL execution inside `SET TRANSACTION READ ONLY`
- optional `SET LOCAL ROLE` via `RESTRICTED_QUERY_ROLE`

## Upload Functionality (Active)
`POST /datasets/upload` currently supports CSV upload and ingestion.

Behavior:
- validates CSV extension, non-empty file, max size (`UPLOAD_MAX_MB`)
- parses CSV, sanitizes column names
- infers data types (`bigint`, `double precision`, `boolean`, `timestamptz`, `text`)
- upload UI includes a simple checkbox:
  - `Convert detected date-like text columns to proper datetime`
- if checked, highly date-like text columns are converted to `timestamptz`
- if unchecked, those columns stay as `text` and upload returns a warning
- creates physical uploaded table
- inserts rows in batches
- creates dataset registry row in `public.datasets`
- stores metadata in `public.dataset_metadata`
- handles legacy/current key compatibility:
  - `datasets`: `id` or `dataset_key`
  - `dataset_metadata`: `dataset_id` or `dataset_key`

Column metadata behavior:
- upload auto-generates a description per column,
- schema descriptions can be edited later and saved back to metadata,
- descriptions are included in the SQL-generation prompt to improve semantic accuracy.

## TEST MODE Policy
`TEST_MODE` controls request throttling behavior.

Current behavior in test mode:
- `/ask` limited to **7 requests per 10 hours per IP**
- localhost exempt (`127.0.0.1`, `::1`)

## Frontend Notes
Implemented in `frontend/app.py`:
- dataset selector
- upload panel
- schema/sample preview
- editable schema descriptions
- analysis prompt + language selection
- suggested-question buttons based on schema
- result table and Plotly charts (line/bar/pie/table)
- dashboard-style multi-chart layout with side-by-side charts
- summary metrics cards focused on `Rows`, `Columns`, and meaningful aggregates
- progressive streaming analysis UI
- feedback panel
- recent history retrieve/refresh cards

Performance behavior:
- `st.cache_data` for datasets/schema/history/download
- lazy-load buttons for schema and history sections
- pandas-native conversion before Plotly render for compatibility

History behavior:
- `Retrieve` loads the stored answer/table/charts/SQL from a previous interaction
- `Refresh` re-runs the original question against the current dataset state
- recent history is deduplicated by normalized question text per dataset, keeping the latest entry only

Prompt handling:
- obvious off-topic English prompts can be refused early
- normal dataset questions are passed through to the LLM and SQL guardrails without a hardcoded domain keyword allowlist

Provider/model behavior:
- UI exposes a provider dropdown:
  - `Groq`
  - `DeepSeek`
- UI exposes a model dropdown tied to the selected provider
- current model lists:
  - Groq:
    - `openai/gpt-oss-120b`
    - `qwen/qwen3-32b`
  - DeepSeek:
    - `deepseek-v4-flash`
- default provider: `Groq`
- default Groq model: `openai/gpt-oss-120b`

Authentication / admin behavior:
- app-level login can be enabled through `.env`
- roles:
  - `admin`
  - `demo`
- admin-only capability:
  - delete uploaded datasets via `DELETE /datasets/{dataset_id}`
- delete removes:
  - uploaded table
  - dataset metadata
  - dataset registry row
  - interaction history for that dataset

## Environment Configuration
Settings are loaded from `.env` via `backend/app/config.py`.

Required:
- `SUPABASE_DB_URL`
- provider keys as needed:
  - `GROQ_API_KEY`
  - `DEEPSEEK_API_KEY`
  - `OPENAI_API_KEY` (only if you still use it)

Common optional/controls:
- `TEST_MODE`
- `GROQ_MODEL`
- `DEEPSEEK_MODEL`
- `DEEPSEEK_BASE_URL`
- `OPENAI_MODEL`
- `MAX_ROWS`, `MAX_COLS`, `MIN_CHARTS`, `MAX_CHARTS`
- `REQUEST_TIMEOUT_SECONDS`
- `UPLOAD_MAX_MB`
- `RESTRICTED_QUERY_ROLE`
- `APP_ADMIN_USER`, `APP_ADMIN_PASSWORD`
- `APP_DEMO_USER`, `APP_DEMO_PASSWORD`

`.env.example` contains keys only (no secrets).

## Local Run
### Backend
```bash
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
set -a; source ../.env; set +a
PYTHONPATH=.. uvicorn app.main:app --host 127.0.0.1 --port 8010
```

### Frontend
```bash
cd frontend
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
export BACKEND_URL=http://127.0.0.1:8010
streamlit run app.py --server.port 8510 --server.baseUrlPath datat
```

## Database Setup
Run in Supabase SQL editor:
1. `supabase/migrations/001_create_app_tables.sql`
2. `supabase/seeds/001_seed_test_mode.sql`
3. (optional) `supabase/seeds/002_optional_demo_tables.sql`

## Known Scope / Limits
- Upload format: CSV only
- Upload description is still optional in current upload UI
- Query quality depends on schema clarity and user prompt quality
- Charts are constrained by post-guardrail result columns

## Additional Documentation
For full implementation detail and request flow, see `TECH_SPEC.md`.
