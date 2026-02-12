from __future__ import annotations

import os
from typing import Any, Dict, List

import pandas as pd
import plotly.express as px
import streamlit as st
import requests

BACKEND_URL = st.secrets.get("BACKEND_URL", os.getenv("BACKEND_URL", "http://localhost:8000"))
HISTORY_LIMIT = int(st.secrets.get("HISTORY_LIMIT", os.getenv("HISTORY_LIMIT", "10")))

st.set_page_config(page_title="Data Chatbot MVP", layout="wide")

st.title("Data Chatbot MVP")
st.warning("TEST MODE: Uploads are disabled. Using Supabase sample datasets.")
st.info("Using Supabase sample datasets")


def api_get(path: str, params: Dict[str, Any] | None = None) -> Any:
    resp = requests.get(f"{BACKEND_URL}{path}", params=params, timeout=45)
    resp.raise_for_status()
    return resp.json()


def api_post(path: str, payload: Dict[str, Any]) -> Any:
    resp = requests.post(f"{BACKEND_URL}{path}", json=payload, timeout=90)
    resp.raise_for_status()
    return resp.json()


def render_chart(df: pd.DataFrame, spec: Dict[str, Any], idx: int) -> None:
    ctype = spec.get("chart_type")
    title = spec.get("title") or f"Chart {idx}"
    x = spec.get("x")
    y = spec.get("y")

    if ctype == "line" and x and y and x in df.columns and y in df.columns:
        fig = px.line(df, x=x, y=y, title=title)
        st.plotly_chart(fig, use_container_width=True)
    elif ctype == "bar" and x and y and x in df.columns and y in df.columns:
        fig = px.bar(df, x=x, y=y, title=title)
        st.plotly_chart(fig, use_container_width=True)
    elif ctype == "pie" and x and y and x in df.columns and y in df.columns:
        fig = px.pie(df, names=x, values=y, title=title)
        st.plotly_chart(fig, use_container_width=True)
    elif ctype == "table":
        st.subheader(title)
        st.dataframe(df, use_container_width=True)
    else:
        st.caption(f"Skipped invalid chart spec: {spec}")


try:
    datasets = api_get("/datasets")
except Exception as exc:
    st.error(f"Backend unavailable: {exc}")
    st.stop()

if not datasets:
    st.error("No datasets found. Seed Supabase datasets metadata first.")
    st.stop()

dataset_map = {d["display_name"]: d for d in datasets}
selection = st.selectbox("Step 1: Choose dataset", options=list(dataset_map.keys()))
selected_dataset = dataset_map[selection]

schema = api_get(f"/datasets/{selected_dataset['id']}/schema")

st.subheader("Step 2: Schema preview")
col_a, col_b = st.columns(2)
with col_a:
    st.markdown("**Columns**")
    st.dataframe(pd.DataFrame(schema["columns"]), use_container_width=True)
with col_b:
    st.markdown("**Sample rows**")
    st.dataframe(pd.DataFrame(schema["sample_rows"]), use_container_width=True)

st.subheader("Step 3: Ask question")
question = st.text_area("Question", placeholder="What was last month sales by region?")
language = st.selectbox("Language", ["English", "Spanish", "Arabic", "French", "Hindi"], index=0)

if "last_interaction_id" not in st.session_state:
    st.session_state.last_interaction_id = None

if st.button("Run analysis", type="primary"):
    if not question.strip():
        st.warning("Please type a question.")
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
            except Exception as exc:
                st.error(f"Request failed: {exc}")
            else:
                st.session_state.last_interaction_id = result["interaction_id"]
                st.markdown("### Final answer")
                st.write(result["answer_text"])

                if result["result_rows"]:
                    df = pd.DataFrame(result["result_rows"])
                    st.markdown("### Result table")
                    st.dataframe(df, use_container_width=True)

                    st.markdown("### Charts")
                    for idx, spec in enumerate(result["chart_specs"], start=1):
                        render_chart(df, spec, idx)
                else:
                    st.info("No matching rows returned.")

                with st.expander("Trust panel", expanded=False):
                    trust = result["trust"]
                    st.code(trust.get("enforced_sql", ""), language="sql")
                    st.caption(f"Original SQL: {trust.get('groq_sql', '')}")
                    st.caption(f"Enforcement: {trust.get('contract', '20x5 SELECT-only contract')}.")
                    st.caption(f"Notes: {trust.get('enforcement_note', '')}")
                    st.caption(f"Rows: {result['result_row_count']} | Cols: {result['result_col_count']}")

st.markdown("### Feedback")
feedback_reason = st.text_input("Reason (optional)", max_chars=300)
fb_col1, fb_col2 = st.columns(2)

with fb_col1:
    if st.button("Thumbs Up"):
        if not st.session_state.last_interaction_id:
            st.warning("Run an analysis first.")
        else:
            api_post(
                "/feedback",
                {
                    "interaction_id": st.session_state.last_interaction_id,
                    "rating": "up",
                    "reason": feedback_reason,
                },
            )
            st.success("Feedback saved")

with fb_col2:
    if st.button("Thumbs Down"):
        if not st.session_state.last_interaction_id:
            st.warning("Run an analysis first.")
        else:
            api_post(
                "/feedback",
                {
                    "interaction_id": st.session_state.last_interaction_id,
                    "rating": "down",
                    "reason": feedback_reason,
                },
            )
            st.success("Feedback saved")

st.markdown("### Recent history")
try:
    history = api_get("/history", params={"dataset_id": selected_dataset["id"], "limit": HISTORY_LIMIT})
except Exception as exc:
    st.error(f"Could not load history: {exc}")
else:
    if history:
        st.dataframe(pd.DataFrame(history), use_container_width=True)
    else:
        st.caption("No history yet for this dataset.")
