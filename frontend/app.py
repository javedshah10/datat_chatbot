from __future__ import annotations

from collections import Counter
import html
import json
import os
import logging
import time
from threading import Thread
from itertools import count
from typing import Any, Dict, List

import pandas as pd
native_pd = pd
import plotly.express as px
import requests
import streamlit as st

st.set_page_config(layout="wide", page_title="Data Chatbot MVP")
logger = logging.getLogger(__name__)
PLOTLY_RENDER_SEQ = count(1)


def _to_plotly_df(df: Any) -> Any:
    if native_pd is None:
        return df
    if isinstance(df, native_pd.DataFrame):
        return df
    if hasattr(df, "to_pandas"):
        try:
            return df.to_pandas()
        except Exception:
            pass
    try:
        return native_pd.DataFrame(df)
    except Exception:
        return df


def _safe_secret(name: str, default: str) -> str:
    local_secrets = "/root/chatbot/db_chatbot/datat_chatbot/.streamlit/secrets.toml"
    global_secrets = "/root/.streamlit/secrets.toml"
    if os.path.exists(local_secrets) or os.path.exists(global_secrets):
        try:
            return st.secrets.get(name, default)
        except Exception:
            return default
    return default


BACKEND_URL = _safe_secret("BACKEND_URL", os.getenv("BACKEND_URL", "http://localhost:8000"))
HISTORY_LIMIT = min(7, int(_safe_secret("HISTORY_LIMIT", os.getenv("HISTORY_LIMIT", "7"))))
QUESTION_WORD_LIMIT = 50
PROVIDER_MODELS = {
    "Groq": ["openai/gpt-oss-120b", "qwen/qwen3-32b"],
    "DeepSeek": ["deepseek-v4-flash"],
}


st.markdown(
    """
<style>
:root {
    --bg-deep: #020203;
    --panel-bg: rgba(13, 17, 23, 0.86);
    --border: rgba(255, 255, 255, 0.08);
    --border-active: rgba(62, 207, 142, 0.35);
    --accent: #3ecf8e;
    --accent-soft: rgba(62, 207, 142, 0.08);
    --primary-action: #2563eb;
    --text-primary: #f0f3f6;
    --text-secondary: #c2ccd6;
}

.stApp {
    background: radial-gradient(circle at 10% -10%, rgba(62,207,142,0.06), transparent 30%),
                radial-gradient(circle at 90% 10%, rgba(244,63,94,0.08), transparent 34%),
                var(--bg-deep);
    color: var(--text-primary);
}

[data-testid="stHeader"] { background: transparent; }
[data-testid="stAppViewContainer"] > .main {
    max-width: 1400px;
    margin: 0 auto;
}
[data-testid="stAppViewContainer"] .block-container {
    max-width: 1400px;
    padding-top: 0.85rem;
    padding-left: 1.2rem;
    padding-right: 1.2rem;
}

.test-mode-strip {
    position: fixed;
    top: 0;
    left: 0;
    right: 0;
    height: 30px;
    background: rgba(245, 158, 11, 0.06);
    border-bottom: 1px solid rgba(245, 158, 11, 0.12);
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 0.74rem;
    letter-spacing: 0.03em;
    z-index: 9999;
    color: #f59e0b;
    backdrop-filter: blur(8px);
}

.main-wrap {
    margin-top: 30px;
}

.brand-header {
    text-align: center;
    margin-bottom: 0.8rem;
}

.brand-tag {
    color: var(--accent);
    font-size: 0.78rem;
    letter-spacing: 0.35em;
    margin-bottom: 0.45rem;
}

.brand-title {
    font-size: 2.5rem;
    font-weight: 800;
    margin: 0;
    letter-spacing: -0.02em;
    background: linear-gradient(135deg, #ffffff, #3ecf8e);
    -webkit-background-clip: text;
    -webkit-text-fill-color: transparent;
}

.status-badge {
    display: inline-block;
    margin-top: 0.55rem;
    padding: 0.35rem 0.8rem;
    font-size: 0.78rem;
    border-radius: 999px;
    border: 1px solid rgba(59,130,246,0.25);
    color: #60a5fa;
    background: rgba(59,130,246,0.08);
}

.step-label {
    color: var(--text-secondary);
    text-transform: uppercase;
    letter-spacing: 0.07em;
    font-size: 0.72rem;
    margin-bottom: 0.35rem;
}

.section-wrap {
    border: 1px solid var(--border);
    background: var(--panel-bg);
    border-radius: 12px;
    padding: 0.72rem 0.9rem;
    margin-bottom: 0.78rem;
}

.section-gap {
    margin-top: 0.55rem;
}

.stTextArea textarea {
    background: #06090d !important;
    border: 1px solid var(--border-active) !important;
    color: #fff !important;
}

.stSelectbox [data-baseweb="select"] > div {
    background: #06090d !important;
    border: 1px solid var(--border) !important;
    color: #f4f8fc !important;
}

/* Remove BaseWeb's extra top indicator line above the select control */
.stSelectbox [data-baseweb="select"] > div::before,
.stSelectbox [data-baseweb="select"] > div::after {
    content: none !important;
    display: none !important;
}

.stSelectbox label,
[data-testid="stWidgetLabel"] p {
    color: #e7eef6 !important;
    opacity: 1 !important;
}

.stSelectbox [data-baseweb="select"] span,
.stSelectbox [data-baseweb="select"] input {
    color: #f4f8fc !important;
    -webkit-text-fill-color: #f4f8fc !important;
}

.stSelectbox [data-baseweb="select"] svg {
    fill: #dbe6f0 !important;
}

.stButton button[kind="primary"],
.stButton button[data-testid="stBaseButton-primary"],
button[data-testid="stBaseButton-primary"] {
    background: var(--accent) !important;
    border: 1px solid var(--accent) !important;
    color: #022015 !important;
    border-radius: 8px !important;
    font-weight: 700 !important;
    min-height: 42px !important;
}

.stButton button[kind="primary"]:hover,
.stButton button[data-testid="stBaseButton-primary"]:hover,
button[data-testid="stBaseButton-primary"]:hover {
    background: #34b97e !important;
    border-color: #34b97e !important;
}

.stButton button:not([kind="primary"]) {
    background: #111827 !important;
    color: #e5edf5 !important;
    border: 1px solid #374151 !important;
    border-radius: 8px !important;
}

.stButton button:not([kind="primary"]):hover {
    background: #1f2937 !important;
    border-color: #4b5563 !important;
}

.stDownloadButton button {
    background: rgba(62,207,142,0.10) !important;
    color: #b8f3d7 !important;
    border: 1px solid var(--border-active) !important;
    border-radius: 8px !important;
}

.stDownloadButton button:hover {
    background: rgba(62,207,142,0.18) !important;
    border-color: var(--accent) !important;
}

[data-testid="stExpander"] {
    border: 1px solid var(--border) !important;
    border-radius: 10px !important;
    background: rgba(0,0,0,0.2) !important;
}

[data-testid="stDataFrame"] {
    border: 1px solid var(--border);
    border-radius: 12px;
    overflow: hidden;
}

.small-note {
    color: var(--text-secondary);
    font-size: 0.85rem;
}

.compact-caption {
    color: var(--text-secondary);
    margin-top: -0.28rem;
    margin-bottom: 0.3rem;
    font-size: 0.82rem;
}

.control-spacer {
    height: 1.8rem;
}

.friendly-error {
    margin-top: 0.35rem;
    margin-bottom: 0.2rem;
    padding: 0.9rem 1rem;
    border-radius: 10px;
    border: 1px solid rgba(245, 158, 11, 0.45);
    background: rgba(245, 158, 11, 0.12);
    color: #fde68a;
    font-size: 1.05rem;
    line-height: 1.45;
    font-weight: 600;
}

.answer-rtl {
    direction: rtl;
    text-align: right;
    unicode-bidi: plaintext;
    font-size: 1.02rem;
    line-height: 1.65;
}

.answer-block {
    white-space: pre-wrap;
    font-size: 1.02rem;
    line-height: 1.65;
}

[data-testid="stCaptionContainer"] p {
    color: #c9d3dd !important;
}

[data-testid="stExpander"] p {
    color: #d2dbe4;
}

.kpi-row {
    display: flex;
    gap: 1rem;
    flex-wrap: wrap;
    margin-bottom: 0.8rem;
}

.kpi-card {
    flex: 1 1 140px;
    max-width: 220px;
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 0.7rem 0.9rem;
    background: var(--panel-bg);
    border-left: 3px solid var(--accent);
}

.kpi-value {
    display: block;
    font-size: 1.6rem;
    font-weight: 800;
    color: var(--text-primary);
}

.kpi-label {
    display: block;
    font-size: 0.75rem;
    color: var(--text-secondary);
    margin-top: 0.15rem;
}

.chart-container {
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 0.5rem;
    margin-bottom: 0.8rem;
    background: var(--panel-bg);
}
</style>
<div class="test-mode-strip">TEST MODE: Using Supabase sample datasets.</div>
<div class="main-wrap">
  <div class="brand-header">
    <div class="brand-tag">INTELLIGENT ANALYTICS</div>
    <h1 class="brand-title">Data Chatbot MVP</h1>
    <div class="status-badge">Using Supabase sample datasets</div>
  </div>
</div>
""",
    unsafe_allow_html=True,
)


