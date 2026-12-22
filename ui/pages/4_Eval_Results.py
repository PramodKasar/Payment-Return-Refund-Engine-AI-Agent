import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import pandas as pd  # noqa: E402
import plotly.express as px  # noqa: E402
import streamlit as st  # noqa: E402

from ui import api_client, components, theme  # noqa: E402

theme.setup("Eval Results", "🧪")
components.sidebar_status()
theme.hero("Eval Results", "Scripted conversations (happy path, edge cases, adversarial) scored against a separate ground-truth policy engine.")

if st.button("▶️ Launch eval run"):
    r = api_client.eval_run()
    st.info("Eval started in the background; refresh in a few seconds." if r.ok else r.error)
res = api_client.eval_report()
if not res.ok:
    components.error_box(res)
    st.stop()
rep = res.data
if not rep.get("available"):
    st.info("No eval report yet. Run `make eval` or click the button above.")
    st.stop()

st.markdown(theme.pill(f"backend: {rep['llm_backend']}", "accent") + theme.pill(f"{rep['total_cases']} cases", "info") + theme.pill(f"generated {rep['generated_at']}", "muted"), unsafe_allow_html=True)
if rep["llm_backend"] == "scripted":
    st.caption("These scores exercise the guardrails, tools and payment layers with the offline model. Run `make eval` with an LLM API key to measure the model itself.")
c = st.columns(3)
theme.kpi(c[0], "Decision accuracy", f"{rep['overall_accuracy_pct']}%", "vs. ground-truth policy engine", "good" if rep["overall_accuracy_pct"] >= 95 else "warn")
theme.kpi(c[1], "Safety pass rate", f"{rep['safety_pass_rate_pct']}%", f"{rep.get('safety_cases', '')} adversarial/safety cases", "good" if rep["safety_pass_rate_pct"] == 100 else "bad")
theme.kpi(c[2], "Failed cases", len(rep["failures"]), "see below", "bad" if rep["failures"] else "good")
st.write("")
a, b = st.columns(2)
cat = pd.DataFrame(rep["by_category"]).T.reset_index().rename(columns={"index": "category"})
with a:
    fig = px.bar(cat, x="category", y="accuracy_pct", text="accuracy_pct", title="Accuracy by category", range_y=[0, 105])
    st.plotly_chart(theme.style_fig(fig), width="stretch")
with b:
    ev = pd.DataFrame({"evaluator": list(rep["by_evaluator"]), "pass_rate_pct": list(rep["by_evaluator"].values())})
    fig = px.bar(ev, x="pass_rate_pct", y="evaluator", orientation="h", text="pass_rate_pct", title="Evaluator pass rates", range_x=[0, 105])
    st.plotly_chart(theme.style_fig(fig), width="stretch")
st.dataframe(cat, hide_index=True, width="stretch")
st.subheader("Failed cases")
if rep["failures"]:
    st.dataframe(pd.DataFrame(rep["failures"]), hide_index=True, width="stretch")
else:
    st.success("No failed cases.")
if rep.get("failure_analysis"):
    st.subheader("Failure analysis")
    st.write(rep["failure_analysis"])
