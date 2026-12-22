"""Read-only analytics + lookup queries over the Olist-derived tables (all money in integer centavos)."""
from __future__ import annotations

from sqlalchemy import func, select, text

from app.audit.logger import mask_email
from app.db.models import (AuditLog, Customer, Dispute, Order, OrderItem, Payment, Refund, Review, ReturnRequest)


def _rows(s, sql: str, **params) -> list:
    return [dict(r._mapping) for r in s.execute(text(sql), params)]


def overview(s) -> dict:
    kpi = _rows(s, """SELECT COUNT(*) AS orders, COALESCE(SUM(paid_minor),0) AS gmv_minor, COALESCE(AVG(paid_minor),0) AS aov_minor,
                      COALESCE(AVG((julianday(delivered_ts)-julianday(purchase_ts))),0) AS avg_delivery_days FROM orders""")[0]
    kpi["customers"] = s.scalar(select(func.count(func.distinct(Customer.unique_id)))) or 0
    kpi["items"] = s.scalar(select(func.count()).select_from(OrderItem)) or 0
    kpi["avg_review"] = round(s.scalar(select(func.avg(Review.score))) or 0, 2)
    kpi["aov_minor"], kpi["avg_delivery_days"] = int(kpi["aov_minor"]), round(kpi["avg_delivery_days"], 1)
    monthly = _rows(s, """SELECT strftime('%Y-%m', purchase_ts) AS month, COUNT(*) AS orders, SUM(paid_minor) AS revenue_minor
                          FROM orders WHERE rebased = 0 AND purchase_ts IS NOT NULL GROUP BY month ORDER BY month""")
    categories = _rows(s, """SELECT category, COUNT(DISTINCT order_id) AS orders, SUM(price_minor) AS revenue_minor FROM order_items
                             GROUP BY category ORDER BY revenue_minor DESC LIMIT 12""")
    payments = _rows(s, "SELECT type, COUNT(*) AS payments, SUM(value_minor) AS value_minor FROM payments GROUP BY type ORDER BY value_minor DESC")
    scores = _rows(s, "SELECT score, COUNT(*) AS reviews FROM reviews GROUP BY score ORDER BY score")
    states = _rows(s, """SELECT c.state AS state, COUNT(*) AS orders, ROUND(AVG(julianday(o.delivered_ts)-julianday(o.purchase_ts)),1) AS avg_delivery_days
                         FROM orders o JOIN customers c ON c.id = o.customer_id WHERE o.rebased = 0 GROUP BY c.state ORDER BY orders DESC LIMIT 10""")
    unhappy = _rows(s, """SELECT i.category AS category, COUNT(DISTINCT o.id) AS orders,
                          ROUND(100.0 * SUM(CASE WHEN r.score <= 2 THEN 1 ELSE 0 END) / COUNT(*), 1) AS low_score_pct
                          FROM orders o JOIN order_items i ON i.order_id = o.id JOIN reviews r ON r.order_id = o.id
                          GROUP BY i.category HAVING COUNT(DISTINCT o.id) >= 25 ORDER BY low_score_pct DESC LIMIT 10""")
    return {"kpis": kpi, "monthly": monthly, "categories": categories, "payments": payments, "scores": scores, "states": states,
            "dissatisfaction": unhappy}


def search_orders(s, q: str, limit: int = 25) -> list:
    q = (q or "").strip().lower()
    stmt = select(Order, Customer).join(Customer, Customer.id == Order.customer_id).order_by(Order.id).limit(limit)
    if q:
        like = f"{q}%"
        stmt = stmt.where((Order.id.like(like)) | (Customer.email.like(f"{q}%")) | (Customer.city.like(f"{q}%")) | (Customer.unique_id.like(like)))
    out = []
    for o, c in s.execute(stmt):
        out.append({"order_id": o.id, "email": mask_email(c.email), "city": c.city, "state": c.state, "paid_minor": o.paid_minor,
                    "delivered_on": o.delivered_ts.date().isoformat() if o.delivered_ts else None})
    return out