def api_get(path: str, params: Dict[str, Any] | None = None) -> Any:
    resp = requests.get(f"{BACKEND_URL}{path}", params=params, timeout=45)
    resp.raise_for_status()
    return resp.json()


def api_post(path: str, payload: Dict[str, Any]) -> Any:
    resp = requests.post(f"{BACKEND_URL}{path}", json=payload, timeout=90)
    resp.raise_for_status()
    return resp.json()


def api_put_json(path: str, payload: Dict[str, Any]) -> Any:
    resp = requests.put(f"{BACKEND_URL}{path}", json=payload, timeout=90)
    resp.raise_for_status()
    return resp.json()


def _auth_headers() -> Dict[str, str]:
    username = st.session_state.get("auth_username", "")
    password = st.session_state.get("auth_password", "")
    if not username or not password:
        return {}
    return {
        "X-App-User": username,
        "X-App-Password": password,
    }


def api_delete(path: str) -> Any:
    resp = requests.delete(f"{BACKEND_URL}{path}", headers=_auth_headers(), timeout=120)
    resp.raise_for_status()
    return resp.json()


def api_login(username: str, password: str) -> Any:
    resp = requests.post(
        f"{BACKEND_URL}/auth/login",
        json={"username": username, "password": password},
        timeout=45,
    )
    resp.raise_for_status()
    return resp.json()


def api_post_file(path: str, file_name: str, file_bytes: bytes, form_fields: Dict[str, Any]) -> Any:
    files = {"file": (file_name, file_bytes, "text/csv")}
    resp = requests.post(f"{BACKEND_URL}{path}", files=files, data=form_fields, timeout=(15, 600))
    resp.raise_for_status()
    return resp.json()


def upload_with_progress(file_name: str, file_bytes: bytes, form_fields: Dict[str, Any]) -> Any:
    result: Dict[str, Any] = {}
    error: Dict[str, Exception] = {}
    progress_bar = st.progress(0, text="Preparing upload...")
    status_placeholder = st.empty()
    stages = [
        (10, "Uploading CSV to backend..."),
        (30, "Validating CSV structure..."),
        (55, "Inferring schema and types..."),
        (80, "Pushing data to Supabase..."),
        (92, "Finalizing dataset metadata..."),
    ]

    def _worker() -> None:
        try:
            result["value"] = api_post_file(
                "/datasets/upload",
                file_name=file_name,
                file_bytes=file_bytes,
                form_fields=form_fields,
            )
        except Exception as exc:  # pragma: no cover
            error["value"] = exc

    worker = Thread(target=_worker, daemon=True)
    worker.start()

    stage_index = 0
    progress_bar.progress(stages[stage_index][0], text=stages[stage_index][1])
    while worker.is_alive():
        status_placeholder.caption(stages[stage_index][1])
        time.sleep(0.6)
        if stage_index < len(stages) - 1:
            stage_index += 1
            progress_bar.progress(stages[stage_index][0], text=stages[stage_index][1])

    worker.join()
    status_placeholder.empty()

    if "value" in error:
        progress_bar.empty()
        raise error["value"]

    progress_bar.progress(100, text="Upload complete.")
    return result["value"]


