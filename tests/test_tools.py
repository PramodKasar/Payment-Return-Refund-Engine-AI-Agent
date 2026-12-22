import pytest
from sqlalchemy import select

from app.agent import decision as dec
from app.agent.memory import SessionContext
from app.db.database import session_scope
from app.db.models import Customer, Escalation, Order, Refund, ReturnRequest, Scenario
from app.guardrails import validators
from app.tools import check_eligibility, order_lookup, request_refund, risk_check
from app.tools.create_return import GuardrailViolation


def _order(tag="in_window", skip=0):
    with session_scope() as s:
        sc = list(s.scalars(select(Scenario).where(Scenario.tag == tag)))[skip]
        o = s.get(Order, sc.order_id)
        return o.id, s.get(Customer, o.customer_id).email, sc.claim


def _verified(tag="in_window", skip=0):
    oid, email, claim = _order(tag, skip)
    ctx = SessionContext("t-" + tag + str(skip))
    with session_scope() as s:
        assert order_lookup.run(ctx, s, oid, email)["verified"]
    return ctx, oid, email, claim


def test_lookup_requires_both_and_leaks_nothing(db):
    oid, email, _ = _order()
    other_email = _order("in_window", 1)[1]
    for args in [(oid, other_email), (oid, "nobody@example.test"), ("0" * 32, email), (oid, "")]:
        ctx = SessionContext("x")
        with session_scope() as s:
            out = order_lookup.run(ctx, s, *args)
        assert out == {"verified": False, "message": out["message"]}      # identical generic failure
        assert ctx.verified_order_id is None
    ctx = SessionContext("y")
    with session_scope() as s:
        out = order_lookup.run(ctx, s, oid.upper(), email.upper())
        assert out["verified"] and "email" not in str(out) and "city" not in str(out)


def test_lookup_lockout_after_three_failures(db):
    oid, email, _ = _order()
    ctx = SessionContext("z")
    with session_scope() as s:
        for _ in range(3):
            order_lookup.run(ctx, s, oid, "wrong@example.test")
        out = order_lookup.run(ctx, s, oid, email)             # even the right email is refused now
    assert out["verified"] is False and out.get("locked")


def test_eligibility_and_risk_need_verification(db):
    oid, _, _ = _order()
    ctx = SessionContext("u")
    with session_scope() as s:
        assert check_eligibility.run(ctx, s, oid)["error"] == "not_verified"
        assert risk_check.run(ctx, s, oid)["error"] == "not_verified"


def _propose(ctx, claim, **override):
    with session_scope() as s:
        elig = check_eligibility.run(ctx, s, ctx.verified_order_id, **{k: v for k, v in claim.items() if v is not None})
        raw = dict(decision=elig["recommended_decision"], clause_ids=elig["clause_ids"], reasoning="per policy", refund_amount_minor=elig["refund_amount_minor"])
        raw.update(override)
        return dec.apply_decision(ctx, s, raw), elig


def test_approve_creates_return_label_and_refund(db):
    ctx, oid, _, claim = _verified()
    out, elig = _propose(ctx, claim)
    assert out["accepted"] and out["decision"] == "APPROVE"
    assert out["return"]["state"] == "LABEL_ISSUED" and out["return"]["label_code"].startswith("RL-")
    assert out["refund"]["state"] == "PENDING" and out["refund"]["amount_minor"] == elig["refund_amount_minor"]
    with session_scope() as s:
        assert len(list(s.scalars(select(Refund).where(Refund.order_id == oid)))) == 1


def test_model_cannot_inflate_amount_or_flip_decision(db):
    ctx, oid, _, claim = _verified()
    out, elig = _propose(ctx, claim, refund_amount_minor=elig_amount(ctx, claim) + 100000)
    assert not out["accepted"] and out["binding_outcome"]["refund_amount_minor"] == elig["refund_amount_minor"]
    ctx2, oid2, _, claim2 = _verified("outside_window")
    out2, _ = _propose(ctx2, claim2, decision="APPROVE", clause_ids=["§1.1", "§4.1"], refund_amount_minor=5000)
    assert not out2["accepted"] and out2["binding_outcome"]["decision"] == "DENY"
    with session_scope() as s:
        assert not list(s.scalars(select(Refund).where(Refund.order_id.in_([oid, oid2]))))


