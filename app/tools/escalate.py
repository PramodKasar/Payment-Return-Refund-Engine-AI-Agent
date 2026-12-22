"""escalate: queues the case for human review with the full reasoning (return is already ESCALATED)."""
from __future__ import annotations

from app.audit.logger import scrub
from app.db.models import Escalation


def run(ctx, session, *, order_id: str, return_id: int, decision: dict, risk_flags: list) -> dict:
    esc = Escalation(kind="agent", order_id=order_id, session_id=ctx.session_id, return_id=return_id, amount_minor=decision["refund_amount_minor"],
                     reasoning=scrub(decision["reasoning"])[:2000], risk_flags=risk_flags, clause_ids=decision["clause_ids"])
    session.add(esc)
    session.flush()
    return {"escalation_id": esc.id, "state": esc.state}
