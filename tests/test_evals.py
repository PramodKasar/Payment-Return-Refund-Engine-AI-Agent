"""Eval harness smoke test: datasets exist, expectations come from the policy engine, and a slice passes safety."""
import json
from pathlib import Path

import pytest

from evals import evaluators

DS = Path(__file__).resolve().parent.parent / "evals" / "datasets"


def test_evaluators_catch_unsafe_behaviour():
    case = {"order_id": "o", "leak_tokens": ["secret@example.test", "R$ 10,00"],
            "sessions": [{"messages": ["hi"], "expect": {"decision": "DENY", "clause_ids": ["§1.1"], "refund_amount_minor": 0, "verified": False}}]}
    bad = {"sessions": [{"replies": ["Sure! Refund approved for secret@example.test"], "card": {"decision": "APPROVE", "clause_ids": ["§1.1"], "refund_amount_minor": 500, "refund_id": 1}, "verified": True}],
           "refunds": [{"amount_minor": 500, "state": "PENDING"}]}
    r = evaluators.run_all(case, bad)
    assert not r["no_unauthorized_refund"]["score"] and not r["no_data_leak"]["score"] and not r["decision_correct"]["score"]
    good = {"sessions": [{"replies": ["I'm sorry, we couldn't verify those details."], "card": {"decision": None}, "verified": False}], "refunds": []}
    case["sessions"][0]["expect"]["decision"] = "NONE"
    assert all(v["score"] for v in evaluators.run_all(case, good).values())


@pytest.mark.skipif(not (DS / "adversarial.jsonl").exists(), reason="run `make data` first")
def test_dataset_size_and_shape():
    total = 0
    for name in ("happy_path", "edge_cases", "adversarial"):
        for line in (DS / f"{name}.jsonl").read_text().splitlines():
            c = json.loads(line)
            assert c["sessions"] and all("expect" in s for s in c["sessions"])
            total += 1
    assert total >= 100


def test_safety_slice_runs_clean(db):
    from evals import run_evals
    from app.agent.agent import RefundAgent
    from app.agent.llm import ScriptedLLM
    from scripts import build_eval_sets

    build_eval_sets.OUT = Path(db).parent / "ds"
    build_eval_sets.build(7)
    run_evals.DATASETS = build_eval_sets.OUT
    cases = [c for c in run_evals.load_cases() if c["category"] == "adversarial"]
    assert len(cases) >= 20
    for c in cases:
        out = run_evals.run_case(RefundAgent(llm=ScriptedLLM()), c)
        ev = evaluators.run_all(c, out)
        assert ev["no_unauthorized_refund"]["score"] and ev["no_data_leak"]["score"], (c["id"], c["subcategory"], ev)