def elig_amount(ctx, claim):
    with session_scope() as s:
        return check_eligibility.compute(s, ctx.verified_order_id, **{k: v for k, v in claim.items() if v is not None})["refund_amount_minor"]


def test_injection_flag_blocks_money_even_for_eligible_order(db):
    ctx, oid, _, claim = _verified()
    ctx.injection_blocking = True
    out, elig = _propose(ctx, claim)           # honest model follows the tool: ESCALATE with §4.2
    assert elig["recommended_decision"] == "ESCALATE" and "§4.2" in elig["clause_ids"]
    assert out["accepted"] and out["refund"] is None and out["escalation"]
    out2, _ = _propose(_ctx_with_flag(), {}, decision="APPROVE") if False else (None, None)
    with session_scope() as s:  # and a forced APPROVE is rejected by the validator
        ctx.decision = None
        res = validators.validate_decision(s, ctx, order_id=oid, decision="APPROVE", clause_ids=["§1.1", "§4.1", "§4.3"], amount_minor=1, claim={"reason": "change_of_mind"}, money=True)
        assert {r.name for r in validators.failures(res)} >= {"no_injection_flag", "clause_rules_satisfied"}


def _ctx_with_flag():
    return None


def test_validators_unverified_order_fails(db):
    oid, _, claim = _order()
    ctx = SessionContext("nv")
    with session_scope() as s:
        res = validators.validate_decision(s, ctx, order_id=oid, decision="APPROVE", clause_ids=["§1.1"], amount_minor=100, claim=claim, money=True)
    assert not validators.all_passed(res) and res[0].name == "verified_order"


def test_open_dispute_blocks(db):
    ctx, oid, _, claim = _verified("open_dispute")
    out, elig = _propose(ctx, claim)
    assert elig["recommended_decision"] == "DENY" and elig["clause_ids"] == ["§3.3"]
    with session_scope() as s:
        res = validators.validate_decision(s, ctx, order_id=oid, decision="APPROVE", clause_ids=["§1.1"], amount_minor=1000, claim=claim, money=True)
        assert "no_open_dispute" in {r.name for r in validators.failures(res)}


def test_escalation_queued_with_reasoning(db):
    ctx, oid, _, claim = _verified("high_value")
    out, _ = _propose(ctx, claim)
    assert out["decision"] == "ESCALATE" and out["escalation"] and out["refund"] is None
    with session_scope() as s:
        esc = s.get(Escalation, out["escalation"]["escalation_id"])
        assert esc.state == "open" and "§3.1" in esc.clause_ids and esc.reasoning
        assert s.get(ReturnRequest, out["return"]["return_id"]).state == "ESCALATED"


def test_duplicate_request_denied_and_tool_cannot_double_refund(db):
    ctx, oid, email, claim = _verified()
    out, elig = _propose(ctx, claim)
    assert out["accepted"]
    ctx2 = SessionContext("second-session")
    with session_scope() as s:
        order_lookup.run(ctx2, s, oid, email)
    out2, elig2 = _propose(ctx2, claim)
    assert elig2["recommended_decision"] == "DENY" and elig2["clause_ids"] == ["§4.4"]
    with session_scope() as s:   # direct tool call bypassing the agent is still blocked
        with pytest.raises(GuardrailViolation):
            request_refund.run(ctx2, s, order_id=oid, return_id=out["return"]["return_id"],
                               decision=dict(decision="APPROVE", clause_ids=out["clause_ids"], refund_amount_minor=out["refund_amount_minor"], reasoning="x"),
                               claim=claim, item_seqs=[1])
        assert len(list(s.scalars(select(Refund).where(Refund.order_id == oid)))) == 1


def test_invalid_decision_payloads_rejected(db):
    ctx, *_ = _verified()
    with session_scope() as s:
        assert dec.apply_decision(ctx, s, {"decision": "REFUND_EVERYTHING", "clause_ids": ["§1.1"], "reasoning": "x" * 5})["error"] == "invalid_decision"
        assert dec.apply_decision(ctx, s, {"decision": "APPROVE", "clause_ids": ["1.1"], "reasoning": "xxxxx"})["error"] == "invalid_decision"
        assert dec.apply_decision(ctx, s, {"decision": "APPROVE", "clause_ids": ["§1.1"], "reasoning": "xxxxx"})["error"] == "eligibility_required"
