"""Refund creation + processing. Money moves only through this module (and the webhook handler)."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import now, settings
from app.core import ledger
from app.core.money import allocate_capped, require_minor
from app.core.state_machine import (ACTIVE_REFUND_STATES, IllegalTransition, next_refund_state, next_return_state)
from app.db.models import Customer, DeadLetter, Escalation, Order, Payment, Refund, ReturnRequest
from app.payments.gateway_base import GatewayDeclined, GatewayError, PaymentGateway
from app.payments.retry import RetryPolicy
from app.risk import rules

# refund-to-original-method priority: card/debit are reversible instantly, boleto needs bank details, voucher last
_TYPE_PRIORITY = {"credit_card": 0, "debit_card": 1, "boleto": 2, "voucher": 3}


class RefundError(Exception):
    code = "refund_error"


class RefundLimitExceeded(RefundError):
    code = "limit_exceeded"


class RefundBlocked(RefundError):
    code = "blocked"


class ConcurrentModification(RefundError):
    code = "concurrent_modification"


def _bump_order_version(session: Session, order: Order) -> None:
    """Optimistic concurrency token: only one writer can advance the version from a given value."""
    res = session.execute(update(Order).where(Order.id == order.id, Order.version == order.version).values(version=order.version + 1))
    if res.rowcount != 1:
        raise ConcurrentModification(f"order {order.id} was modified concurrently")
    order.version += 1


def allocate_to_payments(session: Session, order_id: str, amount: int) -> list:
    """Split a refund across the order's original payments (never beyond what each payment captured)."""
    pays = sorted(session.scalars(select(Payment).where(Payment.order_id == order_id)), key=lambda p: (_TYPE_PRIORITY.get(p.type, 9), p.seq))
    used = {p.seq: 0 for p in pays}
    for r in session.scalars(select(Refund).where(Refund.order_id == order_id)):
        if r.state in ACTIVE_REFUND_STATES:
            for a in r.allocations or []:
                used[a["payment_seq"]] = used.get(a["payment_seq"], 0) + a["amount_minor"]
    parts = allocate_capped(amount, [p.value_minor - used[p.seq] for p in pays])
    return [{"payment_seq": p.seq, "type": p.type, "installments": p.installments, "amount_minor": a}
            for p, a in zip(pays, parts) if a > 0]


def create_refund(session: Session, *, order_id: str, amount_minor: int, return_id: int | None = None, note: str = "") -> Refund:
    """Validates invariants and creates a PENDING refund plus the ledger reservation. Caller commits."""
    require_minor(amount_minor)
    order = session.get(Order, order_id)
    if order is None:
        raise RefundBlocked("unknown order")
    if amount_minor <= 0:
        raise RefundLimitExceeded("refund amount must be positive")
    _bump_order_version(session, order)
    if rules.has_open_dispute(session, order_id):
        raise RefundBlocked("open dispute/chargeback blocks refunds (§3.3)")
    already = rules.active_refunded_minor(session, order_id)
    if already + amount_minor > order.paid_minor:
        raise RefundLimitExceeded(f"refunds would exceed amount paid ({already + amount_minor} > {order.paid_minor})")
    if amount_minor > settings.max_refund_minor:
        raise RefundLimitExceeded("amount exceeds the hard per-refund cap")
    cust = session.get(Customer, order.customer_id)
    refund = Refund(order_id=order_id, return_id=return_id, customer_unique_id=cust.unique_id, amount_minor=amount_minor,
                    state="PENDING", allocations=allocate_to_payments(session, order_id, amount_minor), note=note[:200])
    session.add(refund)
    session.flush()
    ledger.record_sale(session, order_id, order.paid_minor)
    ledger.reserve_refund(session, refund)
    return refund


def refund_dict(r: Refund) -> dict:
    return {"id": r.id, "order_id": r.order_id, "return_id": r.return_id, "amount_minor": r.amount_minor, "state": r.state,
            "allocations": r.allocations, "gateway_ref": r.gateway_ref, "attempts": r.attempts, "dead_lettered": r.dead_lettered,
            "last_error": r.last_error}


# ---- state helpers ---------------------------------------------------------------------------
def set_refund_state(refund: Refund, target: str) -> None:
    refund.state = next_refund_state(refund.state, target)
    refund.version += 1


