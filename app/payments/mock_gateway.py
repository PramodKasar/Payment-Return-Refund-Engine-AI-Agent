"""Mock payment gateway with its own books (gateway_refunds / gateway_events tables).

Behaviours: idempotent submit, random transient errors / timeouts (before AND after recording), permanent
declines, asynchronous settlement, HMAC-signed webhooks delivered duplicated and out of order.
Rates are basis points (10000 = 100%).
"""
from __future__ import annotations

import json
import random
import uuid
from typing import Callable

from sqlalchemy import select

from app.config import now, settings
from app.db import database
from app.db.models import GatewayEvent, GatewayRefund
from app.payments.gateway_base import (GatewayAck, GatewayDeclined, GatewayError, GatewayTimeout, PaymentGateway,
                                       sign_payload)


class MockGateway(PaymentGateway):
    def __init__(self, secret: str | None = None, seed: int | None = None, **rates):
        self.secret = secret or settings.gateway_secret
        self.rng = random.Random(seed)
        self.rates = rates  # optional per-instance overrides, e.g. timeout_bps=10000

    def _hit(self, name: str) -> bool:
        bps = self.rates.get(name, getattr(settings, f"gateway_{name}"))
        return bps > 0 and self.rng.randrange(10000) < bps

    # ---- API surface -------------------------------------------------------------------------
    def submit_refund(self, *, idempotency_key, order_id, refund_id, amount_minor, allocations) -> GatewayAck:
        if self._hit("error_bps"):
            raise GatewayError("gateway 503")
        if self._hit("timeout_bps") and self.rng.random() < 0.5:
            raise GatewayTimeout("timeout before processing")           # nothing recorded
        with database.session_scope() as s:
            existing = s.scalar(select(GatewayRefund).where(GatewayRefund.idempotency_key == idempotency_key))
            if existing is None:
                if self._hit("decline_bps"):
                    raise GatewayDeclined("refund declined by issuer")
                existing = GatewayRefund(gateway_ref="gw_re_" + uuid.uuid4().hex[:16], idempotency_key=idempotency_key,
                                         order_id=order_id, refund_id=refund_id, amount_minor=amount_minor, status="pending")
                s.add(existing)
            ack = GatewayAck(existing.gateway_ref, existing.status)
        if self._hit("timeout_bps"):
            raise GatewayTimeout("timeout AFTER processing (response lost)")  # recorded, caller never saw the ack
        return ack

    def get_refund(self, gateway_ref):
        with database.session_scope() as s:
            g = s.scalar(select(GatewayRefund).where(GatewayRefund.gateway_ref == gateway_ref))
            return None if g is None else _row(g)

    def list_refunds(self):
        with database.session_scope() as s:
            return [_row(g) for g in s.scalars(select(GatewayRefund))]

    # ---- asynchronous settlement + webhooks ---------------------------------------------------
    def _emit(self, s, g: GatewayRefund, type_: str) -> None:
        g.seq += 1
        body = {"event_id": "evt_" + uuid.uuid4().hex[:16], "type": type_, "seq": g.seq, "gateway_ref": g.gateway_ref,
                "refund_id": g.refund_id, "order_id": g.order_id, "amount_minor": g.amount_minor, "created_at": now().isoformat()}
        s.add(GatewayEvent(event_id=body["event_id"], gateway_ref=g.gateway_ref, type=type_, seq=g.seq, body=json.dumps(body, sort_keys=True)))

    def settle_pending(self) -> int:
        n = 0
        with database.session_scope() as s:
            for g in s.scalars(select(GatewayRefund).where(GatewayRefund.status == "pending")):
                if self._hit("fail_after_accept_bps"):
                    g.status = "failed"
                    self._emit(s, g, "refund.failed")
                else:
                    g.status = "succeeded"
                    self._emit(s, g, "refund.succeeded")
                n += 1
        return n

    def reverse(self, gateway_ref: str) -> None:
        with database.session_scope() as s:
            g = s.scalar(select(GatewayRefund).where(GatewayRefund.gateway_ref == gateway_ref))
            if g and g.status == "succeeded":
                g.status = "reversed"
                self._emit(s, g, "refund.reversed")

    def chargeback_event(self, order_id: str, amount_minor: int) -> dict:
        body = {"event_id": "evt_" + uuid.uuid4().hex[:16], "type": "chargeback.created", "seq": 0, "gateway_ref": None,
                "order_id": order_id, "amount_minor": amount_minor, "created_at": now().isoformat()}
        raw = json.dumps(body, sort_keys=True).encode()
        return {"body": raw, "signature": sign_payload(self.secret, raw)}

    def flush_webhooks(self, deliver: Callable[[bytes, str], object]) -> int:
        """Deliver undelivered events (signed). May reorder events and re-send duplicates."""
        with database.session_scope() as s:
            events = list(s.scalars(select(GatewayEvent).where(GatewayEvent.delivered.is_(False)).order_by(GatewayEvent.id)))
            if len(events) > 1 and self._hit("reorder_bps"):
                self.rng.shuffle(events)
            payload = [(e.id, e.body.encode()) for e in events]
        sent = 0
        for eid, raw in payload:
            sig = sign_payload(self.secret, raw)
            deliver(raw, sig)
            sent += 1
            if self._hit("duplicate_webhook_bps"):
                deliver(raw, sig)
        with database.session_scope() as s:
            for eid, _ in payload:
                e = s.get(GatewayEvent, eid)
                e.delivered, e.sent_count = True, e.sent_count + 1
        return sent


def _row(g: GatewayRefund) -> dict:
    return {"gateway_ref": g.gateway_ref, "refund_id": g.refund_id, "order_id": g.order_id, "amount_minor": g.amount_minor,
            "status": g.status, "idempotency_key": g.idempotency_key}
