import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import pandas as pd  # noqa: E402
import plotly.express as px  # noqa: E402
import streamlit as st  # noqa: E402

from ui import api_client, components, theme  # noqa: E402

theme.setup("Payments Dashboard", "📊")
components.sidebar_status()
theme.hero("Payments Dashboard", "Refunds move only through the payment engine: idempotent, retried with backoff, confirmed by signed webhooks and reconciled against the gateway.")


@st.cache_data(ttl=5, show_spinner=False)
def _metrics():
    r = api_client.metrics()
    return {"ok": r.ok, "data": r.data, "error": r.error}


if st.button("🔄 Process refund queue now"):
    r = api_client.run_worker()
    st.cache_data.clear()
    st.toast("Worker ran" if r.ok else r.error)
m = _metrics()
if not m["ok"]:
    st.error(m["error"])
    st.stop()
d = m["data"]
c = st.columns(4)
theme.kpi(c[0], "Total refunded", components.format_brl(d["total_refunded_minor"]), "succeeded refunds", "good")
theme.kpi(c[1], "Success rate", "—" if d["success_rate_pct"] is None else f"{d['success_rate_pct']}%", "of settled refunds")
theme.kpi(c[2], "Failures", d["failures"], "terminal failed", "bad" if d["failures"] else None)
theme.kpi(c[3], "Open escalations", d["open_escalations"], "human review", "warn" if d["open_escalations"] else None)
st.write("")

left, right = st.columns([1, 1])
with left:
    states = pd.DataFrame({"state": list(d["refunds_by_state"]), "count": list(d["refunds_by_state"].values())})
    if states["count"].sum() == 0:
        st.info("No refunds yet. Approve one in the Customer Chat and it will appear here.")
    else:
        fig = px.pie(states[states["count"] > 0], names="state", values="count", hole=0.55, title="Refunds by state",
                     color="state", color_discrete_map={"SUCCEEDED": theme.GOOD, "PENDING": theme.INFO, "PROCESSING": theme.ACCENT, "FAILED": theme.BAD, "REVERSED": theme.WARN})
        st.plotly_chart(theme.style_fig(fig), width="stretch")
with right:
    st.markdown("#### Ledger invariant")
    components.ledger_status(d["ledger"])
    lr = d.get("last_reconciliation")
    st.caption("Last reconciliation: " + (f"run {lr['run_id']} at {lr['ts'][:19]} · {lr['mismatches']} mismatches" if lr else "never"))
    if st.button("Run reconciliation"):
        r = api_client.reconcile()
        st.cache_data.clear()
        if r.ok:
            (st.success if r.data["mismatch_count"] == 0 else st.warning)(f"Run {r.data['run_id']}: checked {r.data['checked']} refunds, {r.data['mismatch_count']} mismatches")
        else:
            components.error_box(r)

t1, t2, t3, t4 = st.tabs(["💳 Refunds", "☠️ Dead-letter queue", "⚖️ Mismatches", "⚡ Chargeback simulator"])
rf = api_client.refunds(100)
with t1:
    if rf.ok and rf.data:
        df = pd.DataFrame(rf.data)
        df["amount"] = df["amount_minor"].map(components.format_brl)
        df["order_id"] = df["order_id"].str[:12] + "…"
        st.dataframe(df[["id", "order_id", "amount", "state", "attempts", "dead_lettered", "created_at", "note"]], hide_index=True, width="stretch")
    else:
        st.caption("No refunds yet." if rf.ok else rf.error)
with t2:
    if d["dead_letters"]:
        st.dataframe(pd.DataFrame(d["dead_letters"]), hide_index=True, width="stretch")
    else:
        st.caption("Empty. No refunds are waiting for manual payment review.")
with t3:
    if d["recent_mismatches"]:
        st.dataframe(pd.DataFrame(d["recent_mismatches"]), hide_index=True, width="stretch")
    else:
        st.caption("No reconciliation mismatches.")
with t4:
    st.caption("Simulate the card network clawing back money. The engine blocks further refunds, cancels unsent ones, records the loss once and flags refund-then-chargeback for review.")
    orders = sorted({r["order_id"]: r for r in (rf.data if rf.ok and rf.data else [])}.items())
    if not orders:
        st.info("Create a refund first, then simulate a chargeback on it.")
    else:
        labels = {oid: f"{oid[:12]}… · {components.format_brl(r['amount_minor'])}" for oid, r in orders}
        oid = st.selectbox("Order", list(labels), format_func=labels.get)
        amt = st.number_input("Chargeback amount (centavos)", min_value=1, value=int(dict(orders)[oid]["amount_minor"]), step=100)
        if st.button("Simulate chargeback", type="primary"):
            r = api_client.simulate_chargeback(oid, amt)
            st.cache_data.clear()
            st.json(r.data) if r.ok else components.error_box(r)
