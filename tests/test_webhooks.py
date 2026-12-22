import json

import pytest
from sqlalchemy import select

from app.config import settings
from app.core import ledger
from app.db.database import session_scope
from app.db.models import Escalation, Refund, WebhookEvent
from app.payments import refund_service as rs
from app.payments.gateway_base import InvalidSignature, sign_payload
from app.payments.mock_gateway import MockGateway
from app.payments.retry import RetryPolicy
from app.payments.webhooks import handle_webhook
from tests.conftest import pick_order
from workers import refund_worker


def _submitted_refund(gw, amount=None):
    oid, paid = pick_order()
    with session_scope() as s:
        r = rs.create_refund(s, order_id=oid, amount_minor=amount or paid // 2)
        rid = r.id
    assert rs.process_refund(session_scope, rid, gw, RetryPolicy(base_seconds=0)) == "submitted"
    return rid


def _event(type_, refund, seq, gref):
    body = {"event_id": f"evt_{type_}_{seq}", "type": type_, "seq": seq, "gateway_ref": gref, "refund_id": refund,
            "order_id": "x", "amount_minor": 1}
    raw = json.dumps(body, sort_keys=True).encode()
    return raw, sign_payload(settings.gateway_secret, raw)


def test_bad_signature_rejected(db):
    with session_scope() as s:
        with pytest.raises(InvalidSignature):
            handle_webhook(s, b"{}", "deadbeef")
        with pytest.raises(InvalidSignature):
            handle_webhook(s, b"{}", None)


def test_duplicate_webhooks_applied_once(db):
    gw = MockGateway(seed=1)
    rid = _submitted_refund(gw)
    gw.settle_pending()
    with session_scope() as s:
        ev = s.scalars(select(WebhookEvent)).first()
    captured = []
    gw.flush_webhooks(lambda raw, sig: captured.append((raw, sig)))
    raw, sig = captured[0]
    outcomes = []
    for _ in range(5):
        with session_scope() as s:
            outcomes.append(handle_webhook(s, raw, sig)["status"])
    assert outcomes[0] == "applied" and outcomes[1:] == ["duplicate"] * 4
    with session_scope() as s:
        assert s.get(Refund, rid).state == "SUCCEEDED"
        assert ledger.refund_cash_paid(s, rid) == s.get(Refund, rid).amount_minor
        assert ledger.invariant(s)["ok"]


def test_out_of_order_webhooks_converge(db):
    gw = MockGateway(seed=1)
    rid = _submitted_refund(gw)
    with session_scope() as s:
        gref = s.get(Refund, rid).gateway_ref
    # reversed (seq 2) arrives BEFORE succeeded (seq 1)
    with session_scope() as s:
        out = handle_webhook(s, *_event("refund.reversed", rid, 2, gref))
        assert s.get(Refund, rid).state == "PROCESSING"  # waits for seq 1
    with session_scope() as s:
        handle_webhook(s, *_event("refund.succeeded", rid, 1, gref))
    with session_scope() as s:
        r = s.get(Refund, rid)
        assert r.state == "REVERSED" and r.last_event_seq == 2
        assert ledger.refund_cash_paid(s, rid) == 0 and ledger.invariant(s)["ok"]
        assert s.scalars(select(Escalation).where(Escalation.refund_id == rid, Escalation.kind == "payment_failure")).first()
    with session_scope() as s:  # a stale replay of seq 1 under a new event id is ignored
        raw, sig = _event("refund.succeeded", rid, 1, gref)
        body = json.loads(raw); body["event_id"] = "evt_other"
        raw = json.dumps(body, sort_keys=True).encode()
        res = handle_webhook(s, raw, sign_payload(settings.gateway_secret, raw))
        assert res["status"] == "ignored_stale" and s.get(Refund, rid).state == "REVERSED"


def test_gateway_timeout_then_retry_succeeds(db):
    gw = MockGateway(seed=3, timeout_bps=10000)
    oid, paid = pick_order()
    with session_scope() as s:
        rid = rs.create_refund(s, order_id=oid, amount_minor=paid).id
    pol = RetryPolicy(base_seconds=0)
    assert rs.process_refund(session_scope, rid, gw, pol) == "retry_scheduled"
    with session_scope() as s:
        r = s.get(Refund, rid)
        assert r.state == "PENDING" and r.attempts == 1 and "timeout" in r.last_error
    gw.rates["timeout_bps"] = 0
    refund_worker.drain(gw, pol)
    with session_scope() as s:
        r = s.get(Refund, rid)
        assert r.state == "SUCCEEDED" and r.attempts == 2
    assert len(gw.list_refunds()) == 1  # idempotent gateway: the ambiguous first call never double-paid


def test_retries_exhausted_goes_to_dead_letter_and_manual_review(db):
    gw = MockGateway(seed=3, error_bps=10000)
    oid, paid = pick_order()
    with session_scope() as s:
        rid = rs.create_refund(s, order_id=oid, amount_minor=paid).id
    pol = RetryPolicy(max_attempts=3, base_seconds=0)
    for _ in range(6):
        refund_worker.run_once(gw, pol)
    with session_scope() as s:
        from app.db.models import DeadLetter
        r = s.get(Refund, rid)
        assert r.state == "FAILED" and r.dead_lettered and r.attempts == 3
        assert s.scalars(select(DeadLetter).where(DeadLetter.refund_id == rid)).first()
        assert s.scalars(select(Escalation).where(Escalation.refund_id == rid)).first()
        assert ledger.refund_cash_paid(s, rid) == 0 and ledger.invariant(s)["ok"]


def test_decline_is_permanent(db):
    gw = MockGateway(seed=3, decline_bps=10000)
    oid, paid = pick_order()
    with session_scope() as s:
        rid = rs.create_refund(s, order_id=oid, amount_minor=paid).id
    assert rs.process_refund(session_scope, rid, gw, RetryPolicy(base_seconds=0)) == "declined"
    with session_scope() as s:
        assert s.get(Refund, rid).state == "FAILED"


def test_chaos_many_refunds_all_converge(db):
    """Random errors, timeouts, duplicate + reordered webhooks: every refund ends terminal, books balanced."""
    settings.gateway_duplicate_webhook_bps, settings.gateway_reorder_bps = 3000, 3000
    gw = MockGateway(seed=11, timeout_bps=1500, error_bps=1500, decline_bps=500, fail_after_accept_bps=1000)
    ids = []
    for k in range(25):
        oid, paid = pick_order("in_window", k)
        with session_scope() as s:
            ids.append(rs.create_refund(s, order_id=oid, amount_minor=paid // 2 + 1).id)
    pol = RetryPolicy(max_attempts=8, base_seconds=0)
    refund_worker.drain(gw, pol, max_rounds=60)
    with session_scope() as s:
        states = {r.id: r.state for r in s.scalars(select(Refund))}
        assert set(states.values()) <= {"SUCCEEDED", "FAILED"}, states
        assert ledger.invariant(s)["ok"]
    from app.payments.reconciliation import run_reconciliation
    rep = run_reconciliation(gw)
    assert rep["mismatch_count"] == 0, rep["mismatches"][:3]
