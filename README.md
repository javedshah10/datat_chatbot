# Data Chatbot MVP (TEST MODE)

MVP implementation for NL-to-SQL analytics chatbot with:
- Backend: FastAPI (Render.com)
- Frontend: Streamlit (Streamlit Cloud)
- Database: Supabase Postgres
- AI: Groq Kimi K2 0905 (SQL + chart planning) + OpenAI GPT-4o (final summary)

This repo is intentionally in **TEST MODE**:
- Uploads are disabled via feature flag.
- Users choose from preloaded Supabase datasets.

## Repo Structure

- `backend/` FastAPI API and orchestration
- `frontend/` Streamlit app
- `shared/` shared contracts and prompt templates
- `supabase/migrations/` SQL migrations
- `supabase/seeds/` seed SQL for metadata and optional demo tables
- `.env.example` environment template

## Implemented Endpoints

- `GET /health`
- `GET /datasets`
- `GET /datasets/{id}/schema`
- `POST /ask`
- `GET /history?dataset_id=...&limit=...`
- `POST /feedback`

## Hard Contract Enforcement

Implemented in backend tool layer (not trusting LLM output):
- SELECT-only SQL
- Exactly one allowlisted dataset table
- Allowlisted columns only
- Reject `SELECT *`
- Enforce/clamp `LIMIT <= MAX_ROWS` (default 20)
- Clamp selected columns to `MAX_COLS` (default 5)
- Charts must be 1-4 and reference only result columns
- Chart specs auto-regenerated if invalid

## Setup

## 1) Environment variables

Copy `.env.example` to `.env` and fill values:

```bash
cp .env.example .env
```

Required vars:
- `SUPABASE_DB_URL`
- `GROQ_API_KEY`
- `OPENAI_API_KEY`

Defaults:
- `GROQ_MODEL=moonshotai/kimi-k2-instruct-0905`
- `OPENAI_MODEL=gpt-4o`
- `TEST_MODE=true`
- `MAX_ROWS=20`, `MAX_COLS=5`, `MIN_CHARTS=1`, `MAX_CHARTS=4`

## 2) Supabase migrations + seed

Run in Supabase SQL editor in order:

1. `supabase/migrations/001_create_app_tables.sql`
2. `supabase/seeds/001_seed_test_mode.sql`

If demo data tables do not yet exist, run:
- `supabase/seeds/002_optional_demo_tables.sql`

## 3) Run backend locally

```bash
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
set -a; source ../.env; set +a
PYTHONPATH=.. uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

Health check:

```bash
curl http://localhost:8000/health
```

## 4) Run frontend locally

```bash
cd frontend
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
export BACKEND_URL=http://localhost:8000
streamlit run app.py
```

## Deploy

## Backend on Render

1. Create new Web Service from this repo.
2. Root directory: `backend`
3. Build command: `pip install -r requirements.txt`
4. Start command: `PYTHONPATH=.. uvicorn app.main:app --host 0.0.0.0 --port $PORT`
5. Set env vars from `.env.example`.

`backend/render.yaml` is included as a reference.

## Frontend on Streamlit Cloud

1. Create app from this repo.
2. Main file path: `frontend/app.py`
3. In Streamlit secrets, set:
   - `BACKEND_URL = "https://<your-render-service>.onrender.com"`
   - `HISTORY_LIMIT = 10`

## TEST MODE behavior

Frontend shows:
- `TEST MODE: Uploads are disabled. Using sample datasets.`
- `Using Supabase sample datasets`

Backend blocks uploads (`/datasets/upload`) while `TEST_MODE=true`.

## Switching TEST MODE off later (without rewrite)

1. Set `TEST_MODE=false`.
2. Implement upload ingestion flow behind `/datasets/upload`.
3. Reuse existing contracts:
   - Add new row in `datasets`
   - Add corresponding `dataset_metadata`
   - Existing `/datasets`, `/schema`, `/ask`, `/history`, `/feedback` continue unchanged.

No core architecture rewrite required.

## ASSUMPTIONS

- Supabase already has one or more queryable demo data tables (for example `sales_demo`, `logistics_demo`).
- Backend has direct Postgres access using `SUPABASE_DB_URL`.
- For MVP safety, queries are restricted to a single dataset table and SELECT-only SQL.
- `gpt-4o` is always called for final narrative (including empty-result responses), as required.
- Upload UI and ingestion are intentionally disabled in TEST MODE but kept as a feature-flagged extension point.
