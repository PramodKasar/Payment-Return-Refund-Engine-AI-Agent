"""Reconciliation: our refunds + ledger vs the gateway's books. Writes mismatch rows and a run summary."""
from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import ledger
from app.db import database
from app.db.models import ReconciliationMismatch, ReconciliationRun, Refund
from app.payments.gateway_base import PaymentGateway

_EXPECTED_GATEWAY = {"SUCCEEDED": {"succeeded"}, "REVERSED": {"reversed"}, "FAILED": {"failed", "declined", None},
                     "PENDING": {"pending", "failed", None}, "PROCESSING": {"pending", "succeeded", "failed", None}}


def run_reconciliation(gateway: PaymentGateway) -> dict:
    """Snapshot the gateway first (separate connection), then compare against our books in one transaction."""
    gateway_rows = gateway.list_refunds()
    with database.session_scope() as session:
        return _compare(session, gateway_rows)


def _compare(session: Session, gateway_rows: list) -> dict:
    run_id = "rec_" + uuid.uuid4().hex[:10]
    found = []

    def mismatch(kind, refund=None, gref=None, ours="", theirs="", detail=""):
        found.append(ReconciliationMismatch(run_id=run_id, kind=kind, refund_id=refund.id if refund else None, gateway_ref=gref or (refund.gateway_ref if refund else None),
                                            ours=str(ours), theirs=str(theirs), detail=detail))

    gw = {g["gateway_ref"]: g for g in gateway_rows}
    refunds = list(session.scalars(select(Refund)))
    known_refs = set()
    for r in refunds:
        g = gw.get(r.gateway_ref) if r.gateway_ref else None
        if r.gateway_ref:
            known_refs.add(r.gateway_ref)
        if g is None:
            if r.state in ("SUCCEEDED", "REVERSED"):
                mismatch("MISSING_AT_GATEWAY", r, ours=r.state, theirs="none", detail="we booked a payout the gateway has no record of")
        else:
            if g["amount_minor"] != r.amount_minor:
                mismatch("AMOUNT_MISMATCH", r, ours=r.amount_minor, theirs=g["amount_minor"], detail="refund amount differs")
            if g["status"] not in _EXPECTED_GATEWAY.get(r.state, set()):
                mismatch("STATE_MISMATCH", r, ours=r.state, theirs=g["status"], detail="refund state differs from gateway status")
        paid = ledger.refund_cash_paid(session, r.id)
        expected = r.amount_minor if r.state == "SUCCEEDED" else 0
        if paid != expected:
            mismatch("LEDGER_MISMATCH", r, ours=paid, theirs=expected, detail="ledger cash paid out differs from refund state")
    for ref, g in gw.items():
        if ref not in known_refs and g["status"] in ("succeeded", "reversed"):
            mismatch("MISSING_IN_LEDGER", None, ref, ours="none", theirs=g["status"], detail="gateway paid out a refund we have no record of")
    inv = ledger.invariant(session)
    if not inv["ok"]:
        mismatch("LEDGER_INVARIANT", None, None, ours=inv["debits_minor"], theirs=inv["credits_minor"], detail="debits != credits")
    session.add(ReconciliationRun(id=run_id, checked=len(refunds), mismatches=len(found), invariant_ok=inv["ok"]))
    session.add_all(found)
    session.flush()
    return {"run_id": run_id, "checked": len(refunds), "mismatch_count": len(found), "invariant_ok": inv["ok"],
            "mismatches": [{"kind": m.kind, "refund_id": m.refund_id, "gateway_ref": m.gateway_ref, "ours": m.ours,
                            "theirs": m.theirs, "detail": m.detail} for m in found]}
