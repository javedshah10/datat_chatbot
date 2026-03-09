from __future__ import annotations

import os
import logging
from typing import Any, Dict

import pandas as pd
native_pd = pd
import plotly.express as px
import requests
import streamlit as st

st.set_page_config(layout="wide", page_title="Data Chatbot MVP")
logger = logging.getLogger(__name__)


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

[data-testid="stCaptionContainer"] p {
    color: #c9d3dd !important;
}

[data-testid="stExpander"] p {
    color: #d2dbe4;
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


def api_post_file(path: str, file_name: str, file_bytes: bytes, form_fields: Dict[str, Any]) -> Any:
    files = {"file": (file_name, file_bytes, "text/csv")}
    resp = requests.post(f"{BACKEND_URL}{path}", files=files, data=form_fields, timeout=180)
    resp.raise_for_status()
    return resp.json()


def api_get_bytes(path: str, params: Dict[str, Any] | None = None) -> bytes:
    resp = requests.get(f"{BACKEND_URL}{path}", params=params, timeout=120)
    resp.raise_for_status()
    return resp.content


@st.cache_data(show_spinner=False, ttl=300)
def fetch_dataset_csv(dataset_id: str) -> bytes:
    return api_get_bytes(f"/datasets/{dataset_id}/download")


@st.cache_data(show_spinner=False, ttl=120)
def fetch_datasets() -> Any:
    return api_get("/datasets")


@st.cache_data(show_spinner=False, ttl=120)
def fetch_dataset_schema(dataset_id: str) -> Any:
    return api_get(f"/datasets/{dataset_id}/schema")


@st.cache_data(show_spinner=False, ttl=60)
def fetch_recent_history(dataset_id: str, limit: int) -> Any:
    return api_get("/history", params={"dataset_id": dataset_id, "limit": limit})


def render_chart(df: pd.DataFrame, spec: Dict[str, Any], idx: int) -> None:
    ctype = spec.get("chart_type")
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
        st.plotly_chart(fig, use_container_width=True)
    elif ctype == "bar" and x and y and x in df.columns and y in df.columns:
        region_col = None
        for c in df.columns:
            lc = str(c).lower()
            if c in (x, y):
                continue
            if lc in {"region", "destination_region", "distribute_area", "area", "zone", "country"}:
                region_col = c
                break
            if "region" in lc or "area" in lc:
                region_col = c
                break

        use_grouped_by_region = False
        if region_col:
            uniq_by_x = df.groupby(x, dropna=False)[region_col].nunique(dropna=False)
            use_grouped_by_region = bool((uniq_by_x > 1).any())

        labels_enabled = True
        warning_reason = None

        if use_grouped_by_region:
            bar_df = df[[x, region_col, y]].copy()
            numeric_y = pd.to_numeric(bar_df[y], errors="coerce")
            if numeric_y.isna().any():
                labels_enabled = False
                warning_reason = f"non-numeric values found in '{y}'"
            bar_df = bar_df.loc[numeric_y.notna()].copy()
            bar_df[y] = numeric_y.loc[numeric_y.notna()]
            bar_df = bar_df.groupby([x, region_col], as_index=False)[y].sum()
            if bar_df.empty:
                st.caption(f"Skipped invalid bar chart spec: y='{y}' is not numeric")
                logger.warning("Skipped bar chart '%s': y column '%s' has no numeric values.", title, y)
                return

            if labels_enabled:
                label_values = bar_df[y].astype(float)
                y_values = bar_df[y].astype(float)
                nonzero_mask = y_values.abs() > 0
                ratio_issue = bool(
                    (nonzero_mask & ((label_values.abs() / y_values.abs()) > 10)).any()
                )
                mismatch_issue = bool((label_values != y_values).any())
                if mismatch_issue or ratio_issue:
                    labels_enabled = False
                    warning_reason = "label/y mismatch detected"

            fig = px.bar(
                _to_plotly_df(bar_df),
                x=x,
                y=y,
                color=region_col,
                barmode="group",
                title=title,
                color_discrete_sequence=px.colors.qualitative.T10,
            )
            fig.update_traces(hovertemplate=f"{x}: %{{x}}<br>{region_col}: %{{fullData.name}}<br>{y}: %{{y}}<extra></extra>")
        else:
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
                ratio_issue = bool(
                    (nonzero_mask & ((label_values.abs() / y_values.abs()) > 10)).any()
                )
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
        st.plotly_chart(fig, use_container_width=True)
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
        st.plotly_chart(fig, use_container_width=True)
    elif ctype == "table":
        st.subheader(title)
        st.dataframe(df, use_container_width=True)
    else:
        st.caption(f"Skipped invalid chart spec: {spec}")


try:
    datasets = fetch_datasets()
except Exception as exc:
    st.error(f"Backend unavailable: {exc}")
    st.stop()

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

st.subheader("Choose Dataset")
st.markdown("<div class='compact-caption'>Choose one preloaded Supabase dataset.</div>", unsafe_allow_html=True)
dataset_map = {d["display_name"]: d for d in datasets}
selection = st.selectbox("Dataset", options=list(dataset_map.keys()), label_visibility="collapsed")
selected_dataset = dataset_map[selection]

with st.expander("Upload New Dataset (CSV)", expanded=False):
    st.markdown(
        "<div class='compact-caption'>Upload a CSV to create a new dataset table in Supabase.</div>",
        unsafe_allow_html=True,
    )
    upload_name = st.text_input("Dataset Name", placeholder="Example: February Sales")
    upload_description = st.text_area("Dataset Description (optional)", height=70)
    upload_file = st.file_uploader("CSV File", type=["csv"], accept_multiple_files=False)
    if st.button("Upload and Publish", use_container_width=False):
        if not upload_name.strip():
            st.warning("Please provide a dataset name.")
        elif upload_file is None:
            st.warning("Please select a CSV file.")
        else:
            try:
                upload_result = api_post_file(
                    "/datasets/upload",
                    file_name=upload_file.name,
                    file_bytes=upload_file.getvalue(),
                    form_fields={
                        "display_name": upload_name.strip(),
                        "description": upload_description.strip(),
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

with st.expander("Schema and Sample Rows Preview", expanded=False):
    if st.button("Load Schema Preview", key=f"load_schema_{selected_dataset['id']}", use_container_width=False):
        st.session_state.schema_loaded_dataset_id = selected_dataset["id"]
    schema_loaded = st.session_state.schema_loaded_dataset_id == selected_dataset["id"]
    if not schema_loaded:
        st.caption("Click 'Load Schema Preview' to fetch columns and sample rows.")
    else:
        schema = fetch_dataset_schema(selected_dataset["id"])
    col_a, col_b = st.columns([1.1, 2.2], gap="large")
    if schema_loaded:
        with col_a:
            st.markdown("**Columns**")
            st.dataframe(pd.DataFrame(schema["columns"]), use_container_width=True, height=420)
        with col_b:
            st.markdown("**Sample rows**")
            st.dataframe(pd.DataFrame(schema["sample_rows"]), use_container_width=True, height=420)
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
question = st.text_area(
    "Question",
    placeholder="What was last month sales by region?",
    label_visibility="collapsed",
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

if run_clicked:
    if not question.strip():
        st.warning("Please type a question.")
    elif word_count > QUESTION_WORD_LIMIT:
        st.warning(f"Please shorten your question to {QUESTION_WORD_LIMIT} words or fewer.")
    else:
        with st.spinner("Running analysis..."):
            try:
                result = api_post(
                    "/ask",
                    {
                        "dataset_id": selected_dataset["id"],
                        "question": question,
                        "language": language,
                    },
                )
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
            else:
                st.session_state.last_interaction_id = result["interaction_id"]
                st.session_state.last_result = result
                st.session_state.last_language = language

if st.session_state.last_result:
    result = st.session_state.last_result
    st.subheader("Final Answer")
    if st.session_state.last_language == "Arabic":
        st.markdown(
            f"<div class='answer-rtl'>{result['answer_text']}</div>",
            unsafe_allow_html=True,
        )
    else:
        st.write(result["answer_text"])

    if result["result_rows"]:
        df = pd.DataFrame(result["result_rows"])
        st.markdown("**Result table**")
        st.dataframe(df, use_container_width=True)

        st.markdown("**Charts**")
        for idx, spec in enumerate(result["chart_specs"], start=1):
            render_chart(df, spec, idx)
    else:
        st.info("No matching rows returned.")

    with st.expander("Trust panel", expanded=False):
        trust = result["trust"]
        st.code(trust.get("enforced_sql", ""), language="sql")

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
                history_df = pd.DataFrame(history)
                if "id" in history_df.columns:
                    history_df = history_df.drop(columns=["id"])
                if "dataset_id" in history_df.columns:
                    history_df["display_name"] = selected_dataset["display_name"]
                    history_df = history_df.drop(columns=["dataset_id"])
                st.dataframe(history_df, use_container_width=True)
            else:
                st.caption("No history yet for this dataset.")
