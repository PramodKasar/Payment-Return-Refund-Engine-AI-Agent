"""Chargebacks: an open dispute blocks further refunds, cancels refunds not yet sent, and - if money
was already refunded - records the loss once and flags the order for human review (double-loss guard)."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import now
from app.core import ledger
from app.db.models import Dispute, Escalation, Order, Refund
from app.payments import refund_service as rs


def open_chargeback(session: Session, order_id: str, amount_minor: int, source_event_id: str | None = None) -> Dispute:
    if session.get(Order, order_id) is None:
        raise ValueError("unknown order")
    if source_event_id:
        dup = session.scalar(select(Dispute).where(Dispute.source_event_id == source_event_id))
        if dup:
            return dup
    refunds = list(session.scalars(select(Refund).where(Refund.order_id == order_id)))
    refunded = sum(r.amount_minor for r in refunds if r.state == "SUCCEEDED")
    d = Dispute(order_id=order_id, amount_minor=amount_minor, state="open", source_event_id=source_event_id)
    session.add(d)
    session.flush()
    for r in refunds:  # stop money that has not left yet
        if r.state == "PENDING":
            rs.fail_refund(session, r, "cancelled: chargeback opened on order", dead_letter=False)
    ledger.record_chargeback_loss(session, d.id, order_id, amount_minor)
    d.loss_minor = amount_minor
    if refunded > 0:
        d.double_loss_minor = min(refunded, amount_minor)
        d.flagged_for_review = True
        session.add(Escalation(kind="chargeback", order_id=order_id, amount_minor=d.double_loss_minor,
                               reasoning=(f"Chargeback of {amount_minor} received after {refunded} was already refunded; "
                                          f"potential double loss {d.double_loss_minor}. Recover from the processor or dispute."),
                               risk_flags=[{"flag": "chargeback_after_refund", "severity": "review", "detail": f"double loss {d.double_loss_minor}"}]))
    return d


def resolve_chargeback(session: Session, dispute_id: int, won: bool) -> Dispute:
    d = session.get(Dispute, dispute_id)
    d.state, d.resolved_at = ("won" if won else "lost"), now()
    return d
