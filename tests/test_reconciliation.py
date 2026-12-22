from sqlalchemy import delete, update

from app.db.database import session_scope
from app.db.models import GatewayRefund, LedgerEntry, Refund
from app.payments import refund_service as rs
from app.payments.mock_gateway import MockGateway
from app.payments.reconciliation import run_reconciliation
from app.payments.retry import RetryPolicy
from tests.conftest import pick_order
from workers import refund_worker


def _completed(gw, n=3):
    ids = []
    for k in range(n):
        oid, paid = pick_order("in_window", k)
        with session_scope() as s:
            ids.append(rs.create_refund(s, order_id=oid, amount_minor=paid // 2).id)
    refund_worker.drain(gw, RetryPolicy(base_seconds=0))
    return ids


def test_clean_books_have_no_mismatches(db):
    gw = MockGateway(seed=2)
    _completed(gw)
    rep = run_reconciliation(gw)
    assert rep["mismatch_count"] == 0 and rep["invariant_ok"] and rep["checked"] == 3


def test_detects_every_mismatch_kind(db):
    gw = MockGateway(seed=2)
    a, b, c = _completed(gw)
    with session_scope() as s:
        refs = {r.id: r.gateway_ref for r in s.query(Refund).all()}
        s.execute(update(GatewayRefund).where(GatewayRefund.gateway_ref == refs[a]).values(amount_minor=1))      # amount
        s.execute(delete(GatewayRefund).where(GatewayRefund.gateway_ref == refs[b]))                              # missing at gateway
        s.add(GatewayRefund(gateway_ref="gw_orphan", idempotency_key="orphan", order_id="o", refund_id=999, amount_minor=5, status="succeeded"))
        s.query(LedgerEntry).filter(LedgerEntry.refund_id == c, LedgerEntry.kind == "refund_settle", LedgerEntry.account == "cash_gateway").delete()  # ledger
    rep = run_reconciliation(gw)
    kinds = {m["kind"] for m in rep["mismatches"]}
    assert {"AMOUNT_MISMATCH", "MISSING_AT_GATEWAY", "MISSING_IN_LEDGER", "LEDGER_MISMATCH", "LEDGER_INVARIANT"} <= kinds
    assert not rep["invariant_ok"]