def order_detail(s, order_id: str) -> dict | None:
    o = s.get(Order, order_id)
    if o is None:
        return None
    c = s.get(Customer, o.customer_id)
    items = list(s.scalars(select(OrderItem).where(OrderItem.order_id == order_id).order_by(OrderItem.seq)))
    pays = list(s.scalars(select(Payment).where(Payment.order_id == order_id).order_by(Payment.seq)))
    rev = s.get(Review, order_id)
    rets = list(s.scalars(select(ReturnRequest).where(ReturnRequest.order_id == order_id).order_by(ReturnRequest.id)))
    refs = list(s.scalars(select(Refund).where(Refund.order_id == order_id).order_by(Refund.id)))
    disputes = list(s.scalars(select(Dispute).where(Dispute.order_id == order_id)))
    return {
        "order_id": o.id, "status": o.status, "customer": {"email": mask_email(c.email), "city": c.city, "state": c.state},
        "purchased": o.purchase_ts.isoformat() if o.purchase_ts else None, "delivered": o.delivered_ts.isoformat() if o.delivered_ts else None,
        "rebased": o.rebased, "items_total_minor": o.items_total_minor, "freight_minor": o.freight_minor, "paid_minor": o.paid_minor,
        "items": [{"seq": i.seq, "category": i.category, "price_minor": i.price_minor, "freight_minor": i.freight_minor} for i in items],
        "payments": [{"seq": p.seq, "type": p.type, "installments": p.installments, "value_minor": p.value_minor} for p in pays],
        "review": None if rev is None else {"score": rev.score, "title": rev.title, "comment": rev.comment},
        "returns": [{"id": r.id, "state": r.state, "reason": r.reason, "refund_amount_minor": r.refund_amount_minor, "clause_ids": r.clause_ids} for r in rets],
        "refunds": [{"id": r.id, "state": r.state, "amount_minor": r.amount_minor} for r in refs],
        "disputes": [{"id": d.id, "state": d.state, "amount_minor": d.amount_minor} for d in disputes],
    }


def recent_refunds(s, limit: int = 100) -> list:
    return [{"id": r.id, "order_id": r.order_id, "amount_minor": r.amount_minor, "state": r.state, "attempts": r.attempts,
             "dead_lettered": r.dead_lettered, "created_at": r.created_at.isoformat(timespec="seconds"), "note": r.note}
            for r in s.scalars(select(Refund).order_by(Refund.id.desc()).limit(limit))]


def recent_audit(s, limit: int = 100) -> list:
    return [{"id": a.id, "ts": a.ts.isoformat(timespec="seconds"), "event": a.event, "decision": a.decision, "order_id": a.order_id,
             "clause_ids": a.clause_ids, "reasoning": (a.reasoning or "")[:240], "risk_flags": [f.get("flag") if isinstance(f, dict) else f for f in (a.risk_flags or [])],
             "guardrails_failed": [g.get("name") for g in (a.guardrails or []) if isinstance(g, dict) and not g.get("passed", True)]}
            for a in s.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(limit))]


def review_sample(s, limit: int = 12, max_score: int = 2) -> list:
    rows = s.execute(text("""SELECT r.rowid AS rid, r.order_id AS order_id, r.score AS score, r.comment AS comment,
                             (SELECT category FROM order_items WHERE order_id = r.order_id ORDER BY seq LIMIT 1) AS category
                             FROM reviews r WHERE r.score <= :ms AND LENGTH(TRIM(r.comment)) > 15 ORDER BY r.order_id LIMIT :n"""),
                     {"ms": max_score, "n": limit})
    return [{"id": i, "order_id": r.order_id, "score": r.score, "comment": r.comment, "category": r.category or ""} for i, r in enumerate(rows)]
