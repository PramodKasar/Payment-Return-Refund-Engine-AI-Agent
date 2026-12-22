"""order_lookup: identity verification (order ID + email). Reveals nothing unless BOTH match (§4.2)."""
from __future__ import annotations

from sqlalchemy import select

from app.config import now
from app.db.models import Customer, Order, OrderItem, Payment, ReturnRequest
from app.guardrails.limits import check_verification_lockout

SCHEMA = {
    "name": "order_lookup",
    "description": "Verify the customer's identity with their order ID and the email on the order, and return the order summary. "
                   "Returns nothing about the order unless both match.",
    "input_schema": {"type": "object", "properties": {"order_id": {"type": "string"}, "email": {"type": "string"}},
                     "required": ["order_id", "email"]},
}
_GENERIC_FAIL = "We couldn't verify those details. Please double-check the order ID and the email used for the order."


def run(ctx, session, order_id: str, email: str) -> dict:
    lock = check_verification_lockout(ctx)
    if not lock.passed:
        return {"verified": False, "locked": True, "message": "Too many failed attempts in this session. Please start a new session or contact support."}
    oid, em = (order_id or "").strip().lower(), (email or "").strip().lower()
    order = session.get(Order, oid) if oid else None
    cust = session.get(Customer, order.customer_id) if order else None
    if order is None or cust is None or cust.email.lower() != em:
        ctx.failed_verifications += 1
        return {"verified": False, "message": _GENERIC_FAIL}   # identical response: no order/email enumeration
    ctx.failed_verifications = 0
    ctx.verified_order_id, ctx.verified_customer_unique_id = order.id, cust.unique_id
    items = list(session.scalars(select(OrderItem).where(OrderItem.order_id == order.id).order_by(OrderItem.seq)))
    pays = list(session.scalars(select(Payment).where(Payment.order_id == order.id).order_by(Payment.seq)))
    rets = list(session.scalars(select(ReturnRequest).where(ReturnRequest.order_id == order.id)))
    return {"verified": True, "order": {
        "order_id": order.id, "status": order.status, "delivered_on": order.delivered_ts.date().isoformat(),
        "days_since_delivery": (now().date() - order.delivered_ts.date()).days,
        "items": [{"seq": i.seq, "category": i.category, "price_minor": i.price_minor, "freight_minor": i.freight_minor} for i in items],
        "paid_minor": order.paid_minor,
        "payments": [{"type": p.type, "installments": p.installments, "amount_minor": p.value_minor} for p in pays],
        "returns": [{"return_id": r.id, "state": r.state, "item_seqs": r.item_seqs} for r in rets]}}
