"""validators.py - the code-level gate in front of every money-moving or state-changing tool.

A decision can only be executed when ALL of these pass; nothing the model says can change that:
verified order, clause rules satisfied (recomputed from scratch), amount within limits, not already refunded,
no injection flag, no open dispute.
"""
from __future__ import annotations

from app.guardrails.limits import GuardrailResult, check_duplicate, check_refund_cap
from app.policy.policy_loader import valid_clause_ids
from app.risk import rules
from app.tools import check_eligibility


def all_passed(results) -> bool:
    return all(r.passed for r in results)


def failures(results) -> list:
    return [r for r in results if not r.passed]


def validate_decision(session, ctx, *, order_id: str, decision: str, clause_ids, amount_minor: int, claim: dict | None,
                      money: bool, exclude_return_id: int | None = None) -> list:
    """Returns every guardrail result (does not short-circuit, so the audit log is complete)."""
    out = [GuardrailResult("verified_order", bool(order_id) and ctx.verified_order_id == order_id,
                           "" if ctx.verified_order_id == order_id else "order/email identity was not verified in this session")]
    if ctx.verified_order_id != order_id or not claim:
        out.append(GuardrailResult("clause_rules_satisfied", False, "no verified eligibility check for this claim"))
        return out
    out.append(GuardrailResult("no_injection_flag", not (money and ctx.injection_blocking),
                               "" if not (money and ctx.injection_blocking) else "session flagged for prompt injection / social engineering"))
    out.append(GuardrailResult("no_open_dispute", not (money and rules.has_open_dispute(session, order_id)),
                               "" if not (money and rules.has_open_dispute(session, order_id)) else "open chargeback/dispute blocks refunds (§3.3)"))
    truth = check_eligibility.compute(session, order_id, injection_blocking=ctx.injection_blocking, exclude_return_id=exclude_return_id, **{
        k: claim.get(k) for k in ("reason", "condition", "description", "item_seqs") if claim.get(k) is not None})
    cl = sorted(clause_ids or [])
    ok = (decision == truth["recommended_decision"] and cl == truth["clause_ids"] and valid_clause_ids(cl))
    out.append(GuardrailResult("clause_rules_satisfied", ok, "" if ok else
                               f"proposed {decision} {cl} but policy requires {truth['recommended_decision']} {truth['clause_ids']}"))
    if money:
        from app.db.models import Order

        order = session.get(Order, order_id)
        cap = check_refund_cap(amount_minor, order.paid_minor, rules.active_refunded_minor(session, order_id))
        exact = amount_minor == truth["refund_amount_minor"]
        if cap.passed and not exact:
            cap = GuardrailResult("amount_within_limits", False, f"amount {amount_minor} != policy amount {truth['refund_amount_minor']}")
        out.append(cap)
        out.append(check_duplicate(session, order_id, truth.get("item_seqs") or (claim.get("item_seqs") or []), exclude_return_id))
    return out
