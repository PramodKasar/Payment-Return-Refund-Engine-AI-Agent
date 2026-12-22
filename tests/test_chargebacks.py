import json

import pytest
from sqlalchemy import select

from app.core import ledger
from app.db.database import session_scope
from app.db.models import Dispute, Escalation, Refund
from app.disputes import chargebacks
from app.payments import refund_service as rs
from app.payments.gateway_base import sign_payload
from app.payments.mock_gateway import MockGateway
from app.payments.retry import RetryPolicy
from app.payments.webhooks import handle_webhook
from tests.conftest import pick_order
from workers import refund_worker


def test_open_chargeback_blocks_refunds(db):
    oid, paid = pick_order()
    with session_scope() as s:
        chargebacks.open_chargeback(s, oid, paid)
    with pytest.raises(rs.RefundBlocked):
        with session_scope() as s:
            rs.create_refund(s, order_id=oid, amount_minor=100)


def test_chargeback_cancels_unsent_refund_and_records_loss_once(db):
    oid, paid = pick_order()
    with session_scope() as s:
        rid = rs.create_refund(s, order_id=oid, amount_minor=paid).id
    gw = MockGateway(seed=1)
    raw_sig = gw.chargeback_event(oid, paid)
    with session_scope() as s:
        out = handle_webhook(s, raw_sig["body"], raw_sig["signature"])
        assert out["status"] == "applied"
        assert handle_webhook(s, raw_sig["body"], raw_sig["signature"])["status"] == "duplicate"  # no double loss
    with session_scope() as s:
        assert s.get(Refund, rid).state == "FAILED"
        assert len(list(s.scalars(select(Dispute).where(Dispute.order_id == oid)))) == 1
        assert ledger.invariant(s)["ok"]
        assert ledger.balances(s)[ledger.CHARGEBACK_LOSS] == paid


def test_chargeback_after_refund_flags_double_loss(db):
    oid, paid = pick_order()
    gw = MockGateway(seed=1)
    with session_scope() as s:
        rs.create_refund(s, order_id=oid, amount_minor=paid // 2)
    refund_worker.drain(gw, RetryPolicy(base_seconds=0))
    with session_scope() as s:
        d = chargebacks.open_chargeback(s, oid, paid)
        assert d.double_loss_minor == paid // 2 and d.flagged_for_review
    with session_scope() as s:
        esc = s.scalars(select(Escalation).where(Escalation.kind == "chargeback")).first()
        assert esc and esc.amount_minor == paid // 2
        assert ledger.invariant(s)["ok"]
    with pytest.raises(rs.RefundBlocked):  # and nothing further can be refunded
        with session_scope() as s:
            rs.create_refund(s, order_id=oid, amount_minor=1)
