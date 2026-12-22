"""request_refund: the ONLY agent path that creates a refund. Re-validates in code, then uses an idempotency key
derived from (session, return) so replays and double-clicks can never refund twice."""
from __future__ import annotations

from app.guardrails import validators
from app.payments import refund_service
from app.tools.create_return import GuardrailViolation


def run(ctx, session, *, order_id: str, return_id: int, decision: dict, claim: dict, item_seqs: list) -> dict:
    # the return created for this very decision holds the items; exclude it so only OTHER returns count as duplicates
    results = validators.validate_decision(session, ctx, order_id=order_id, decision=decision["decision"], clause_ids=decision["clause_ids"],
                                           amount_minor=decision["refund_amount_minor"], claim=claim, money=True, exclude_return_id=return_id)
    if decision["decision"] != "APPROVE" or not validators.all_passed(results):
        raise GuardrailViolation(results)
    ctx.refund_attempts += 1
    resp, replayed = refund_service.create_refund_idempotent(session, f"chat-refund:{ctx.session_id}:{return_id}", order_id=order_id,
                                                             amount_minor=decision["refund_amount_minor"], return_id=return_id,
                                                             note="agent-approved: " + ",".join(decision["clause_ids"]))
    return {**resp, "replayed": replayed}
