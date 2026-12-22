"""risk_check: fraud / abuse signals for the verified order (informational for the agent; enforced by code elsewhere)."""
from __future__ import annotations

from app.risk import rules

SCHEMA = {
    "name": "risk_check",
    "description": "Return risk flags (open dispute, refund velocity, high value, prompt-injection, ...) for the verified order.",
    "input_schema": {"type": "object", "properties": {"order_id": {"type": "string"}}, "required": ["order_id"]},
}


def run(ctx, session, order_id: str) -> dict:
    if ctx.verified_order_id != order_id:
        return {"error": "not_verified", "message": "Identity must be verified first."}
    amount = (ctx.last_eligibility or {}).get("refund_amount_minor", 0)
    flags = rules.collect_flags(session, order_id, amount, injection_blocking=ctx.injection_blocking,
                                injection_categories=ctx.injection_categories, failed_verifications=ctx.failed_verifications)
    ctx.last_risk = {"flags": flags}
    return {"order_id": order_id, "flags": flags, "requires_human_review": any(f["severity"] in ("escalate", "block") for f in flags)}
