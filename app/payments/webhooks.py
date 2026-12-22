"""Gateway webhook handling: signature check, dedupe by event_id, per-refund in-order application.

* duplicates  -> recorded once, later copies return {"status": "duplicate"}
* out of order -> events carry a per-refund `seq`; an event is applied only when seq == last_applied + 1,
                  earlier arrivals wait in the table and are drained as soon as the gap is filled
* stale       -> seq <= last_applied is marked ignored_stale
"""
from __future__ import annotations

import json

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.core.state_machine import IllegalTransition
from app.db.models import Refund, WebhookEvent
from app.disputes import chargebacks
from app.payments import refund_service as rs
from app.payments.gateway_base import InvalidSignature, verify_signature


def handle_webhook(session: Session, raw_body: bytes, signature: str | None, secret: str | None = None) -> dict:
    verify_signature(secret or settings.gateway_secret, raw_body, signature)
    payload = json.loads(raw_body)
    event_id, type_ = payload["event_id"], payload["type"]
    if session.scalar(select(WebhookEvent.id).where(WebhookEvent.event_id == event_id)) is not None:
        return {"status": "duplicate", "event_id": event_id}
    if type_.startswith("chargeback."):
        session.add(WebhookEvent(event_id=event_id, type=type_, seq=0, payload=payload, state="applied"))
        d = chargebacks.open_chargeback(session, payload["order_id"], int(payload["amount_minor"]), source_event_id=event_id)
        return {"status": "applied", "event_id": event_id, "dispute_id": d.id}
    refund = session.get(Refund, payload["refund_id"]) if payload.get("refund_id") else None
    ev = WebhookEvent(event_id=event_id, type=type_, gateway_ref=payload.get("gateway_ref"), refund_id=refund.id if refund else None,
                      seq=int(payload.get("seq", 0)), payload=payload, state="received")
    session.add(ev)
    try:
        session.flush()
    except IntegrityError:  # concurrent duplicate delivery
        session.rollback()
        return {"status": "duplicate", "event_id": event_id}
    if refund is None:
        ev.state = "ignored"
        return {"status": "ignored_unknown_refund", "event_id": event_id}
    if refund.gateway_ref is None:
        refund.gateway_ref = payload.get("gateway_ref")
    elif payload.get("gateway_ref") and payload["gateway_ref"] != refund.gateway_ref:
        ev.state = "ignored"  # event from a superseded gateway attempt (older key generation)
        return {"status": "ignored_old_generation", "event_id": event_id}
    applied = drain(session, refund)
    return {"status": ev.state, "event_id": event_id, "applied": applied}


def _apply(session: Session, refund: Refund, ev: WebhookEvent) -> bool:
    """Returns True when a new gateway attempt (key generation) was started, which restarts event sequencing."""
    t = ev.type
    if t == "refund.succeeded":
        rs.succeed_refund(session, refund)
    elif t == "refund.failed":
        # definitive gateway failure: retry with a fresh idempotency generation until attempts are exhausted
        if refund.state == "PENDING":
            rs.set_refund_state(refund, "PROCESSING")
        if refund.attempts < settings.retry_max_attempts:
            rs.set_refund_state(refund, "PENDING")
            refund.key_generation += 1
            refund.gateway_ref = None
            refund.last_error = "gateway reported failure; will retry"
            return True
        else:
            rs.fail_refund(session, refund, "gateway failed the refund repeatedly")
    elif t == "refund.reversed":
        rs.reverse_refund(session, refund)
    else:
        raise IllegalTransition(f"unknown event type {t}")
    return False


def drain(session: Session, refund: Refund) -> int:
    """Apply every consecutive unapplied event (ordered by seq)."""
    applied = 0
    while True:
        pending = list(session.scalars(select(WebhookEvent).where(WebhookEvent.refund_id == refund.id, WebhookEvent.state == "received")
                                       .order_by(WebhookEvent.seq, WebhookEvent.id)))
        progressed = False
        for ev in pending:
            if ev.seq <= refund.last_event_seq:
                ev.state = "ignored_stale"
                progressed = True
            elif ev.seq == refund.last_event_seq + 1:
                new_generation = False
                try:
                    new_generation = _apply(session, refund, ev)
                    ev.state = "applied"
                except IllegalTransition:
                    ev.state = "ignored"
                refund.last_event_seq = 0 if new_generation else ev.seq
                applied += 1
                progressed = True
                break
        if not progressed:
            return applied