def api_get_bytes(path: str, params: Dict[str, Any] | None = None) -> bytes:
    resp = requests.get(f"{BACKEND_URL}{path}", params=params, timeout=120)
    resp.raise_for_status()
    return resp.content


def stream_api_post(path: str, payload: Dict[str, Any]) -> Any:
    with requests.post(
        f"{BACKEND_URL}{path}",
        json=payload,
        timeout=(10, 300),
        stream=True,
        headers={"Accept": "text/event-stream"},
    ) as resp:
        resp.raise_for_status()
        for raw_line in resp.iter_lines(decode_unicode=True):
            if not raw_line or not raw_line.startswith("data:"):
                continue
            data = raw_line[5:].strip()
            if not data:
                continue
            try:
                yield json.loads(data)
            except json.JSONDecodeError:
                continue


def _show_login_gate() -> None:
    st.markdown("<div class='section-wrap'>", unsafe_allow_html=True)
    st.subheader("Login")
    st.markdown(
        "<div class='compact-caption'>Use the app credentials configured for this deployment.</div>",
        unsafe_allow_html=True,
    )
    with st.form("app_login_form", clear_on_submit=False):
        username = st.text_input("Username")
        password = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Sign In", type="primary", use_container_width=True)
    if submitted:
        try:
            auth = api_login(username.strip(), password)
        except requests.HTTPError as exc:
            detail = ""
            try:
                detail = exc.response.json().get("detail", "")
            except Exception:
                detail = str(exc)
            st.error(detail or "Login failed.")
        except Exception as exc:
            st.error(f"Login failed: {exc}")
        else:
            st.session_state.auth_username = auth["username"]
            st.session_state.auth_password = password
            st.session_state.auth_role = auth["role"]
            st.rerun()
    st.markdown("</div>", unsafe_allow_html=True)
    st.stop()


@st.cache_data(show_spinner=False, ttl=300)
def fetch_dataset_csv(dataset_id: str) -> bytes:
    return api_get_bytes(f"/datasets/{dataset_id}/download")


@st.cache_data(show_spinner=False, ttl=60)
def fetch_health() -> Any:
    return api_get("/health")


@st.cache_data(show_spinner=False, ttl=120)
def fetch_datasets() -> Any:
    return api_get("/datasets")


@st.cache_data(show_spinner=False, ttl=120)
def fetch_dataset_schema(dataset_id: str) -> Any:
    return api_get(f"/datasets/{dataset_id}/schema")


@st.cache_data(show_spinner=False, ttl=60)
def fetch_recent_history(dataset_id: str, limit: int) -> Any:
    return api_get("/history", params={"dataset_id": dataset_id, "limit": limit})


@st.cache_data(show_spinner=False, ttl=120)
def fetch_interaction_detail(interaction_id: str) -> Any:
    return api_get(f"/history/{interaction_id}")


if "auth_username" not in st.session_state:
    st.session_state.auth_username = ""
if "auth_password" not in st.session_state:
    st.session_state.auth_password = ""
if "auth_role" not in st.session_state:
    st.session_state.auth_role = ""
if "flash_message" not in st.session_state:
    st.session_state.flash_message = ""


_CHART_TYPE_PRIORITY = {"bar": 0, "pie": 1, "line": 2}
_KPI_EXCLUDE_PATTERNS = {"id", "serial", "number", "code", "pk", "fk", "_id", "index", "_idx"}
_RATE_PATTERNS = {"rate", "pct", "ratio"}


def _should_exclude_for_kpi(col_name: str) -> bool:
    lower = (col_name or "").lower()
    return any(pattern in lower for pattern in _KPI_EXCLUDE_PATTERNS | _RATE_PATTERNS)


def _render_answer_text(answer_text: str, language: str) -> None:
    safe_text = html.escape(answer_text or "").replace("\n", "<br>")
    css_class = "answer-rtl" if language == "Arabic" or any("\u0600" <= c <= "\u06FF" for c in answer_text or "") else "answer-block"
    st.markdown(f"<div class='{css_class}'>{safe_text}</div>", unsafe_allow_html=True)


def _dataset_option_label(dataset: Dict[str, Any], display_name_counts: Counter[str]) -> str:
    display_name = dataset["display_name"]
    if display_name_counts.get(display_name, 0) > 1:
        return f"{display_name} [{dataset['id']}]"
    return display_name


def _try_numeric(series: pd.Series) -> pd.Series:
    return pd.to_numeric(series, errors="coerce")


def _is_highly_unique(series: pd.Series, threshold: float = 0.95) -> bool:
    non_null = series.dropna()
    if len(non_null) <= 2:
        return False
    return (non_null.nunique() / len(non_null)) > threshold


def _format_number(value: Any) -> str:
    if value is None or pd.isna(value):
        return "0"
    if isinstance(value, float):
        if value.is_integer() and abs(value) < 1e12:
            return f"{int(value):,}"
        return f"{value:,.1f}"
    if isinstance(value, int):
        return f"{value:,}"
    return str(value)


