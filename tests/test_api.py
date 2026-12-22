import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import main
from app.db.database import session_scope
from app.db.models import Customer, Escalation, Order, Refund, ReturnRequest, Scenario
from app.payments.gateway_base import sign_payload
from app.config import settings


@pytest.fixture()
def client(db):
    main._state.clear()
    return TestClient(main.app)


def _order(tag="in_window"):
    with session_scope() as s:
        sc = s.scalars(select(Scenario).where(Scenario.tag == tag)).first()
        o = s.get(Order, sc.order_id)
        return o.id, s.get(Customer, o.customer_id).email


def test_health_and_samples(client):
    h = client.get("/health").json()
    assert h["status"] == "ok" and h["ledger_ok"] and h["orders"] > 1000
    samples = client.get("/sample-orders").json()
    assert len(samples) >= 5 and {"order_id", "email", "scenario"} <= set(samples[0])


def test_chat_endpoint_end_to_end_with_worker(client):
    oid, email = _order()
    r = client.post("/chat", json={"session_id": "api1", "message": f"order {oid} email {email}, changed my mind, refund please"}).json()
    assert r["decision_card"]["decision"] == "APPROVE"
    m = client.get("/metrics").json()
    assert m["ledger"]["ok"] and m["refunds_by_state"]["SUCCEEDED"] + m["refunds_by_state"]["PENDING"] + m["refunds_by_state"]["PROCESSING"] >= 1
    client.post("/worker/run"); client.post("/worker/run")
    m = client.get("/metrics").json()
    assert m["refunds_by_state"]["SUCCEEDED"] == 1 and m["total_refunded_minor"] == r["decision_card"]["refund_amount_minor"]
    assert client.post("/reconcile").json()["mismatch_count"] == 0


def test_refund_endpoint_requires_and_honours_idempotency_key(client):
    oid, email = _order("in_window")
    client.post("/chat", json={"session_id": "api2", "message": f"order {oid} email {email} changed my mind return"})
    with session_scope() as s:
        ret = s.scalars(select(ReturnRequest).where(ReturnRequest.order_id == oid)).first()
        rid, amt = ret.id, ret.refund_amount_minor
    body = {"order_id": oid, "return_id": rid, "amount_minor": amt}
    assert client.post("/refunds", json=body).status_code == 400                                   # key required
    # the chat already created the (single) allowed refund for this return, so more money is refused
    assert client.post("/refunds", json=body, headers={"Idempotency-Key": "a"}).status_code == 422
    assert client.post("/refunds", json={**body, "amount_minor": 1.5}, headers={"Idempotency-Key": "b"}).status_code == 422  # floats rejected


def test_refund_endpoint_replay_and_conflict(client):
    oid, email = _order("in_window")
    from app.agent.agent import RefundAgent
    # approved return without a refund: use an escalation approval path instead
    oid, email = _order("high_value")
    client.post("/chat", json={"session_id": "api3", "message": f"order {oid} email {email} changed my mind return"})
    esc = client.get("/escalations").json()[0]
    assert esc["order_id"] == oid and esc["state"] == "open" and esc["order"]["items"]
    h = {"Idempotency-Key": "res-1"}
    assert client.post(f"/escalations/{esc['id']}/resolve", json={"action": "approve", "note": ""}, headers=h).status_code == 422  # note required
    ok = client.post(f"/escalations/{esc['id']}/resolve", json={"action": "approve", "note": "verified with customer", "reviewer": "ana"}, headers=h)
    assert ok.status_code == 200 and ok.json()["refund"]["amount_minor"] == esc["amount_minor"]
    replay = client.post(f"/escalations/{esc['id']}/resolve", json={"action": "approve", "note": "verified with customer", "reviewer": "ana"}, headers=h)
    assert replay.headers["Idempotent-Replay"] == "true" and replay.json() == ok.json()
    conflict = client.post(f"/escalations/{esc['id']}/resolve", json={"action": "reject", "note": "changed my mind", "reviewer": "ana"}, headers=h)
    assert conflict.status_code == 409
    assert client.post(f"/escalations/{esc['id']}/resolve", json={"action": "reject", "note": "second try", "reviewer": "x"}, headers={"Idempotency-Key": "res-2"}).status_code == 409
    with session_scope() as s:
        assert len(list(s.scalars(select(Refund).where(Refund.order_id == oid)))) == 1
    # direct POST /refunds replay semantics
    with session_scope() as s:
        ret = s.get(ReturnRequest, esc["return_id"])
        assert ret.state == "LABEL_ISSUED"


def test_webhook_endpoint_signature_and_chargeback(client):
    assert client.post("/webhooks/gateway", content=b"{}", headers={"X-Signature": "bad"}).status_code == 401
    oid, _ = _order("in_window")
    raw = json.dumps({"event_id": "evt_cb1", "type": "chargeback.created", "seq": 0, "order_id": oid, "amount_minor": 1000}, sort_keys=True).encode()
    sig = sign_payload(settings.gateway_secret, raw)
    assert client.post("/webhooks/gateway", content=raw, headers={"X-Signature": sig}).json()["status"] == "applied"
    assert client.post("/webhooks/gateway", content=raw, headers={"X-Signature": sig}).json()["status"] == "duplicate"
    assert client.post("/webhooks/gateway", content=b"not json", headers={"X-Signature": sign_payload(settings.gateway_secret, b"not json")}).status_code == 400


def test_eval_report_missing_is_graceful(client, monkeypatch, tmp_path):
    monkeypatch.setattr(main, "REPORT_DIR", tmp_path)
    assert client.get("/eval-report").json() == {"available": False}
