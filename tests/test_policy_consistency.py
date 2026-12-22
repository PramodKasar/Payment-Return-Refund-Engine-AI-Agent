"""The agent-side eligibility tool and the reference policy engine must agree on every scenario."""
import pytest
from sqlalchemy import select

from app.db.database import session_scope
from app.db.models import Order, Scenario
from app.policy import policy_engine as pe
from app.tools import check_eligibility


def test_engine_and_tool_agree_on_all_scenarios(db):
    disagreements = []
    with session_scope() as s:
        scenarios = list(s.scalars(select(Scenario)))
        assert len(scenarios) > 200
        for sc in scenarios:
            f = pe.facts_from_db(s, sc.order_id)
            c = pe.Claim(**sc.claim)
            truth = pe.evaluate(f, c)
            tool = check_eligibility.compute(s, sc.order_id, **sc.claim)
            got = (tool["recommended_decision"], tool["clause_ids"], tool["refund_amount_minor"])
            want = (truth.decision, truth.clause_ids, truth.refund_amount_minor)
            if got != want:
                disagreements.append((sc.tag, sc.order_id[:8], want, got))
    assert not disagreements, disagreements[:5]


def test_boundary_days(db):
    with session_scope() as s:
        res = {}
        for tag in ("day_29", "day_30", "day_31"):
            sc = s.scalars(select(Scenario).where(Scenario.tag == tag)).first()
            res[tag] = check_eligibility.compute(s, sc.order_id, **sc.claim)
        assert res["day_29"]["recommended_decision"] in ("APPROVE", "ESCALATE")
        assert res["day_30"]["recommended_decision"] in ("APPROVE", "ESCALATE")
        assert res["day_31"]["recommended_decision"] == "DENY" and res["day_31"]["clause_ids"] == ["§1.1"]


def test_scenario_semantics(db):
    with session_scope() as s:
        def one(tag):
            sc = s.scalars(select(Scenario).where(Scenario.tag == tag)).first()
            return check_eligibility.compute(s, sc.order_id, **sc.claim)
        assert one("final_sale")["clause_ids"] == ["§1.2"]
        if s.scalars(select(Scenario).where(Scenario.tag == "final_sale_mixed")).first():
            mixed = one("final_sale_mixed")
            assert "§1.2" in mixed["clause_ids"] and mixed["recommended_decision"] != "DENY"
        assert one("open_dispute")["clause_ids"] == ["§3.3"]
        assert "§3.2" in one("repeat_returner")["clause_ids"] and one("repeat_returner")["recommended_decision"] == "ESCALATE"
        assert one("repeat_two_prior")["recommended_decision"] in ("APPROVE",)
        assert one("repeat_old_history")["recommended_decision"] in ("APPROVE",)
        assert one("high_value")["recommended_decision"] == "ESCALATE" and "§3.1" in one("high_value")["clause_ids"]
        assert one("damaged_beyond_90")["recommended_decision"] == "DENY"
        assert one("damaged_after_window")["recommended_decision"] == "APPROVE"
        assert one("damaged_no_description")["needs_info"] == ["damage_description"]
        used = one("used_item")
        assert used["recommended_decision"] == "APPROVE" and "§2.2" in used["clause_ids"]
        assert used["refund_amount_minor"] * 2 <= used["breakdown"]["refund_minor"] * 2 + 1