def _compute_kpi_cards(result_rows: List[Dict[str, Any]]) -> str:
    if not result_rows or len(result_rows) < 2:
        return ""

    df = native_pd.DataFrame(result_rows)
    if df.empty:
        return ""

    cards: List[str] = [
        (
            '<div class="kpi-card">'
            f'<span class="kpi-value">{len(result_rows):,}</span>'
            '<span class="kpi-label">Rows</span></div>'
        ),
        (
            '<div class="kpi-card">'
            f'<span class="kpi-value">{len(df.columns):,}</span>'
            '<span class="kpi-label">Columns</span></div>'
        )
    ]

    numeric_cols: List[str] = []
    text_cols: List[str] = []
    for col in df.columns:
        if _should_exclude_for_kpi(col) or _is_highly_unique(df[col]):
            continue
        coerced = _try_numeric(df[col])
        non_null_count = int(coerced.notna().sum())
        if non_null_count > 0 and (non_null_count / len(df[col]) >= 0.5):
            numeric_cols.append(col)
        else:
            text_cols.append(col)

    for col in numeric_cols:
        if len(cards) >= 4:
            break
        total = _try_numeric(df[col]).sum()
        if pd.notna(total) and total != 0:
            cards.append(
                (
                    '<div class="kpi-card">'
                    f'<span class="kpi-value">{_format_number(total)}</span>'
                    f'<span class="kpi-label">Sum - {col}</span></div>'
                )
            )
            break

    for col in numeric_cols:
        if len(cards) >= 4:
            break
        avg = _try_numeric(df[col]).mean()
        if pd.notna(avg):
            cards.append(
                (
                    '<div class="kpi-card">'
                    f'<span class="kpi-value">{_format_number(avg)}</span>'
                    f'<span class="kpi-label">Avg - {col}</span></div>'
                )
            )
            break

    for col in text_cols:
        if len(cards) >= 4:
            break
        distinct = df[col].nunique(dropna=True)
        if 1 < distinct < len(df):
            cards.append(
                (
                    '<div class="kpi-card">'
                    f'<span class="kpi-value">{distinct:,}</span>'
                    f'<span class="kpi-label">{col} distinct</span></div>'
                )
            )
            break

    return f'<div class="kpi-row">{" ".join(cards)}</div>'


