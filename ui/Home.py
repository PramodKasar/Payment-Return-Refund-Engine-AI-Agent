import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import streamlit as st  # noqa: E402

from ui import api_client, components, theme  # noqa: E402

theme.setup("Home", "💸")
status = components.sidebar_status()
h, llm = status["health"], status["llm"]

live = bool(llm["ok"] and (llm["data"] or {}).get("backend", "scripted") != "scripted")
provider = components.PROVIDER_LABELS.get((llm["data"] or {}).get("backend", "scripted"), "AI")
theme.hero("Payment Return & Refund Engine",
           "An LLM agent talks to customers and proposes decisions. Code-level guardrails and a double-entry payment engine enforce every rule, "
           "so no prompt can talk its way into a refund. Built on the real Olist Brazilian e-commerce dataset.",
           theme.pills([f"{provider} tool-use agent" if live else "Offline model (no API key)", "Policy-cited decisions", "Idempotent payments", "Double-entry ledger", "Audit trail"], "accent"))

if not h["ok"]:
    st.error(f"Backend unavailable: {h['error']}")
    st.code("make data && make api", language="bash")
    st.stop()

m = api_client.metrics()
d = h["data"]
c = st.columns(4)
theme.kpi(c[0], "Orders loaded", f"{d['orders']:,}", "delivered Olist orders", "accent")
theme.kpi(c[1], "Total refunded", components.format_brl(m.data["total_refunded_minor"]) if m.ok else "—", "settled via payment engine", "good")
theme.kpi(c[2], "Open escalations", m.data["open_escalations"] if m.ok else "—", "waiting for a human", "warn")
theme.kpi(c[3], "Ledger", "Balanced" if d["ledger_ok"] else "IMBALANCED", "debits = credits", "good" if d["ledger_ok"] else "bad")

if d["data_source"] != "olist":
    st.warning("Running on **synthetic Olist-schema data**. Run `make data` with the real CSVs in `data/raw/` to use the real dataset.")

st.markdown("### How a request flows")
st.markdown("""<div class="flow">
<div><b>1 · Verify</b><br><span class="muted">Order ID + email. Nothing is revealed until both match; repeated failures lock the session.</span></div>
<div><b>2 · Understand</b><br><span class="muted">The model collects the reason, condition and items using tools, never free-form money decisions.</span></div>
<div><b>3 · Check</b><br><span class="muted">Eligibility, risk rules and prompt-injection scan run in code. Every outcome cites a §clause.</span></div>
<div><b>4 · Settle</b><br><span class="muted">Idempotent refund, retries with backoff, signed webhooks, reconciliation, full audit log.</span></div>
</div>""", unsafe_allow_html=True)

st.markdown("### Explore")
a, b, c2 = st.columns(3)
with a:
    st.page_link("pages/1_Customer_Chat.py", label="Customer Chat", icon="💬")
    st.caption("Talk to the agent. Try real orders and attack prompts.")
    st.page_link("pages/2_Admin_Review_Queue.py", label="Admin Review Queue", icon="🛡️")
    st.caption("Approve or reject escalations with AI case briefs.")
with b:
    st.page_link("pages/3_Payments_Dashboard.py", label="Payments Dashboard", icon="📊")
    st.caption("Refund states, ledger, dead letters, chargebacks.")
    st.page_link("pages/4_Eval_Results.py", label="Eval Results", icon="🧪")
    st.caption("Accuracy per category and safety pass rate.")
with c2:
    st.page_link("pages/5_Data_Explorer.py", label="Data Explorer", icon="🔎")
    st.caption("Olist analytics, order explorer, review intelligence.")

st.markdown("### AI connection")
l = llm["data"] or {}
x, y = st.columns([3, 1])
with x:
    if live:
        st.success(f"{provider} is active · model `{l.get('model')}` drives the agent, case briefs and review intelligence.")
    else:
        st.info("No LLM key configured, so the deterministic offline model is used. Add `GEMINI_API_KEY` (free) or another provider key to `.env`, set `LLM_BACKEND`, and restart the API.")
with y:
    if st.button("Test AI connection", width="stretch"):
        with st.spinner("Calling the model…"):
            r = api_client.llm_test()
        if r.ok and r.data.get("ok"):
            st.success(f"OK · {r.data['latency_ms']} ms")
        else:
            st.warning((r.data or {}).get("error") or r.error)
