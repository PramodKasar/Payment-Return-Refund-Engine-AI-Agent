import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import pandas as pd  # noqa: E402
import plotly.express as px  # noqa: E402
import streamlit as st  # noqa: E402

from ui import api_client, components, theme  # noqa: E402

theme.setup("Data Explorer", "🔎")
components.sidebar_status()
theme.hero("Data Explorer", "Real Olist marketplace data behind the agent: revenue, categories, payment mix, delivery times, plus an order explorer and AI-powered review intelligence.")

tab_o, tab_x, tab_r = st.tabs(["📈 Overview", "🔍 Order explorer", "🧠 Review intelligence"])


@st.cache_data(ttl=60, show_spinner=False)
def _overview():
    r = api_client.analytics_overview()
    return {"ok": r.ok, "data": r.data, "error": r.error}


with tab_o:
    ov = _overview()
    if not ov["ok"]:
        st.error(ov["error"])
    else:
        d = ov["data"]
        k = d["kpis"]
        c = st.columns(5)
        theme.kpi(c[0], "Orders", f"{k['orders']:,}", f"{k['customers']:,} customers", "accent")
        theme.kpi(c[1], "Revenue (paid)", components.format_brl_compact(k["gmv_minor"]), f"{components.format_brl(k['gmv_minor'])} · {k['items']:,} items")
        theme.kpi(c[2], "Avg order value", components.format_brl(k["aov_minor"]), "BRL")
        theme.kpi(c[3], "Avg review", f"{k['avg_review']} / 5", "customer satisfaction", "good" if k["avg_review"] >= 4 else "warn")
        theme.kpi(c[4], "Avg delivery", f"{k['avg_delivery_days']} days", "purchase to doorstep")
        st.write("")
        a, b = st.columns(2)
        with a:
            if d["monthly"]:
                m = pd.DataFrame(d["monthly"])
                m["revenue_brl"] = m["revenue_minor"] / 100
                fig = px.area(m, x="month", y="revenue_brl", title="Monthly revenue (R$, historical orders)")
                st.plotly_chart(theme.style_fig(fig), width="stretch")
        with b:
            cat = pd.DataFrame(d["categories"])
            cat["revenue_brl"] = cat["revenue_minor"] / 100
            fig = px.bar(cat.sort_values("revenue_brl"), x="revenue_brl", y="category", orientation="h", title="Top categories by revenue (R$)")
            st.plotly_chart(theme.style_fig(fig, 380), width="stretch")
        a, b, c3 = st.columns(3)
        with a:
            p = pd.DataFrame(d["payments"])
            fig = px.pie(p, names="type", values="value_minor", hole=0.55, title="Payment method mix (by value)")
            st.plotly_chart(theme.style_fig(fig), width="stretch")
        with b:
            sc = pd.DataFrame(d["scores"])
            fig = px.bar(sc, x="score", y="reviews", title="Review scores", color="score", color_continuous_scale=["#F87171", "#FBBF24", "#34D399"])
            fig.update_coloraxes(showscale=False)
            st.plotly_chart(theme.style_fig(fig), width="stretch")
        with c3:
            stt = pd.DataFrame(d["states"])
            fig = px.bar(stt, x="state", y="avg_delivery_days", title="Avg delivery days, top states by volume")
            st.plotly_chart(theme.style_fig(fig), width="stretch")
        if d["dissatisfaction"]:
            dis = pd.DataFrame(d["dissatisfaction"])
            fig = px.bar(dis.sort_values("low_score_pct"), x="low_score_pct", y="category", orientation="h", text="low_score_pct",
                         title="Where return risk concentrates: share of 1-2★ reviews by category (≥25 orders)")
            st.plotly_chart(theme.style_fig(fig, 340), width="stretch")

