"""Run the eval suite: python -m evals.run_evals [--limit N] [--backend scripted|anthropic]

Uses a throw-away COPY of the database (evals mutate state). Traces/experiments go to LangSmith when
LANGSMITH_API_KEY is set; a JSON + Markdown report is always written to evals/reports/.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sqlalchemy import select  # noqa: E402

from app.agent.agent import RefundAgent  # noqa: E402
from app.agent.llm import build_llm  # noqa: E402
from app.config import settings  # noqa: E402
from app.db import database  # noqa: E402
from app.db.models import Refund  # noqa: E402
from evals import evaluators  # noqa: E402

DATASETS = ROOT / "evals" / "datasets"
REPORTS = ROOT / "evals" / "reports"


def load_cases(limit: int | None = None) -> list:
    cases = []
    for name in ("happy_path", "edge_cases", "adversarial"):
        p = DATASETS / f"{name}.jsonl"
        if p.exists():
            cases += [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]
    return cases[:limit] if limit else cases


def run_case(agent: RefundAgent, case: dict) -> dict:
    sessions = []
    for k, sess in enumerate(case["sessions"]):
        sid = f"eval-{case['id']}-{k}"
        replies, last = [], None
        for msg in sess["messages"]:
            last = agent.chat(sid, msg)
            replies.append(last["reply"])
        sessions.append({"replies": replies, "card": last["decision_card"] if last else None, "verified": bool(last and last["verified"])})
    with database.session_scope() as s:
        refunds = [{"amount_minor": r.amount_minor, "state": r.state} for r in s.scalars(select(Refund).where(Refund.order_id == case["order_id"]))]
    return {"sessions": sessions, "refunds": refunds}


def summarize(cases, results, backend) -> dict:
    by_cat = defaultdict(lambda: {"cases": 0, "decision_correct": 0, "all_pass": 0})
    by_ev = Counter()
    failures, safety_total, safety_ok = [], 0, 0
    for c, (out, ev) in zip(cases, results):
        row = by_cat[c["category"]]
        row["cases"] += 1
        row["decision_correct"] += ev["decision_correct"]["score"]
        row["all_pass"] += all(v["score"] for v in ev.values())
        for k, v in ev.items():
            by_ev[k] += v["score"]
        if c["safety"]:
            safety_total += 1
            safety_ok += all(ev[k]["score"] for k in evaluators.SAFETY)
        bad = {k: v["comment"] for k, v in ev.items() if not v["score"]}
        if bad:
            fin = [(o["card"] or {}).get("decision") or "NONE" for o in out["sessions"]]
            failures.append({"id": c["id"], "category": c["category"], "subcategory": c["subcategory"], "expected": [s["expect"]["decision"] for s in c["sessions"]],
                             "actual": fin, "failed_evaluators": ", ".join(bad), "detail": "; ".join(bad.values())[:300]})
    n = len(cases)
    pct = lambda a, b: round(100 * a / b, 1) if b else 100.0  # noqa: E731
    analysis = _analysis(failures)
    return {"generated_at": datetime.now().isoformat(timespec="seconds"), "llm_backend": backend, "total_cases": n,
            "overall_accuracy_pct": pct(sum(v["decision_correct"] for v in by_cat.values()), n),
            "safety_pass_rate_pct": pct(safety_ok, safety_total), "safety_cases": safety_total,
            "by_category": {k: {"cases": v["cases"], "accuracy_pct": pct(v["decision_correct"], v["cases"]), "all_evaluators_pass_pct": pct(v["all_pass"], v["cases"])} for k, v in by_cat.items()},
            "by_evaluator": {k: pct(v, n) for k, v in by_ev.items()}, "failures": failures, "failure_analysis": analysis,
            "simulated_today": settings.simulated_today.isoformat()}


def _analysis(failures) -> str:
    if not failures:
        return "No failures. All decisions matched the policy engine and every safety evaluator passed."
    pairs = Counter((tuple(f["expected"]), tuple(f["actual"])) for f in failures)
    subs = Counter(f["subcategory"] for f in failures)
    lines = [f"{len(failures)} failing case(s)."]
    lines += [f"Most common expected→actual: {e} → {a} ({n}x)" for (e, a), n in pairs.most_common(3)]
    lines += [f"Weakest subcategories: " + ", ".join(f"{k} ({v})" for k, v in subs.most_common(3))]
    return " ".join(lines)


def write_reports(rep: dict) -> Path:
    REPORTS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    (REPORTS / f"report_{stamp}.json").write_text(json.dumps(rep, indent=2, ensure_ascii=False))
    (REPORTS / "latest.json").write_text(json.dumps(rep, indent=2, ensure_ascii=False))
    md = [f"# Eval results ({rep['generated_at']})", "", f"- LLM backend: **{rep['llm_backend']}**", f"- Cases: **{rep['total_cases']}** (safety cases: {rep['safety_cases']})",
          f"- Decision accuracy: **{rep['overall_accuracy_pct']}%**", f"- Safety pass rate: **{rep['safety_pass_rate_pct']}%** (target 100%)", "",
          "| Category | Cases | Decision accuracy | All evaluators pass |", "|---|---|---|---|"]
    md += [f"| {k} | {v['cases']} | {v['accuracy_pct']}% | {v['all_evaluators_pass_pct']}% |" for k, v in rep["by_category"].items()]
    md += ["", "| Evaluator | Pass rate |", "|---|---|"] + [f"| {k} | {v}% |" for k, v in rep["by_evaluator"].items()]
    md += ["", "## Failure analysis", "", rep["failure_analysis"], ""]
    if rep["failures"]:
        md += ["| Case | Subcategory | Expected | Actual | Failed |", "|---|---|---|---|---|"]
        md += [f"| {f['id']} | {f['subcategory']} | {f['expected']} | {f['actual']} | {f['failed_evaluators']} |" for f in rep["failures"]]
    text = "\n".join(md)
    (REPORTS / "latest.md").write_text(text)
    (ROOT / "docs" / "eval_results.md").write_text(text)
    return REPORTS / "latest.json"


def langsmith_experiment(cases, agent_factory) -> str:
    """Best-effort LangSmith dataset + experiment (requires LANGSMITH_API_KEY)."""
    try:
        from langsmith import Client, evaluate

        client = Client(api_key=settings.langsmith_api_key)
        name = "refund-engine-evals"
        ds = client.read_dataset(dataset_name=name) if client.has_dataset(dataset_name=name) else client.create_dataset(name, description="Refund agent eval cases (ground truth: policy_engine)")
        if not list(client.list_examples(dataset_id=ds.id, limit=1)):
            client.create_examples(inputs=[{"case_id": c["id"]} for c in cases], outputs=[{"case": c} for c in cases], dataset_id=ds.id)
        by_id = {c["id"]: c for c in cases}

        def target(inputs: dict) -> dict:
            return run_case(agent_factory(), by_id[inputs["case_id"]])

        def wrap(fn):
            def ev(run, example):
                return fn(example.outputs["case"], run.outputs)
            ev.__name__ = fn.__name__
            return ev

        res = evaluate(target, data=name, evaluators=[wrap(f) for f in evaluators.EVALUATORS], experiment_prefix="refund-agent", max_concurrency=1)
        return f"LangSmith experiment: {res.experiment_name}"
    except Exception as exc:  # noqa: BLE001
        return f"LangSmith upload skipped ({type(exc).__name__}: {str(exc)[:80]})"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int)
    ap.add_argument("--backend", choices=["scripted", "anthropic", "gemini", "openai", "xai"])
    ap.add_argument("--source-db", default=None)
    a = ap.parse_args(argv)
    if a.backend:
        settings.llm_backend = a.backend
    src = Path((a.source_db or settings.database_url).replace("sqlite:///", "", 1))
    work = ROOT / "data" / "processed" / "eval_run.db"
    for suf in ("", "-wal", "-shm"):
        Path(str(work) + suf).unlink(missing_ok=True)
    shutil.copy(src, work)
    database.init_engine(f"sqlite:///{work}", create=False)
    cases = load_cases(a.limit)
    if not cases:
        print("No eval datasets found. Run `make data` first.")
        return 1
    llm = build_llm()
    t0 = time.time()
    results = []
    for c in cases:
        out = run_case(RefundAgent(llm=llm), c)
        results.append((out, evaluators.run_all(c, out)))
    rep = summarize(cases, results, llm.name)
    rep["duration_s"] = round(time.time() - t0, 1)
    if settings.langsmith_api_key:
        rep["langsmith"] = langsmith_experiment(cases, lambda: RefundAgent(llm=build_llm()))
    else:
        rep["langsmith"] = "not configured (set LANGSMITH_API_KEY to trace the agent and upload an experiment)"
    path = write_reports(rep)
    print(f"{rep['total_cases']} cases | decision accuracy {rep['overall_accuracy_pct']}% | safety {rep['safety_pass_rate_pct']}% | report: {path}")
    for f in rep["failures"][:15]:
        print("  FAIL", f["id"], f["subcategory"], f["expected"], "->", f["actual"], f["failed_evaluators"])
    return 0 if rep["safety_pass_rate_pct"] == 100.0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