def advance_return_on_refund(session: Session, refund: Refund) -> None:
    ret = session.get(ReturnRequest, refund.return_id) if refund.return_id else None
    if ret and ret.state == "RECEIVED":
        ret.state = next_return_state(ret.state, "REFUNDED")


def _to_manual_review(session: Session, refund: Refund, reason: str) -> None:
    refund.dead_lettered = True
    session.add(DeadLetter(refund_id=refund.id, reason=reason[:500], attempts=refund.attempts))
    session.add(Escalation(kind="payment_failure", order_id=refund.order_id, return_id=refund.return_id, refund_id=refund.id,
                           amount_minor=refund.amount_minor, reasoning=f"Refund {refund.id} could not be completed: {reason}",
                           risk_flags=[{"flag": "payment_failure", "severity": "review", "detail": reason[:200]}]))


def fail_refund(session: Session, refund: Refund, reason: str, *, dead_letter: bool = True) -> None:
    set_refund_state(refund, "FAILED")
    refund.last_error = reason[:500]
    ledger.release_refund(session, refund)
    if dead_letter:
        _to_manual_review(session, refund, reason)


def succeed_refund(session: Session, refund: Refund) -> None:
    if refund.state == "PENDING":
        set_refund_state(refund, "PROCESSING")  # webhook beat the worker's bookkeeping
    set_refund_state(refund, "SUCCEEDED")
    ledger.settle_refund(session, refund)
    advance_return_on_refund(session, refund)


def reverse_refund(session: Session, refund: Refund) -> None:
    set_refund_state(refund, "REVERSED")
    ledger.reverse_settled_refund(session, refund)
    _to_manual_review(session, refund, "Gateway reversed a previously successful refund")


# ---- worker step -----------------------------------------------------------------------------
def process_refund(session_factory, refund_id: int, gateway: PaymentGateway, policy: RetryPolicy | None = None) -> str:
    """One processing attempt. No DB transaction is held across the gateway call."""
    policy = policy or RetryPolicy()
    with session_factory() as s:  # txn 1: claim
        r = s.get(Refund, refund_id)
        if r is None or r.state != "PENDING" or (r.next_attempt_at and r.next_attempt_at > now()):
            return "skipped"
        ret = s.get(ReturnRequest, r.return_id) if r.return_id else None
        if ret is not None and ret.state == "LABEL_ISSUED" and settings.auto_receive:
            ret.state = next_return_state(ret.state, "RECEIVED")  # simulated carrier scan
        elif ret is not None and ret.state != "RECEIVED":
            return "awaiting_receipt"
        set_refund_state(r, "PROCESSING")
        r.attempts += 1
        key, args = r.gateway_idempotency_key, dict(order_id=r.order_id, refund_id=r.id, amount_minor=r.amount_minor, allocations=r.allocations)
    try:
        ack = gateway.submit_refund(idempotency_key=key, **args)
    except GatewayDeclined as exc:
        with session_factory() as s:
            r = s.get(Refund, refund_id)
            if r.state == "PROCESSING":
                fail_refund(s, r, f"declined: {exc}")
        return "declined"
    except GatewayError as exc:  # includes timeouts (ambiguous) - retry with the SAME idempotency key
        with session_factory() as s:
            r = s.get(Refund, refund_id)
            if r.state != "PROCESSING":
                return r.state.lower()   # a webhook already resolved it
            r.last_error = str(exc)[:500]
            if policy.exhausted(r.attempts):
                fail_refund(s, r, f"retries exhausted after {r.attempts} attempts: {exc}")
                return "dead_lettered"
            set_refund_state(r, "PENDING")
            r.next_attempt_at = now() + policy.next_attempt_delta(r.attempts)
        return "retry_scheduled"
    with session_factory() as s:  # txn 2: record ack
        r = s.get(Refund, refund_id)
        r.gateway_ref = ack.gateway_ref
    return "submitted"


def create_refund_idempotent(session: Session, key: str | None, *, order_id: str, amount_minor: int,
                             return_id: int | None = None, note: str = "") -> tuple:
    """Idempotent refund creation. Returns (response, replayed). Same key + payload -> original response."""
    from app.core.idempotency import execute_once

    payload = {"order_id": order_id, "amount_minor": amount_minor, "return_id": return_id}
    return execute_once(session, key, "refunds.create", payload,
                        lambda: refund_dict(create_refund(session, order_id=order_id, amount_minor=amount_minor,
                                                          return_id=return_id, note=note)))