with tab_x:
    q = st.text_input("Search by order id, customer city, or customer id prefix", placeholder="e.g. 00276d5c or sao paulo")
    r = api_client.search_orders(q.strip().lower(), 25)
    if not r.ok:
        components.error_box(r)
    elif not r.data:
        st.info("No orders match.")
    else:
        df = pd.DataFrame(r.data)
        df["paid"] = df["paid_minor"].map(components.format_brl)
        event = st.dataframe(df[["order_id", "email", "city", "state", "paid", "delivered_on"]], hide_index=True, width="stretch",
                             on_select="rerun", selection_mode="single-row")
        rows = event.selection.rows if event is not None and hasattr(event, "selection") else []
        oid = r.data[rows[0]]["order_id"] if rows else r.data[0]["order_id"]
        det = api_client.order_detail(oid)
        if det.ok:
            o = det.data
            st.markdown(f"#### Order `{o['order_id'][:16]}…`")
            c = st.columns(4)
            theme.kpi(c[0], "Paid", components.format_brl(o["paid_minor"]), f"items {components.format_brl(o['items_total_minor'])} + freight {components.format_brl(o['freight_minor'])}")
            theme.kpi(c[1], "Delivered", (o["delivered"] or "—")[:10], "rebased to simulated clock" if o["rebased"] else "original Olist date")
            theme.kpi(c[2], "Customer", f"{o['customer']['city']}, {o['customer']['state']}", o["customer"]["email"])
            theme.kpi(c[3], "Returns / refunds", f"{len(o['returns'])} / {len(o['refunds'])}", f"{len(o['disputes'])} disputes", "warn" if o["disputes"] else None)
            x, y = st.columns(2)
            with x:
                st.markdown("**Items**")
                st.dataframe(components.money_table(o["items"], ["price_minor", "freight_minor"]), hide_index=True, width="stretch")
            with y:
                st.markdown("**Payments**")
                st.dataframe(components.money_table(o["payments"], ["value_minor"]), hide_index=True, width="stretch")
            if o["review"]:
                st.markdown(f"**Review** {'⭐' * o['review']['score']}")
                st.caption(o["review"]["comment"] or "(no comment)")
            if o["returns"] or o["refunds"]:
                st.markdown("**History**")
                st.dataframe(pd.DataFrame(o["returns"]), hide_index=True, width="stretch") if o["returns"] else None
                st.dataframe(components.money_table(o["refunds"], ["amount_minor"]), hide_index=True, width="stretch") if o["refunds"] else None

with tab_r:
    st.caption("Low-score Olist reviews are written in Brazilian Portuguese. The model translates them and tags the issue type, severity and whether a return is likely. Without a key a keyword classifier is used.")
    c1, c2, _ = st.columns([1, 1, 2])
    n = c1.slider("Reviews", 4, 20, 10)
    max_score = c2.select_slider("Max star rating", options=[1, 2, 3], value=2)
    if st.button("🧠 Analyse reviews", type="primary"):
        with st.spinner("Analysing…"):
            rr = api_client.review_insights(n, max_score)
        st.session_state["review_result"] = rr.data if rr.ok else {"error": rr.error}
    rr = st.session_state.get("review_result")
    if rr:
        if rr.get("error"):
            st.error(rr["error"])
        else:
            st.markdown(theme.pill(components.PROVIDER_LABELS.get(rr.get("provider"), "AI") if rr["source"] == "llm" else "Offline keyword classifier", "accent" if rr["source"] == "llm" else "warn"), unsafe_allow_html=True)
            if rr.get("note"):
                st.caption(rr["note"])
            df = pd.DataFrame(rr["reviews"])
            if not df.empty:
                a, b = st.columns([1, 2])
                with a:
                    cnt = df["issue_type"].value_counts().reset_index()
                    fig = px.bar(cnt, x="count", y="issue_type", orientation="h", title="Issue types")
                    st.plotly_chart(theme.style_fig(fig, 300), width="stretch")
                with b:
                    st.dataframe(df[["score", "category", "issue_type", "severity", "return_likely", "summary_en", "comment"]], hide_index=True, width="stretch")
