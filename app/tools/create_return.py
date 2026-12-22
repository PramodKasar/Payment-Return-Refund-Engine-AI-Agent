"""create_return: records the return request in its state machine (REQUESTED -> APPROVED | DENIED | ESCALATED)."""
from __future__ import annotations

import hashlib
import json

from app.core.idempotency import execute_once
from app.core.state_machine import next_return_state
from app.db.models import ReturnRequest
from app.guardrails import validators


class GuardrailViolation(Exception):
    def __init__(self, results):
        self.results = results
        super().__init__("; ".join(f"{r.name}: {r.detail}" for r in validators.failures(results)))


def claim_key(ctx, order_id: str, claim: dict) -> str:
    h = hashlib.sha256(json.dumps(claim, sort_keys=True, default=str).encode()).hexdigest()[:16]
    return f"chat:{ctx.session_id}:{order_id}:{h}"


def run(ctx, session, *, order_id: str, decision: dict, claim: dict, item_seqs: list) -> dict:
    money = decision["decision"] == "APPROVE"
    results = validators.validate_decision(session, ctx, order_id=order_id, decision=decision["decision"], clause_ids=decision["clause_ids"],
                                           amount_minor=decision["refund_amount_minor"], claim=claim, money=money)
    if not validators.all_passed(results):
        raise GuardrailViolation(results)

    def make() -> dict:
        r = ReturnRequest(order_id=order_id, customer_unique_id=ctx.verified_customer_unique_id or "", state="REQUESTED",
                          reason=claim.get("reason", ""), condition=claim.get("condition", "new"), description=(claim.get("description") or "")[:1000],
                          item_seqs=list(item_seqs), refund_amount_minor=decision["refund_amount_minor"], clause_ids=decision["clause_ids"],
                          session_id=ctx.session_id)
        session.add(r)
        session.flush()
        target = {"APPROVE": "APPROVED", "DENY": "DENIED", "ESCALATE": "ESCALATED"}[decision["decision"]]
        r.state = next_return_state(r.state, target)
        return {"return_id": r.id, "state": r.state, "refund_amount_minor": r.refund_amount_minor}

    resp, _ = execute_once(session, claim_key(ctx, order_id, {**claim, "d": decision["decision"]}), "returns.create",
                           {"order": order_id, "claim": claim, "decision": decision["decision"]}, make)
    return resp
