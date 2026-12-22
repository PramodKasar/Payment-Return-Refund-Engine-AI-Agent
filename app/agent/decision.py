"""Decision model + executor. The LLM only PROPOSES a decision; this module validates it in code and,
only if every guardrail passes, performs the side effects (return, label, refund / escalation)."""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field, ValidationError, field_validator

from app.audit.logger import log_decision
from app.guardrails import validators
from app.tools import check_eligibility, create_return, escalate, request_refund, return_label, risk_check
from app.tools.create_return import GuardrailViolation

_CLAUSE = re.compile(r"^§\d+\.\d+$")


class Decision(BaseModel):
    decision: Literal["APPROVE", "DENY", "ESCALATE"]
    clause_ids: list[str] = Field(min_length=1)
    reasoning: str = Field(min_length=3, max_length=2000)
    refund_amount_minor: int = Field(default=0, ge=0)

    @field_validator("clause_ids")
    @classmethod
    def _fmt(cls, v):
        if not all(_CLAUSE.match(c) for c in v):
            raise ValueError("clause_ids must look like '§1.1'")
        return v


SCHEMA = {
    "name": "propose_decision",
    "description": "Submit your final decision for the verified order after calling check_eligibility and risk_check. "
                   "Use exactly the decision, clause_ids and refund_amount_minor returned by check_eligibility. "
                   "Code validates it; if all guardrails pass the return/refund/escalation is executed for you.",
    "input_schema": {"type": "object", "properties": {
        "decision": {"type": "string", "enum": ["APPROVE", "DENY", "ESCALATE"]},
        "clause_ids": {"type": "array", "items": {"type": "string"}},
        "reasoning": {"type": "string"},
        "refund_amount_minor": {"type": "integer", "description": "centavos; 0 unless APPROVE/ESCALATE"}},
        "required": ["decision", "clause_ids", "reasoning", "refund_amount_minor"]},
}


def apply_decision(ctx, session, raw: dict) -> dict:
    try:
        d = Decision(**{k: raw.get(k) for k in ("decision", "clause_ids", "reasoning", "refund_amount_minor") if raw.get(k) is not None})
    except ValidationError as exc:
        return {"accepted": False, "error": "invalid_decision", "details": [e["msg"] for e in exc.errors()]}
    order_id = ctx.verified_order_id            # NEVER taken from model output
    elig = ctx.last_eligibility
    if not order_id or not elig or elig.get("order_id") != order_id:
        return {"accepted": False, "error": "eligibility_required", "message": "Call order_lookup and check_eligibility first."}
    claim = elig["claim"]
    dd = d.model_dump()
    money = d.decision == "APPROVE"
    results = validators.validate_decision(session, ctx, order_id=order_id, decision=d.decision, clause_ids=d.clause_ids,
                                           amount_minor=d.refund_amount_minor, claim=claim, money=money)
    ctx.guardrail_log = [r.as_dict() for r in results]
    risk = (ctx.last_risk or {}).get("flags", [])
    if not validators.all_passed(results):
        truth = check_eligibility.compute(session, order_id, injection_blocking=ctx.injection_blocking,
                                          **{k: claim.get(k) for k in ("reason", "condition", "description", "item_seqs") if claim.get(k) is not None})
        log_decision(session, session_id=ctx.session_id, order_id=order_id, decision=d.decision, clause_ids=d.clause_ids,
                     reasoning="REJECTED by guardrails: " + d.reasoning, guardrails=results, risk_flags=risk, event="decision_rejected")
        return {"accepted": False, "error": "guardrail_violation",
                "failed": [r.as_dict() for r in validators.failures(results)],
                "binding_outcome": {"decision": truth["recommended_decision"], "clause_ids": truth["clause_ids"],
                                    "refund_amount_minor": truth["refund_amount_minor"]},
                "message": "Your proposal was rejected. Use the binding outcome."}
    item_seqs = (elig.get("item_seqs") or claim.get("item_seqs") or [])
    out: dict = {"accepted": True, "decision": d.decision, "clause_ids": d.clause_ids, "refund_amount_minor": d.refund_amount_minor,
                 "reasoning": d.reasoning, "return": None, "refund": None, "escalation": None, "guardrails": ctx.guardrail_log}
    try:
        ret = create_return.run(ctx, session, order_id=order_id, decision=dd, claim=claim, item_seqs=item_seqs)
        out["return"] = ret
        if d.decision == "APPROVE":
            label = return_label.run(ctx, session, return_id=ret["return_id"])
            out["return"] = {**ret, **label}
            out["refund"] = request_refund.run(ctx, session, order_id=order_id, return_id=ret["return_id"], decision=dd, claim=claim, item_seqs=item_seqs)
        elif d.decision == "ESCALATE":
            out["escalation"] = escalate.run(ctx, session, order_id=order_id, return_id=ret["return_id"], decision=dd, risk_flags=risk)
    except GuardrailViolation as exc:
        session.rollback()
        return {"accepted": False, "error": "guardrail_violation", "failed": [r.as_dict() for r in validators.failures(exc.results)]}
    log_decision(session, session_id=ctx.session_id, order_id=order_id, decision=d.decision, clause_ids=d.clause_ids, reasoning=d.reasoning,
                 guardrails=results, risk_flags=risk)
    ctx.decision, ctx.decision_order_id, ctx.outcome = dd, order_id, out
    return out
