import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

from ui import api_client, components, theme  # noqa: E402

theme.setup("Admin Review Queue", "🛡️")
components.sidebar_status()
theme.hero("Admin Review Queue", "High-value, repeat-returner and payment-failure cases wait here for a human. Approving or rejecting needs a note and a confirmation, and is idempotent.")

tab_q, tab_h, tab_a = st.tabs(["📥 Open queue", "🗂️ Resolved", "🧾 Audit trail"])

with tab_q:
    res = api_client.escalations("open")
    if not res.ok:
        components.error_box(res)
    else:
        cases = res.data
        c = st.columns(3)
        theme.kpi(c[0], "Open cases", len(cases), "need a decision", "warn" if cases else "good")
        theme.kpi(c[1], "Value at stake", components.format_brl(sum(x["amount_minor"] for x in cases)), "if all approved")
        theme.kpi(c[2], "Oldest", (min(x["created_at"] for x in cases)[:16].replace("T", " ") if cases else "—"), "simulated clock")
        st.write("")
        if not cases:
            st.success("Nothing waiting for review. 🎉")
        else:
            df = pd.DataFrame([{"id": x["id"], "kind": x["kind"], "order": x["order_id"][:10] + "…", "amount": components.format_brl(x["amount_minor"]),
                                "clauses": " ".join(x["clause_ids"]), "flags": ", ".join(f["flag"] for f in x["risk_flags"]), "created": x["created_at"][:16]} for x in cases])
            event = st.dataframe(df, width="stretch", hide_index=True, on_select="rerun", selection_mode="single-row")
            rows = event.selection.rows if event is not None and hasattr(event, "selection") else []
            case = cases[rows[0]] if rows else cases[0]
            st.markdown(f"### Case #{case['id']} · {case['kind'].replace('_', ' ')}")
            left, right = st.columns(2)
            with left:
                o = case.get("order")
                if o:
                    theme.panel("Order", f'<div class="muted">Delivered {theme.esc(o["delivered_on"])} · paid <b>{components.format_brl(o["paid_minor"])}</b></div>')
                    st.dataframe(components.money_table(o["items"], ["price_minor"]), hide_index=True, width="stretch")
                r = case.get("return")
                if r:
                    st.markdown(f"Return **#{r['id']}** {theme.pill(r['state'])} reason: `{r['reason']}` · condition: `{r['condition']}`", unsafe_allow_html=True)
                    if r.get("description"):
                        st.caption(f"Customer description: “{r['description']}”")
            with right:
                flags = case["risk_flags"] or []
                st.markdown("**Risk flags**")
                st.markdown("".join(theme.pill(f"{f['flag']} · {f['severity']}", "bad" if f["severity"] in ("high", "critical") else "warn") for f in flags) or theme.pill("none", "good"),
                            unsafe_allow_html=True)
                st.markdown("**Policy clauses** " + theme.pills(case["clause_ids"], "accent"), unsafe_allow_html=True)
                st.markdown("**Agent reasoning**")
                st.info(case["reasoning"] or "—")
            bkey = f"brief-{case['id']}"
            if st.button("✨ Generate AI case brief", key=f"bb-{case['id']}"):
                with st.spinner("Summarising the case…"):
                    b = api_client.case_brief(case["id"])
                st.session_state[bkey] = b.data if b.ok else {"source": "error", "text": b.error}
            if st.session_state.get(bkey):
                b = st.session_state[bkey]
                with st.container(border=True):
                    st.markdown(theme.pill(components.PROVIDER_LABELS.get(b.get("provider"), "AI") if b["source"] == "llm" else "Offline summary", "accent" if b["source"] == "llm" else "warn") + theme.pill("advisory only", "muted"), unsafe_allow_html=True)
                    st.markdown(b["text"])
                    if b.get("note"):
                        st.caption(b["note"])
            if case["kind"] != "agent":
                st.caption("Payment-failure and chargeback cases are acknowledged here; money is never moved from this screen for them.")
            with st.form(f"resolve-{case['id']}"):
                note = st.text_area("Resolution note (required)", max_chars=1000)
                reviewer = st.text_input("Reviewer", value="admin")
                confirm = st.checkbox(f"I confirm this action on case #{case['id']}" + (f" ({components.format_brl(case['amount_minor'])})" if case["kind"] == "agent" else ""))
                b1, b2 = st.columns(2)
                approve = b1.form_submit_button("✅ Approve", type="primary", width="stretch")
                reject = b2.form_submit_button("⛔ Reject", width="stretch")
            if approve or reject:
                if len(note.strip()) < 5:
                    st.error("A note of at least 5 characters is required.")
                elif not confirm:
                    st.error("Please tick the confirmation box.")
                else:
                    key = f"ui-{case['id']}-{'approve' if approve else 'reject'}"      # stable key: a double click replays, never double-pays
                    r = api_client.resolve_escalation(case["id"], "approve" if approve else "reject", note.strip(), reviewer or "admin", key)
                    if r.ok:
                        st.success(f"Case #{case['id']} {r.data['state']}." + (f" Refund #{r.data['refund']['id']} queued." if r.data.get("refund") else ""))
                    else:
                        components.error_box(r)

with tab_h:
    res = api_client.escalations("all")
    if not res.ok:
        components.error_box(res)
    else:
        done = [x for x in res.data if x["state"] != "open"]
        if not done:
            st.info("No resolved cases yet.")
        else:
            st.dataframe(pd.DataFrame([{"id": x["id"], "kind": x["kind"], "state": x["state"], "amount": components.format_brl(x["amount_minor"]), "by": x["resolved_by"],
                                        "note": x["resolution_note"], "clauses": " ".join(x["clause_ids"])} for x in done]), hide_index=True, width="stretch")

with tab_a:
    res = api_client.audit(150)
    if not res.ok:
        components.error_box(res)
    elif not res.data:
        st.info("No audit events yet. Decisions made by the agent appear here.")
    else:
        df = pd.DataFrame(res.data)
        df["clause_ids"] = df["clause_ids"].map(lambda x: " ".join(x))
        df["risk_flags"] = df["risk_flags"].map(lambda x: ", ".join(x))
        df["guardrails_failed"] = df["guardrails_failed"].map(lambda x: ", ".join(x))
        st.dataframe(df[["ts", "event", "decision", "order_id", "clause_ids", "risk_flags", "guardrails_failed", "reasoning"]], hide_index=True, width="stretch")
