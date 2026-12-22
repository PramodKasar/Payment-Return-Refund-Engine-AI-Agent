"""return_label: issues a prepaid return label for an APPROVED return (APPROVED -> LABEL_ISSUED)."""
from __future__ import annotations

from app.core.state_machine import next_return_state
from app.db.models import ReturnRequest


def run(ctx, session, *, return_id: int) -> dict:
    r = session.get(ReturnRequest, return_id)
    if r is None or r.session_id != ctx.session_id:
        raise ValueError("unknown return")
    if r.state == "LABEL_ISSUED":  # idempotent
        return {"return_id": r.id, "state": r.state, "label_code": r.label_code}
    r.state = next_return_state(r.state, "LABEL_ISSUED")
    r.label_code = f"RL-{r.order_id[:8].upper()}-{r.id:06d}"
    return {"return_id": r.id, "state": r.state, "label_code": r.label_code}
