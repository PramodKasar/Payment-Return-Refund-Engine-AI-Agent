import pytest
from sqlalchemy import func, select

from app.core import ledger
from app.core.idempotency import IdempotencyConflict, IdempotencyKeyMissing, execute_once
from app.db.database import session_scope
from app.db.models import Refund
from app.payments import refund_service as rs
from tests.conftest import pick_order


def test_same_key_ten_times_creates_one_refund(db):
    oid, paid = pick_order()
    first = None
    for i in range(10):
        with session_scope() as s:
            resp, replayed = rs.create_refund_idempotent(s, "key-abc", order_id=oid, amount_minor=paid // 2)
        first = first or resp
        assert resp == first and replayed == (i > 0)
    with session_scope() as s:
        assert s.scalar(select(func.count()).select_from(Refund)) == 1
        assert ledger.invariant(s)["ok"]


def test_same_key_different_payload_conflicts(db):
    oid, paid = pick_order()
    with session_scope() as s:
        rs.create_refund_idempotent(s, "k1", order_id=oid, amount_minor=1000)
    with pytest.raises(IdempotencyConflict):
        with session_scope() as s:
            rs.create_refund_idempotent(s, "k1", order_id=oid, amount_minor=2000)
    with session_scope() as s:
        assert s.scalar(select(func.count()).select_from(Refund)) == 1


def test_missing_key_rejected(db):
    with session_scope() as s:
        with pytest.raises(IdempotencyKeyMissing):
            execute_once(s, None, "x", {}, lambda: {})


def test_failed_operation_does_not_burn_the_key(db):
    oid, paid = pick_order()
    with pytest.raises(rs.RefundLimitExceeded):
        with session_scope() as s:
            rs.create_refund_idempotent(s, "k2", order_id=oid, amount_minor=paid + 1)
    with session_scope() as s:  # same key can still be used with a valid request
        resp, replayed = rs.create_refund_idempotent(s, "k2", order_id=oid, amount_minor=paid)
        assert not replayed
