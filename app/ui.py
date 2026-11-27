import requests
import streamlit as st

API_BASE = "http://localhost:8000"
WS_URL = "ws://localhost:8000/ws"

st.set_page_config(
    page_title="Finosauras Concall Intelligence",
    page_icon="🦕",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown("""
<style>
#MainMenu {visibility: hidden;}
header [data-testid="stToolbar"] {visibility: hidden;}
header [data-testid="stDecoration"] {visibility: hidden;}
footer {visibility: hidden;}
</style>
""", unsafe_allow_html=True)


def _get(endpoint: str):
    try:
        r = requests.get(f"{API_BASE}{endpoint}", timeout=5)
        r.raise_for_status()
        return r.json()
    except Exception:
        return None


with st.sidebar:
    st.title("🦕 Finosauras")
    st.caption("Concall Intelligence")
    st.divider()

    st.subheader("Processing Feed")
    jobs = _get("/jobs") or []
    if jobs:
        for job in jobs[-4:][::-1]:
            j_status = job.get("status", "")
            j_comp = job.get("company", "Filing")
            if j_status == "processing":
                st.warning(f"⏳ **{j_comp}**: {job.get('message', 'Processing...')}")
            elif j_status == "completed":
                st.success(f"✅ **{j_comp}**: {job.get('message', 'Done')}")
            elif j_status == "failed":
                st.error(f"❌ **{j_comp}**: {job.get('error', 'Failed')[:80]}")
    else:
        st.caption("No recent processing jobs")

    st.divider()
    if st.button("🔄 Refresh"):
        st.rerun()

    st.caption(f"WebSocket: `{WS_URL}`")


st.title("🦕 Finosauras — Concall Intelligence")
st.caption("Real-time pipeline: Ingest → Extract → Summarize → Serve & Stream")

data = _get("/summaries")

if not data or data.get("total", 0) == 0:
    st.warning("No summaries available. Verify that the pipeline service is running.")
    st.stop()

summaries = data["summaries"]


def _format_label(s):
    quarter = f" ({s['quarter']})" if s.get("quarter") else ""
    source = f" [{s.get('source', '')}]" if s.get("source") else ""
    return f"{s.get('company', 'Unknown')}{quarter}{source}"


company_options = {_format_label(s): s["filing_id"] for s in summaries}
selected_label = st.selectbox("Select filing", list(company_options.keys()))
selected_id = company_options[selected_label]

tab_summary, tab_json, tab_md = st.tabs(["Summary", "JSON", "Markdown"])

full = _get(f"/summaries/{selected_id}")
if not full:
    st.error("Could not load summary details.")
    st.stop()

with tab_summary:
    col1, col2, col3 = st.columns(3)
    col1.metric("Company", full.get("company", "—"))
    col2.metric("Quarter", full.get("quarter", "—") or "Latest")
    col3.metric("Source", full.get("source", "—"))

    if full.get("source_url"):
        st.markdown(f"[Original Document]({full['source_url']})")

    st.divider()

    st.subheader("TL;DR")
    for point in full.get("tldr", []):
        st.markdown(f"- {point}")

    if full.get("management_commentary"):
        st.subheader("Management Commentary")
        for point in full.get("management_commentary", []):
            st.markdown(f"- {point}")

    if full.get("guidance"):
        st.subheader("Guidance & Outlook")
        for point in full.get("guidance", []):
            st.markdown(f"- {point}")

    metrics = full.get("key_metrics", [])
    if metrics:
        metrics_data = [
            {"Metric": m.get("metric", ""), "Value": m.get("value", ""), "Context": m.get("context", "")}
            for m in metrics if m.get("metric") and m.get("metric") != "N/A"
        ]
        if metrics_data:
            st.subheader("Key Metrics")
            st.table(metrics_data)

    segments = full.get("segment_performance", [])
    if segments:
        valid_segments = [s for s in segments if s.get("segment") and s.get("segment") != "N/A"]
        if valid_segments:
            st.subheader("Segment Performance")
            for seg in valid_segments:
                with st.expander(seg["segment"]):
                    st.write(seg.get("notes", ""))

    qa_list = full.get("notable_qa", [])
    if qa_list:
        valid_qa = [q for q in qa_list if q.get("question") and q.get("question") != "N/A"]
        if valid_qa:
            st.subheader("Notable Q&A")
            for qa in valid_qa:
                asked_by = qa.get("asked_by", "Analyst") or "Analyst"
                with st.expander(f"Q ({asked_by}): {qa['question'][:80]}…"):
                    st.markdown(f"**Q ({asked_by}):** {qa['question']}")
                    st.markdown(f"**A:** {qa.get('answer', '')}")

    risks = full.get("risks", [])
    if risks:
        valid_risks = [r for r in risks if r and r != "N/A"]
        if valid_risks:
            st.subheader("Risks & Concerns")
            for risk in valid_risks:
                st.markdown(f"- {risk}")

with tab_json:
    st.json(full)

with tab_md:
    md_data = _get(f"/summaries/{selected_id}/markdown")
    if md_data:
        st.markdown(md_data["markdown"])

st.divider()
with st.expander("Trigger Filing Manually"):
    with st.form("manual_trigger"):
        nse_sym = st.text_input("NSE Symbol", placeholder="INFY")
        bse_code_in = st.text_input("BSE Code", placeholder="500209")
        pdf_url_in = st.text_input("PDF URL", placeholder="https://www.bseindia.com/...")
        submitted = st.form_submit_button("Process")
        if submitted and pdf_url_in:
            resp = requests.post(
                f"{API_BASE}/process",
                params={"nse_symbol": nse_sym, "bse_code": bse_code_in, "pdf_url": pdf_url_in.strip()},
                timeout=10,
            )
            if resp.ok:
                st.success(f"Processing started: {resp.json().get('filing_id')}")
            else:
                st.error(f"Error: {resp.text}")
