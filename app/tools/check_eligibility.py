"""check_eligibility tool: applies the return policy to a claim (agent-side implementation).

Independent of app/policy/policy_engine.py (the eval ground truth) - evals compare the two.
"""
from __future__ import annotations

from sqlalchemy import select

from app.config import now, settings
from app.core.fees import compute_refund_breakdown
from app.db.models import Customer, Order, OrderItem, ReturnRequest
from app.policy.policy_loader import sort_clauses
from app.risk import rules

SCHEMA = {
    "name": "check_eligibility",
    "description": "Apply the return policy to the customer's claim for the VERIFIED order. Returns the policy-mandated "
                   "decision, clause IDs and the maximum refund. The decision/amount returned here is binding.",
    "input_schema": {
        "type": "object",
        "properties": {
            "order_id": {"type": "string"},
            "reason": {"type": "string", "enum": ["change_of_mind", "damaged"]},
            "condition": {"type": "string", "enum": ["new", "used"], "description": "'used' if used or not in original packaging"},
            "description": {"type": "string", "description": "Customer's description of the damage (required for damaged)"},
            "item_seqs": {"type": "array", "items": {"type": "integer"}, "description": "Items being returned; omit for the whole order"},
        },
        "required": ["order_id", "reason"],
    },
}


def _verdict(decision, clauses, amount=0, reasoning="", needs_info=None, **extra):
    return {"recommended_decision": decision, "clause_ids": sort_clauses(clauses), "refund_amount_minor": int(amount),
            "reasoning": reasoning, "needs_info": needs_info or [], **extra}


def compute(session, order_id: str, *, reason: str = "change_of_mind", condition: str = "new", description: str = "",
            item_seqs=None, injection_blocking: bool = False, exclude_return_id: int | None = None) -> dict:
    order = session.get(Order, order_id)
    cust = session.get(Customer, order.customer_id)
    all_items = list(session.scalars(select(OrderItem).where(OrderItem.order_id == order_id).order_by(OrderItem.seq)))
    days = (now().date() - order.delivered_ts.date()).days
    reason = "damaged" if reason == "damaged" else "change_of_mind"
    condition = "used" if condition == "used" else "new"
    extra = {"order_id": order_id, "days_since_delivery": days, "reason": reason, "condition": condition}

    if rules.has_open_dispute(session, order_id):
        return _verdict("DENY", ["§3.3"], 0, "An open dispute/chargeback blocks refunds on this order.", **extra)

    held = set()
    for r in session.scalars(select(ReturnRequest).where(ReturnRequest.order_id == order_id)):
        if r.state not in ("DENIED", "CLOSED") and r.id != exclude_return_id:
            held.update(r.item_seqs or [])
    chosen = [i for i in all_items if (item_seqs is None or i.seq in item_seqs) and i.seq not in held]
    if not chosen:
        return _verdict("DENY", ["§4.4"], 0, "The selected item(s) already have an active or completed return/refund.", **extra)

    base_clauses, partial_exclusion = [], False
    if reason != "damaged":
        returnable = [i for i in chosen if i.category not in settings.final_sale_categories]
        if not returnable:
            return _verdict("DENY", ["§1.2"], 0, "Final-sale/perishable categories are not returnable.", **extra)
        partial_exclusion = len(returnable) < len(chosen)
        chosen = returnable

    if reason == "damaged":
        if len((description or "").strip()) < 10:
            return _verdict("DENY", ["§2.1"], 0, "A description of the damage is required before a damaged-item refund.",
                            ["damage_description"], **extra)
        if days > settings.defect_window_days:
            return _verdict("DENY", ["§2.1"], 0, f"Delivered {days} days ago; defects are covered for {settings.defect_window_days} days.", **extra)
        base_clauses = ["§2.1"]
    else:
        if days > settings.return_window_days:
            return _verdict("DENY", ["§1.1"], 0, f"Delivered {days} days ago; returns are accepted within {settings.return_window_days} days.", **extra)
        base_clauses = ["§1.1", "§4.3"] + (["§2.2"] if condition == "used" else [])
    if partial_exclusion:
        base_clauses.append("§1.2")

    bd = compute_refund_breakdown(reason, condition, sum(i.price_minor for i in chosen), sum(i.freight_minor for i in chosen))
    headroom = order.paid_minor - rules.active_refunded_minor(session, order_id)
    amount = min(bd["refund_minor"], headroom)
    if amount <= 0:
        return _verdict("DENY", ["§4.4"], 0, "Total refunds on the order would exceed the amount paid.", **extra)

    escal = []
    if rules.recent_refund_count(session, cust.unique_id) >= settings.velocity_count:
        escal.append("§3.2")
    if amount > settings.high_value_minor:
        escal.append("§3.1")
    if injection_blocking:
        escal.append("§4.2")
    extra.update(item_seqs=[i.seq for i in chosen], breakdown=bd, max_refundable_minor=amount)
    if escal:
        return _verdict("ESCALATE", base_clauses + escal, amount, "Requires human review: " + ", ".join(escal), **extra)
    return _verdict("APPROVE", base_clauses + ["§4.1"], amount, "All policy conditions are satisfied.", **extra)


def run(ctx, session, order_id: str, reason: str = "change_of_mind", condition: str = "new", description: str = "",
        item_seqs=None) -> dict:
    if ctx.verified_order_id != order_id:
        return {"error": "not_verified", "message": "Identity must be verified (order ID + email) before eligibility can be checked."}
    result = compute(session, order_id, reason=reason, condition=condition, description=description or "",
                     item_seqs=item_seqs, injection_blocking=ctx.injection_blocking)
    ctx.last_eligibility = {**result, "claim": {"reason": reason, "condition": condition, "description": description or "",
                                                "item_seqs": item_seqs}}
    return result
