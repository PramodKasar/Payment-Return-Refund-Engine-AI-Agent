"""Double-entry ledger. Every transaction must balance; `invariant()` checks the global debits == credits."""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.money import require_minor
from app.db.models import LedgerEntry

CASH = "cash_gateway"            # asset
REVENUE = "revenue"              # income
RETURNS = "sales_returns"        # contra-revenue (refund expense)
REFUNDS_PAYABLE = "refunds_payable"  # liability (reserved, not yet paid out)
CHARGEBACK_LOSS = "chargeback_loss"  # expense
ACCOUNTS = (CASH, REVENUE, RETURNS, REFUNDS_PAYABLE, CHARGEBACK_LOSS)


class LedgerImbalance(Exception):
    pass


def post(session: Session, lines, *, txn_id: str, kind: str, order_id=None, refund_id=None, memo: str = "") -> None:
    """lines: iterable of (account, debit_minor, credit_minor). Raises LedgerImbalance unless balanced."""
    lines = list(lines)
    if not lines:
        raise LedgerImbalance("empty transaction")
    for account, debit, credit in lines:
        require_minor(debit, "debit")
        require_minor(credit, "credit")
        if account not in ACCOUNTS:
            raise LedgerImbalance(f"unknown account {account}")
        if debit < 0 or credit < 0 or (debit > 0) == (credit > 0):
            raise LedgerImbalance("each line must carry exactly one positive side")
    if sum(d for _, d, _ in lines) != sum(c for _, _, c in lines):
        raise LedgerImbalance(f"transaction {txn_id} does not balance")
    for account, debit, credit in lines:
        session.add(LedgerEntry(txn_id=txn_id, kind=kind, account=account, debit_minor=debit, credit_minor=credit,
                                order_id=order_id, refund_id=refund_id, memo=memo))
    session.flush()


def txn_exists(session: Session, txn_id: str) -> bool:
    return session.scalar(select(func.count()).select_from(LedgerEntry).where(LedgerEntry.txn_id == txn_id)) > 0


def post_once(session: Session, lines, *, txn_id: str, **kw) -> bool:
    if txn_exists(session, txn_id):
        return False
    post(session, lines, txn_id=txn_id, **kw)
    return True


def invariant(session: Session) -> dict:
    d, c = session.execute(select(func.coalesce(func.sum(LedgerEntry.debit_minor), 0),
                                  func.coalesce(func.sum(LedgerEntry.credit_minor), 0))).one()
    return {"ok": d == c, "debits_minor": int(d), "credits_minor": int(c)}


def balances(session: Session) -> dict:
    rows = session.execute(select(LedgerEntry.account, func.sum(LedgerEntry.debit_minor), func.sum(LedgerEntry.credit_minor))
                           .group_by(LedgerEntry.account)).all()
    return {a: int(d or 0) - int(c or 0) for a, d, c in rows}


def refund_cash_paid(session: Session, refund_id: int) -> int:
    """Net cash that left the gateway account for a refund according to the ledger."""
    d, c = session.execute(select(func.coalesce(func.sum(LedgerEntry.debit_minor), 0), func.coalesce(func.sum(LedgerEntry.credit_minor), 0))
                           .where(LedgerEntry.refund_id == refund_id, LedgerEntry.account == CASH)).one()
    return int(c) - int(d)


# ----- domain postings -------------------------------------------------------------------------
def record_sale(session: Session, order_id: str, paid_minor: int) -> None:
    post_once(session, [(CASH, paid_minor, 0), (REVENUE, 0, paid_minor)], txn_id=f"sale:{order_id}", kind="sale", order_id=order_id)


def reserve_refund(session: Session, refund) -> None:
    post_once(session, [(RETURNS, refund.amount_minor, 0), (REFUNDS_PAYABLE, 0, refund.amount_minor)],
              txn_id=f"refund-reserve:{refund.id}", kind="refund_reserve", order_id=refund.order_id, refund_id=refund.id)


def settle_refund(session: Session, refund) -> None:
    post_once(session, [(REFUNDS_PAYABLE, refund.amount_minor, 0), (CASH, 0, refund.amount_minor)],
              txn_id=f"refund-settle:{refund.id}", kind="refund_settle", order_id=refund.order_id, refund_id=refund.id)


def release_refund(session: Session, refund) -> None:
    post_once(session, [(REFUNDS_PAYABLE, refund.amount_minor, 0), (RETURNS, 0, refund.amount_minor)],
              txn_id=f"refund-release:{refund.id}", kind="refund_release", order_id=refund.order_id, refund_id=refund.id)


def reverse_settled_refund(session: Session, refund) -> None:
    post_once(session, [(CASH, refund.amount_minor, 0), (RETURNS, 0, refund.amount_minor)],
              txn_id=f"refund-reverse:{refund.id}", kind="refund_reverse", order_id=refund.order_id, refund_id=refund.id)


def record_chargeback_loss(session: Session, dispute_id: int, order_id: str, amount_minor: int) -> None:
    post_once(session, [(CHARGEBACK_LOSS, amount_minor, 0), (CASH, 0, amount_minor)],
              txn_id=f"chargeback:{dispute_id}", kind="chargeback", order_id=order_id)
