-- Enable UUID generation for interaction logs.
create extension if not exists pgcrypto;

create table if not exists public.datasets (
  id text primary key,
  display_name text not null,
  table_name text not null unique,
  description text,
  created_at timestamptz not null default now()
);

create table if not exists public.dataset_metadata (
  dataset_id text primary key references public.datasets(id) on delete cascade,
  columns jsonb not null default '[]'::jsonb,
  updated_at timestamptz not null default now()
);

create table if not exists public.interaction_logs (
  id uuid primary key default gen_random_uuid(),
  created_at timestamptz not null default now(),
  dataset_id text not null references public.datasets(id) on delete restrict,
  user_question text not null,
  groq_sql text,
  enforced_sql text,
  result_row_count int,
  result_col_count int,
  result_preview jsonb,
  chart_specs jsonb,
  final_answer_text text,
  models_used jsonb,
  latency_ms_total int,
  latency_ms_sql int,
  latency_ms_llm int,
  feedback_rating text check (feedback_rating in ('up', 'down')),
  feedback_reason text,
  error_type text,
  error_message text
);

create index if not exists idx_interaction_logs_dataset_created
  on public.interaction_logs (dataset_id, created_at desc);

create index if not exists idx_dataset_metadata_columns_gin
  on public.dataset_metadata using gin(columns);
