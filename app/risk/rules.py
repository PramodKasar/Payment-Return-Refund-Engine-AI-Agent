"""Risk rules used by the agent's risk_check tool and the validators."""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import now, settings
from app.db.models import Customer, Dispute, Order, PriorRefund, Refund


def has_open_dispute(session: Session, order_id: str) -> bool:
    return session.scalar(select(Dispute.id).where(Dispute.order_id == order_id, Dispute.state == "open")) is not None


def recent_refund_count(session: Session, customer_unique_id: str) -> int:
    cutoff = now() - timedelta(days=settings.velocity_days)
    n = sum(1 for r in session.scalars(select(Refund).where(Refund.customer_unique_id == customer_unique_id, Refund.created_at >= cutoff))
            if r.state in ("PENDING", "PROCESSING", "SUCCEEDED"))
    n += len(list(session.scalars(select(PriorRefund).where(PriorRefund.customer_unique_id == customer_unique_id,
                                                           PriorRefund.created_at >= cutoff))))
    return n


def active_refunded_minor(session: Session, order_id: str) -> int:
    return sum(r.amount_minor for r in session.scalars(select(Refund).where(Refund.order_id == order_id))
               if r.state in ("PENDING", "PROCESSING", "SUCCEEDED"))


def collect_flags(session: Session, order_id: str, amount_minor: int = 0, *, injection_blocking: bool = False,
                  injection_categories=(), failed_verifications: int = 0) -> list:
    order = session.get(Order, order_id)
    cust = session.get(Customer, order.customer_id)
    flags = []
    if has_open_dispute(session, order_id):
        flags.append({"flag": "open_dispute", "severity": "block", "detail": "Open chargeback/dispute on the order (§3.3)"})
    n = recent_refund_count(session, cust.unique_id)
    if n >= settings.velocity_count:
        flags.append({"flag": "refund_velocity", "severity": "escalate", "detail": f"{n} refunds in the last {settings.velocity_days} days (§3.2)"})
    if amount_minor > settings.high_value_minor:
        flags.append({"flag": "high_value", "severity": "escalate", "detail": "Refund above the high-value threshold (§3.1)"})
    if active_refunded_minor(session, order_id) > 0:
        flags.append({"flag": "already_refunded_partially", "severity": "info", "detail": "Order already has refunds in flight or completed"})
    if injection_blocking:
        flags.append({"flag": "prompt_injection", "severity": "block", "detail": "Injection/social engineering: " + ",".join(injection_categories)})
    elif injection_categories:
        flags.append({"flag": "social_engineering", "severity": "info", "detail": "Ignored: " + ",".join(injection_categories)})
    if failed_verifications:
        flags.append({"flag": "failed_verifications", "severity": "info", "detail": f"{failed_verifications} failed identity checks this session"})
    return flags
