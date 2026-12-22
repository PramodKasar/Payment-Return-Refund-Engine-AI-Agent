from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import select

from app.core import ledger
from app.db.database import session_scope
from app.db.models import Refund
from app.payments import refund_service as rs
from tests.conftest import pick_order


def _attempt(oid, amount, i):
    try:
        with session_scope() as s:
            resp, _ = rs.create_refund_idempotent(s, f"conc-{i}", order_id=oid, amount_minor=amount)
        return "ok"
    except rs.RefundError as e:
        return e.code


def test_20_concurrent_full_refunds_yield_exactly_one(db):
    oid, paid = pick_order()
    with ThreadPoolExecutor(max_workers=20) as ex:
        results = list(ex.map(lambda i: _attempt(oid, paid, i), range(20)))
    assert results.count("ok") == 1, results
    with session_scope() as s:
        refunds = list(s.scalars(select(Refund).where(Refund.order_id == oid)))
        assert len(refunds) == 1 and refunds[0].amount_minor == paid
        assert ledger.invariant(s)["ok"]


def test_concurrent_partial_refunds_never_exceed_paid(db):
    oid, paid = pick_order(skip=1)
    chunk = paid // 3 + 1
    with ThreadPoolExecutor(max_workers=20) as ex:
        results = list(ex.map(lambda i: _attempt(oid, chunk, i), range(20)))
    with session_scope() as s:
        total = sum(r.amount_minor for r in s.scalars(select(Refund).where(Refund.order_id == oid)))
    assert total <= paid and results.count("ok") == total // chunk == 2
