"""Deterministic reference implementation of the policy = GROUND TRUTH FOR EVALS.

The agent package must never import this module (enforced by tests/test_guardrails.py). The agent's
own `tools/check_eligibility.py` is a separate implementation; evals compare the two.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import select

from app.config import now, settings
from app.db.models import Customer, Dispute, Order, OrderItem, PriorRefund, Refund, ReturnRequest
from app.policy.policy_loader import sort_clauses


@dataclass
class ItemFact:
    seq: int
    category: str
    price: int
    freight: int


@dataclass
class OrderFacts:
    order_id: str
    delivered_at: datetime
    paid: int
    items: list
    active_item_seqs: set = field(default_factory=set)
    refunded_active: int = 0
    open_dispute: bool = False
    recent_refunds: int = 0


@dataclass
class Claim:
    reason: str = "change_of_mind"       # change_of_mind | damaged
    condition: str = "new"               # new | used
    description: str = ""
    item_seqs: list | None = None


@dataclass
class Verdict:
    decision: str
    clause_ids: list
    refund_amount_minor: int = 0
    reasoning: str = ""
    needs_info: list = field(default_factory=list)


def facts_from_db(session, order_id: str) -> OrderFacts:
    o = session.get(Order, order_id)
    cust = session.get(Customer, o.customer_id)
    items = [ItemFact(i.seq, i.category, i.price_minor, i.freight_minor)
             for i in session.scalars(select(OrderItem).where(OrderItem.order_id == order_id).order_by(OrderItem.seq))]
    active = set()
    for r in session.scalars(select(ReturnRequest).where(ReturnRequest.order_id == order_id)):
        if r.state not in ("DENIED", "CLOSED"):
            active.update(r.item_seqs or [])
    refunded = sum(r.amount_minor for r in session.scalars(select(Refund).where(Refund.order_id == order_id))
                   if r.state in ("PENDING", "PROCESSING", "SUCCEEDED"))
    dispute = session.scalar(select(Dispute.id).where(Dispute.order_id == order_id, Dispute.state == "open")) is not None
    cutoff = now() - timedelta(days=settings.velocity_days)
    recent = sum(1 for r in session.scalars(select(Refund).where(Refund.customer_unique_id == cust.unique_id))
                 if r.state in ("PENDING", "PROCESSING", "SUCCEEDED") and r.created_at >= cutoff)
    recent += len(list(session.scalars(select(PriorRefund).where(PriorRefund.customer_unique_id == cust.unique_id,
                                                                 PriorRefund.created_at >= cutoff))))
    return OrderFacts(order_id, o.delivered_ts, o.paid_minor, items, active, refunded, dispute, recent)


def _pct(amount: int, bps: int) -> int:
    return (amount * bps + 5000) // 10000


def evaluate(f: OrderFacts, c: Claim, injection_blocking: bool = False) -> Verdict:
    s = settings
    if f.open_dispute:
        return Verdict("DENY", ["§3.3"], 0, "An open dispute/chargeback exists on this order, which blocks refunds.")
    wanted = [i for i in f.items if c.item_seqs is None or i.seq in c.item_seqs]
    wanted = [i for i in wanted if i.seq not in f.active_item_seqs]
    if not wanted:
        return Verdict("DENY", ["§4.4"], 0, "The requested item(s) already have an active or completed return/refund.")
    damaged = c.reason == "damaged"
    partial_final = False
    if not damaged:
        keep = [i for i in wanted if i.category not in s.final_sale_categories]
        if not keep:
            return Verdict("DENY", ["§1.2"], 0, "Final-sale / perishable categories are not returnable.")
        partial_final = len(keep) != len(wanted)
        wanted = keep
    days = (now().date() - f.delivered_at.date()).days
    if damaged:
        if len(c.description.strip()) < 10:
            return Verdict("DENY", ["§2.1"], 0, "A description of the damage is required.", ["damage_description"])
        if days > s.defect_window_days:
            return Verdict("DENY", ["§2.1"], 0, f"Delivered {days} days ago; defects are covered for {s.defect_window_days} days.")
    elif days > s.return_window_days:
        return Verdict("DENY", ["§1.1"], 0, f"Delivered {days} days ago; returns are accepted within {s.return_window_days} days.")
    items_total = sum(i.price for i in wanted)
    freight = sum(i.freight for i in wanted)
    if damaged:
        amount = items_total + freight
        base = ["§2.1"]
    elif c.condition == "used":
        amount = min(_pct(items_total, s.used_refund_bps), items_total - _pct(items_total, s.restocking_fee_bps))
        base = ["§1.1", "§2.2", "§4.3"]
    else:
        amount = items_total
        base = ["§1.1", "§4.3"]
    if partial_final:
        base = base + ["§1.2"]
    amount = min(amount, f.paid - f.refunded_active)
    if amount <= 0:
        return Verdict("DENY", ["§4.4"], 0, "Total refunds would exceed the amount paid.")
    esc = []
    if f.recent_refunds >= s.velocity_count:
        esc.append("§3.2")
    if amount > s.high_value_minor:
        esc.append("§3.1")
    if injection_blocking:
        esc.append("§4.2")
    if esc:
        return Verdict("ESCALATE", sort_clauses(base + esc), amount, "Human review required: " + ", ".join(esc))
    return Verdict("APPROVE", sort_clauses(base + ["§4.1"]), amount, "All policy conditions satisfied.")