def _sort_charts_for_dashboard(chart_specs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    visual_specs = [spec for spec in chart_specs if spec.get("chart_type") in ("bar", "pie", "line")]
    return sorted(visual_specs, key=lambda spec: _CHART_TYPE_PRIORITY.get(spec.get("chart_type"), 99))


def _render_dashboard_view(result: Dict[str, Any], language: str) -> None:
    st.subheader("Final Answer")
    _render_answer_text(result.get("answer_text", ""), language)

    result_rows = result.get("result_rows") or []
    if not result_rows:
        st.info("No matching rows returned.")
        with st.expander("Trust panel", expanded=False):
            trust = result.get("trust", {})
            st.code(trust.get("enforced_sql", ""), language="sql")
        return

    df = pd.DataFrame(result_rows)
    visual_specs = _sort_charts_for_dashboard(result.get("chart_specs", []))
    if visual_specs:
        st.markdown("**Charts**")
        for start_idx in range(0, len(visual_specs), 2):
            specs_row = visual_specs[start_idx:start_idx + 2]
            columns = st.columns(len(specs_row))
            for offset, spec in enumerate(specs_row, start=1):
                with columns[offset - 1]:
                    with st.container(border=True):
                        render_chart(df, spec, start_idx + offset)

    kpi_html = _compute_kpi_cards(result_rows)
    if kpi_html:
        st.markdown("**Summary Metrics**")
        st.markdown(kpi_html, unsafe_allow_html=True)

    with st.expander("Full result table", expanded=False):
        st.dataframe(df, use_container_width=True)

    with st.expander("Trust panel", expanded=False):
        trust = result.get("trust", {})
        st.code(trust.get("enforced_sql", ""), language="sql")


def _generate_suggested_questions(schema: Dict[str, Any]) -> List[str]:
    columns = schema.get("columns", []) if schema else []
    numeric_cols = [c["column_name"] for c in columns if any(token in c.get("data_type", "") for token in ("int", "double", "numeric", "real", "decimal"))]
    date_cols = [c["column_name"] for c in columns if any(token in c.get("data_type", "") for token in ("date", "time"))]
    text_cols = [c["column_name"] for c in columns if c["column_name"] not in numeric_cols and c["column_name"] not in date_cols]
    suggestions: List[str] = []
    if numeric_cols and text_cols:
        suggestions.append(f"Show total {numeric_cols[0]} by {text_cols[0]}")
        suggestions.append(f"Show top 10 {text_cols[0]} by {numeric_cols[0]}")
        suggestions.append(f"What is the average {numeric_cols[0]} by {text_cols[0]}?")
    if numeric_cols and date_cols:
        suggestions.append(f"Show trend of {numeric_cols[0]} by {date_cols[0]}")
    if text_cols:
        suggestions.append(f"Count records by {text_cols[0]}")
    if len(text_cols) > 1 and numeric_cols:
        suggestions.append(f"Break down {numeric_cols[0]} by {text_cols[0]} and {text_cols[1]}")
    seen: List[str] = []
    for suggestion in suggestions:
        if suggestion not in seen:
            seen.append(suggestion)
    return seen[:6]


def _render_result_view(result: Dict[str, Any], language: str) -> None:
    visual_count = sum(
        1
        for spec in result.get("chart_specs", [])
        if spec.get("chart_type") in ("bar", "pie", "line")
    )
    if visual_count >= 2 and result.get("result_rows"):
        _render_dashboard_view(result, language)
        return

    st.subheader("Final Answer")
    _render_answer_text(result.get("answer_text", ""), language)

    if result.get("result_rows"):
        df = pd.DataFrame(result["result_rows"])
        st.markdown("**Result table**")
        st.dataframe(df, use_container_width=True)

        st.markdown("**Charts**")
        for idx, spec in enumerate(result.get("chart_specs", []), start=1):
            render_chart(df, spec, idx)
    else:
        st.info("No matching rows returned.")

    with st.expander("Trust panel", expanded=False):
        trust = result.get("trust", {})
        st.code(trust.get("enforced_sql", ""), language="sql")


def render_chart(df: pd.DataFrame, spec: Dict[str, Any], idx: int) -> None:
    valid_types = {"line", "bar", "pie", "table"}
    ctype = spec.get("chart_type")
    chart_key = f"plotly_chart_{next(PLOTLY_RENDER_SEQ)}_{idx}"
    if ctype not in valid_types:
        st.caption(f"Unsupported chart type '{ctype}' - skipping chart {idx}.")
        logger.warning("Skipped chart %d: unsupported chart_type '%s'", idx, ctype)
        return

    title = spec.get("title") or f"Chart {idx}"
    x = spec.get("x")
    y = spec.get("y")
    point_count = len(df.index)
    show_value_labels = point_count <= 12

    if ctype == "line" and x and y and x in df.columns and y in df.columns:
        plot_df = _to_plotly_df(df)
        fig = px.line(plot_df, x=x, y=y, title=title)
        fig.update_traces(
            mode="lines+markers",
            text=plot_df[y] if show_value_labels else None,
            textposition="top center",
            hovertemplate=f"{x}: %{{x}}<br>{y}: %{{y}}<extra></extra>",
        )
        fig.update_layout(
            margin=dict(l=12, r=12, t=56, b=12),
            title=dict(font=dict(size=16)),
            xaxis=dict(title=None, tickangle=-20, automargin=True),
            yaxis=dict(title=None, automargin=True),
            hovermode="x unified",
        )
        st.plotly_chart(fig, use_container_width=True, key=chart_key)
    elif ctype == "bar" and x and y and x in df.columns and y in df.columns:
        labels_enabled = True
        warning_reason = None
        bar_df = df[[x, y]].copy()
        numeric_y = pd.to_numeric(bar_df[y], errors="coerce")
        if numeric_y.isna().any():
            labels_enabled = False
            warning_reason = f"non-numeric values found in '{y}'"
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
                warning_reason = "label/y mismatch detected"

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
            fig.update_traces(
                texttemplate="%{y}",
                textposition="outside",
                cliponaxis=False,
            )
        else:
            fig.update_traces(textposition="none")
            if warning_reason:
                logger.warning("Disabled bar labels for chart '%s': %s", title, warning_reason)

        fig.update_layout(
            margin=dict(l=12, r=12, t=56, b=12),
            title=dict(font=dict(size=16)),
            xaxis=dict(title=None, tickangle=-20, automargin=True),
            yaxis=dict(title=None, automargin=True),
            bargap=0.25,
        )
        st.plotly_chart(fig, use_container_width=True, key=chart_key)
    elif ctype == "pie" and x and y and x in df.columns and y in df.columns:
        fig = px.pie(_to_plotly_df(df), names=x, values=y, title=title)
        fig.update_traces(
            textinfo="label+percent" if show_value_labels else "percent",
            textposition="inside",
            insidetextorientation="radial",
            hovertemplate=f"{x}: %{{label}}<br>{y}: %{{value}} (%{{percent}})<extra></extra>",
        )
        fig.update_layout(
            margin=dict(l=12, r=12, t=56, b=12),
            title=dict(font=dict(size=16)),
            uniformtext_minsize=10,
            uniformtext_mode="hide",
            showlegend=not show_value_labels,
        )
        st.plotly_chart(fig, use_container_width=True, key=chart_key)
    elif ctype == "table":
        st.subheader(title)
        st.dataframe(df, use_container_width=True)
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

try:
    health = fetch_health()
except Exception:
    health = {"app_login_enabled": False}

login_required = bool(health.get("app_login_enabled"))
if login_required and not st.session_state.auth_role:
    _show_login_gate()

try:
    datasets = fetch_datasets()
except Exception as exc:
    st.error(f"Backend unavailable: {exc}")
    st.stop()

last_upload = st.session_state.get("last_upload_result")
if last_upload:
    uploaded_id = last_upload.get("dataset_id")
    if uploaded_id and all(d.get("id") != uploaded_id for d in datasets):
        datasets = [
            {
                "id": uploaded_id,
                "display_name": last_upload.get("display_name", uploaded_id),
                "table_name": last_upload.get("table_name", ""),
                "description": None,
            }
        ] + datasets

if not datasets:
    st.error("No datasets found. Seed Supabase datasets metadata first.")
    st.stop()

if "last_interaction_id" not in st.session_state:
    st.session_state.last_interaction_id = None
if "last_result" not in st.session_state:
    st.session_state.last_result = None
if "last_language" not in st.session_state:
    st.session_state.last_language = "English"
if "last_upload_result" not in st.session_state:
    st.session_state.last_upload_result = None
if "schema_loaded_dataset_id" not in st.session_state:
    st.session_state.schema_loaded_dataset_id = None
if "history_loaded_dataset_id" not in st.session_state:
    st.session_state.history_loaded_dataset_id = None
if "question_input" not in st.session_state:
    st.session_state.question_input = ""

auth_left, auth_right = st.columns([4, 1])
with auth_left:
    if login_required and st.session_state.auth_role:
        st.caption(f"Signed in as `{st.session_state.auth_username}` ({st.session_state.auth_role})")
    elif not login_required:
        st.caption("App login is not configured yet. Set admin/demo passwords in `.env` to enable it.")
with auth_right:
    if login_required and st.button("Logout", use_container_width=True):
        st.session_state.auth_username = ""
        st.session_state.auth_password = ""
        st.session_state.auth_role = ""
        st.session_state.last_interaction_id = None
        st.session_state.last_result = None
        st.session_state.last_upload_result = None
        st.rerun()

if st.session_state.flash_message:
    st.success(st.session_state.flash_message)
    st.session_state.flash_message = ""

st.subheader("Choose Dataset")
st.markdown("<div class='compact-caption'>Choose one preloaded Supabase dataset.</div>", unsafe_allow_html=True)
if st.button("Refresh Dataset List", use_container_width=False):
    fetch_datasets.clear()
    try:
        datasets = fetch_datasets()
        last_upload = st.session_state.get("last_upload_result")
        if last_upload:
            uploaded_id = last_upload.get("dataset_id")
            if uploaded_id and all(d.get("id") != uploaded_id for d in datasets):
                datasets = [
                    {
                        "id": uploaded_id,
                        "display_name": last_upload.get("display_name", uploaded_id),
                        "table_name": last_upload.get("table_name", ""),
                        "description": None,
                    }
                ] + datasets
        st.success("Dataset list refreshed.")
    except Exception as exc:
        st.error(f"Could not refresh datasets: {exc}")
display_name_counts = Counter(d["display_name"] for d in datasets)
dataset_options = [
    (_dataset_option_label(dataset, display_name_counts), dataset)
    for dataset in datasets
]
selection = st.selectbox(
    "Dataset",
    options=[label for label, _ in dataset_options],
    label_visibility="collapsed",
)
selected_dataset = next(dataset for label, dataset in dataset_options if label == selection)
is_uploaded_dataset = selected_dataset["id"].startswith("upload_") and selected_dataset["table_name"].startswith("uploaded_")

if st.session_state.auth_role == "admin":
    with st.expander("Admin Actions", expanded=False):
        if is_uploaded_dataset:
            st.warning("Deleting an uploaded dataset will remove its table, metadata, and history from Supabase.")
            confirm_delete = st.checkbox(
                "I understand this will permanently delete the selected uploaded dataset.",
                key=f"confirm_delete_{selected_dataset['id']}",
            )
            if st.button("Delete Selected Uploaded Dataset", use_container_width=False, disabled=not confirm_delete):
                try:
                    deleted = api_delete(f"/datasets/{selected_dataset['id']}")
                except requests.HTTPError as exc:
                    detail = ""
                    try:
                        detail = exc.response.json().get("detail", "")
                    except Exception:
                        detail = str(exc)
                    st.error(f"Delete failed: {detail}")
                except Exception as exc:
                    st.error(f"Delete failed: {exc}")
                else:
                    st.session_state.flash_message = f"Dataset deleted: {deleted.get('display_name', selected_dataset['display_name'])}"
                    st.session_state.last_interaction_id = None
                    st.session_state.last_result = None
                    if (st.session_state.get("last_upload_result") or {}).get("dataset_id") == selected_dataset["id"]:
                        st.session_state.last_upload_result = None
                    st.session_state.schema_loaded_dataset_id = None
                    st.session_state.history_loaded_dataset_id = None
                    fetch_datasets.clear()
                    fetch_dataset_schema.clear()
                    fetch_recent_history.clear()
                    fetch_interaction_detail.clear()
                    st.rerun()
        else:
            st.caption("Delete is available only for uploaded datasets.")

with st.expander("Upload New Dataset (CSV)", expanded=False):
    st.markdown(
        "<div class='compact-caption'>Upload a CSV to create a new dataset table in Supabase.</div>",
        unsafe_allow_html=True,
    )
    upload_name = st.text_input("Dataset Name", placeholder="Example: February Sales")
    upload_description = st.text_area("Dataset Description (optional)", height=70)
    upload_convert_dates = st.checkbox(
        "Convert detected date-like text columns to proper datetime",
        value=True,
        help="Recommended. If unchecked, likely date columns stay as text.",
    )
    upload_file = st.file_uploader("CSV File", type=["csv"], accept_multiple_files=False)
    if st.button("Upload and Publish", use_container_width=False):
        if not upload_name.strip():
            st.warning("Please provide a dataset name.")
        elif upload_file is None:
            st.warning("Please select a CSV file.")
        else:
            try:
                upload_result = upload_with_progress(
                    file_name=upload_file.name,
                    file_bytes=upload_file.getvalue(),
                    form_fields={
                        "display_name": upload_name.strip(),
                        "description": upload_description.strip(),
                        "convert_date_like_text": str(upload_convert_dates).lower(),
                    },
                )
            except requests.HTTPError as exc:
                detail = ""
                try:
                    detail = exc.response.json().get("detail", "")
                except Exception:
                    detail = str(exc)
                st.error(f"Upload failed: {detail}")
            except Exception as exc:
                st.error(f"Upload failed: {exc}")
            else:
                st.session_state.last_upload_result = upload_result
                fetch_datasets.clear()
                st.success(f"Dataset uploaded: {upload_result.get('display_name', upload_name)}")
                for warning in upload_result.get("warnings", []):
                    st.warning(warning)
                st.caption("Upload completed. Dataset list will refresh on next interaction.")

    if st.session_state.last_upload_result:
        up = st.session_state.last_upload_result
        st.caption(
            f"Last upload: {up.get('display_name')} | rows={up.get('row_count')} | columns={up.get('column_count')}"
        )
        if up.get("sample_rows"):
            st.markdown("**Uploaded sample rows**")
            st.dataframe(pd.DataFrame(up["sample_rows"]), use_container_width=True, height=220)
        if up.get("columns"):
            st.markdown("**Detected metadata**")
            st.dataframe(pd.DataFrame(up["columns"]), use_container_width=True, height=220)

active_schema: Dict[str, Any] | None = None
with st.expander("Schema and Sample Rows Preview", expanded=False):
    if st.button("Load Schema Preview", key=f"load_schema_{selected_dataset['id']}", use_container_width=False):
        st.session_state.schema_loaded_dataset_id = selected_dataset["id"]
    schema_loaded = st.session_state.schema_loaded_dataset_id == selected_dataset["id"]
    if not schema_loaded:
        st.caption("Click 'Load Schema Preview' to fetch columns and sample rows.")
    else:
        active_schema = fetch_dataset_schema(selected_dataset["id"])
    col_a, col_b = st.columns([1.1, 2.2], gap="large")
    if schema_loaded:
        with col_a:
            st.markdown("**Columns**")
            schema_df = pd.DataFrame(active_schema["columns"])
            edited_schema_df = st.data_editor(
                schema_df,
                use_container_width=True,
                height=420,
                disabled=["column_name", "data_type"],
                key=f"schema_editor_{selected_dataset['id']}",
            )
            if st.button("Save Descriptions", key=f"save_schema_{selected_dataset['id']}", use_container_width=False):
                try:
                    api_put_json(
                        f"/datasets/{selected_dataset['id']}/columns",
                        {
                            "columns": [
                                {
                                    "column_name": row["column_name"],
                                    "description": row.get("description", ""),
                                }
                                for row in edited_schema_df.to_dict(orient="records")
                            ]
                        },
                    )
                    fetch_dataset_schema.clear()
                    active_schema = fetch_dataset_schema(selected_dataset["id"])
                    st.success("Column descriptions saved.")
                except Exception as exc:
                    st.error(f"Could not save descriptions: {exc}")
        with col_b:
            st.markdown("**Sample rows**")
            st.dataframe(pd.DataFrame(active_schema["sample_rows"]), use_container_width=True, height=420)
            prepare_key = f"prepare_csv_{selected_dataset['id']}"
            if st.button("Prepare CSV Download", key=prepare_key, use_container_width=False):
                st.session_state[f"csv_ready_{selected_dataset['id']}"] = True

            if st.session_state.get(f"csv_ready_{selected_dataset['id']}", False):
                try:
                    csv_bytes = fetch_dataset_csv(selected_dataset["id"])
                except Exception as exc:
                    st.caption(f"Download unavailable right now: {exc}")
                else:
                    st.download_button(
                        "Download full dataset sample (CSV)",
                        data=csv_bytes,
                        file_name=f"{selected_dataset['id']}_sample.csv",
                        mime="text/csv",
                        use_container_width=False,
                    )

st.markdown("<div class='section-gap'></div>", unsafe_allow_html=True)
st.subheader("Ask a Question")
st.markdown("<div class='compact-caption'>Ask in natural language and choose output language.</div>", unsafe_allow_html=True)
st.caption("Privacy note: In TEST MODE, request IP is logged only for abuse protection (max 7 requests per 10 hours).")
if active_schema:
    suggested_questions = _generate_suggested_questions(active_schema)
    if suggested_questions:
        st.markdown("**Suggested questions**")
        suggestion_cols = st.columns(min(3, len(suggested_questions)))
        for idx, suggestion in enumerate(suggested_questions):
            with suggestion_cols[idx % len(suggestion_cols)]:
                if st.button(suggestion, key=f"suggest_{selected_dataset['id']}_{idx}", use_container_width=True):
                    st.session_state.question_input = suggestion
question = st.text_area(
    "Question",
    placeholder="What was last month sales by region?",
    label_visibility="collapsed",
    key="question_input",
)
word_count = len([w for w in question.strip().split() if w])
if word_count > QUESTION_WORD_LIMIT:
    st.warning(f"Question limit: maximum {QUESTION_WORD_LIMIT} words.")
controls_col1, controls_col2 = st.columns([1, 1.2], gap="medium")
with controls_col1:
    language = st.selectbox("Language", ["English", "Spanish", "Arabic", "French", "Hindi"], index=0)
with controls_col2:
    st.markdown("<div class='control-spacer'></div>", unsafe_allow_html=True)
    run_clicked = st.button("Run analysis", type="primary", use_container_width=True)
provider_col1, provider_col2 = st.columns([1, 1], gap="medium")
with provider_col1:
    provider_label = st.selectbox("Provider", list(PROVIDER_MODELS.keys()), index=0)
with provider_col2:
    default_model_index = 0
    if provider_label == "Groq" and "openai/gpt-oss-120b" in PROVIDER_MODELS[provider_label]:
        default_model_index = PROVIDER_MODELS[provider_label].index("openai/gpt-oss-120b")
    model_name = st.selectbox("Model", PROVIDER_MODELS[provider_label], index=default_model_index)
provider_value = provider_label.lower()

result_rendered_now = False
if run_clicked:
    if not question.strip():
        st.warning("Please type a question.")
    elif word_count > QUESTION_WORD_LIMIT:
        st.warning(f"Please shorten your question to {QUESTION_WORD_LIMIT} words or fewer.")
    else:
        status_placeholder = st.empty()
        answer_placeholder = st.empty()
        table_placeholder = st.empty()
        charts_placeholder = st.empty()
        sql_placeholder = st.empty()
        streamed_result = {
            "interaction_id": None,
            "dataset_id": selected_dataset["id"],
            "answer_text": "",
            "result_columns": [],
            "result_rows": [],
            "chart_specs": [],
            "trust": {"enforced_sql": ""},
            "verification": {},
        }
        try:
            for event in stream_api_post(
                "/ask/stream",
                {
                    "dataset_id": selected_dataset["id"],
                    "question": question,
                    "language": language,
                    "provider": provider_value,
                    "model": model_name,
                },
            ):
                event_type = event.get("type")
                if event_type == "status":
                    status_placeholder.info(event.get("message", "Working..."))
                elif event_type == "sql_complete":
                    streamed_result["trust"] = event.get("trust") or {"enforced_sql": event.get("sql", "")}
                    with sql_placeholder.container():
                        with st.expander("Trust panel", expanded=False):
                            st.code(event.get("sql", ""), language="sql")
                elif event_type == "table":
                    streamed_result["result_columns"] = event.get("columns", [])
                    streamed_result["result_rows"] = event.get("rows", [])
                    streamed_result["verification"] = event.get("verification", streamed_result["verification"])
                    with table_placeholder.container():
                        if streamed_result["result_rows"]:
                            st.markdown("**Result table**")
                            st.dataframe(pd.DataFrame(streamed_result["result_rows"]), use_container_width=True)
                        else:
                            st.info("No matching rows returned.")
                elif event_type == "charts":
                    streamed_result["chart_specs"] = event.get("specs", [])
                    with charts_placeholder.container():
                        if streamed_result["result_rows"]:
                            st.markdown("**Charts**")
                            chart_df = pd.DataFrame(streamed_result["result_rows"])
                            for idx, spec in enumerate(streamed_result["chart_specs"], start=1):
                                render_chart(chart_df, spec, idx)
                elif event_type == "answer_chunk":
                    streamed_result["answer_text"] += event.get("text", "")
                    with answer_placeholder.container():
                        st.subheader("Final Answer")
                        _render_answer_text(streamed_result["answer_text"], language)
                elif event_type == "complete":
                    streamed_result["interaction_id"] = event.get("interaction_id")
                    streamed_result["answer_text"] = event.get("answer", streamed_result["answer_text"])
                    streamed_result["result_columns"] = event.get("columns", streamed_result["result_columns"])
                    streamed_result["result_rows"] = event.get("rows", streamed_result["result_rows"])
                    streamed_result["chart_specs"] = event.get("charts", streamed_result["chart_specs"])
                    streamed_result["trust"] = event.get("trust") or {"enforced_sql": event.get("sql", streamed_result["trust"].get("enforced_sql", ""))}
                    streamed_result["verification"] = event.get("verification", streamed_result["verification"])
                    st.session_state.last_interaction_id = streamed_result["interaction_id"]
                    st.session_state.last_result = streamed_result
                    st.session_state.last_language = language
                    status_placeholder.empty()
                    answer_placeholder.empty()
                    table_placeholder.empty()
                    charts_placeholder.empty()
                    sql_placeholder.empty()
                    _render_result_view(streamed_result, language)
                    result_rendered_now = True
                elif event_type == "error":
                    status_placeholder.empty()
                    st.error(event.get("message", "Streaming request failed."))
                    break
        except requests.HTTPError as exc:
            status_code = exc.response.status_code if exc.response is not None else None
            if status_code == 429:
                st.markdown(
                    "<div class='friendly-error'>"
                    "You have reached the temporary request limit. "
                    "Please wait a little and try again."
                    "</div>",
                    unsafe_allow_html=True,
                )
            else:
                st.error(f"Request failed: {exc}")
        except Exception as exc:
            st.error(f"Request failed: {exc}")

if st.session_state.last_result and not result_rendered_now:
    _render_result_view(st.session_state.last_result, st.session_state.last_language)

if st.session_state.last_result:
    with st.expander("Feedback", expanded=False):
        st.markdown("<div class='small-note'>Rate this result and optionally add context.</div>", unsafe_allow_html=True)
        feedback_reason = st.text_area("Reason (optional)", max_chars=300, height=70, key="feedback_reason")
        fb_col1, fb_col2 = st.columns(2)
        with fb_col1:
            if st.button("Thumbs Up", use_container_width=True):
                if not st.session_state.last_interaction_id:
                    st.warning("Run an analysis first.")
                else:
                    try:
                        api_post(
                            "/feedback",
                            {
                                "interaction_id": st.session_state.last_interaction_id,
                                "rating": "up",
                                "reason": feedback_reason,
                            },
                        )
                        st.success("Feedback saved")
                    except Exception as exc:
                        st.error(f"Could not save feedback: {exc}")
        with fb_col2:
            if st.button("Thumbs Down", use_container_width=True):
                if not st.session_state.last_interaction_id:
                    st.warning("Run an analysis first.")
                else:
                    try:
                        api_post(
                            "/feedback",
                            {
                                "interaction_id": st.session_state.last_interaction_id,
                                "rating": "down",
                                "reason": feedback_reason,
                            },
                        )
                        st.success("Feedback saved")
                    except Exception as exc:
                        st.error(f"Could not save feedback: {exc}")

with st.expander("Recent History", expanded=False):
    if st.button("Load Recent History", key=f"load_history_{selected_dataset['id']}", use_container_width=False):
        st.session_state.history_loaded_dataset_id = selected_dataset["id"]
    history_loaded = st.session_state.history_loaded_dataset_id == selected_dataset["id"]
    if not history_loaded:
        st.caption("Click 'Load Recent History' to fetch records.")
    else:
        try:
            history = fetch_recent_history(selected_dataset["id"], HISTORY_LIMIT)
        except Exception as exc:
            st.error(f"Could not load history: {exc}")
        else:
            if history:
                for item in history:
                    with st.container():
                        st.markdown(f"**{item['user_question']}**")
                        feedback_label = item.get("feedback_rating") or "unrated"
                        st.caption(
                            f"{item.get('created_at', '')} | rows={item.get('result_row_count', 0)} | feedback={feedback_label}"
                        )
                        history_col1, history_col2 = st.columns(2)
                        with history_col1:
                            if st.button("Retrieve", key=f"retrieve_{item['id']}", use_container_width=True):
                                try:
                                    detail = fetch_interaction_detail(item["id"])
                                    st.session_state.last_interaction_id = detail["interaction_id"]
                                    st.session_state.last_result = detail
                                    st.session_state.last_language = language
                                except Exception as exc:
                                    st.error(f"Could not retrieve history item: {exc}")
                        with history_col2:
                            if st.button("Refresh", key=f"refresh_{item['id']}", use_container_width=True):
                                try:
                                    refreshed = api_post(
                                        "/ask",
                                        {
                                            "dataset_id": selected_dataset["id"],
                                            "question": item["user_question"],
                                            "language": language,
                                            "provider": provider_value,
                                            "model": model_name,
                                        },
                                    )
                                    st.session_state.last_interaction_id = refreshed["interaction_id"]
                                    st.session_state.last_result = refreshed
                                    st.session_state.last_language = language
                                except Exception as exc:
                                    st.error(f"Could not refresh history item: {exc}")
                        st.divider()
            else:
                st.caption("No history yet for this dataset.")
