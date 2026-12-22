import pytest

from app.core import ledger
from app.core.ledger import LedgerImbalance
from app.db.database import session_scope
from app.db.models import Refund


def test_unbalanced_rejected(empty_db):
    with session_scope() as s:
        with pytest.raises(LedgerImbalance):
            ledger.post(s, [(ledger.CASH, 100, 0), (ledger.REVENUE, 0, 99)], txn_id="x", kind="t")
        with pytest.raises(LedgerImbalance):
            ledger.post(s, [(ledger.CASH, 100, 100)], txn_id="x", kind="t")
        with pytest.raises(TypeError):
            ledger.post(s, [(ledger.CASH, 1.5, 0), (ledger.REVENUE, 0, 1.5)], txn_id="x", kind="t")


def test_refund_lifecycle_keeps_books_balanced(empty_db):
    with session_scope() as s:
        r = Refund(id=1, order_id="o1", amount_minor=5000, state="PENDING")
        ledger.record_sale(s, "o1", 10000)
        ledger.reserve_refund(s, r)
        assert ledger.invariant(s)["ok"]
        ledger.settle_refund(s, r)
        assert ledger.refund_cash_paid(s, 1) == 5000
        ledger.reverse_settled_refund(s, r)
        assert ledger.refund_cash_paid(s, 1) == 0
        ledger.record_chargeback_loss(s, 1, "o1", 3000)
        inv = ledger.invariant(s)
        assert inv["ok"] and inv["debits_minor"] == inv["credits_minor"]


def test_post_once_is_idempotent(empty_db):
    with session_scope() as s:
        assert ledger.post_once(s, [(ledger.CASH, 5, 0), (ledger.REVENUE, 0, 5)], txn_id="t1", kind="t")
        assert not ledger.post_once(s, [(ledger.CASH, 5, 0), (ledger.REVENUE, 0, 5)], txn_id="t1", kind="t")
        assert ledger.balances(s)[ledger.CASH] == 5
