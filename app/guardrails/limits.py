"""Quantitative guardrails: refund cap, duplicate prevention, velocity, per-session rate limits."""
from __future__ import annotations

import time
from dataclasses import asdict, dataclass

from sqlalchemy import select

from app.config import settings
from app.db.models import ReturnRequest
from app.risk import rules


@dataclass
class GuardrailResult:
    name: str
    passed: bool
    detail: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


def check_refund_cap(amount_minor: int, paid_minor: int, already_refunded_minor: int) -> GuardrailResult:
    ok = 0 < amount_minor <= settings.max_refund_minor and already_refunded_minor + amount_minor <= paid_minor
    return GuardrailResult("amount_within_limits", ok, "" if ok else
                           f"amount {amount_minor} violates cap (paid {paid_minor}, already refunded {already_refunded_minor}, hard cap {settings.max_refund_minor})")


def check_duplicate(session, order_id: str, item_seqs, exclude_return_id: int | None = None) -> GuardrailResult:
    held = set()
    for r in session.scalars(select(ReturnRequest).where(ReturnRequest.order_id == order_id)):
        if r.state not in ("DENIED", "CLOSED") and r.id != exclude_return_id:
            held.update(r.item_seqs or [])
    clash = sorted(set(item_seqs or []) & held)
    return GuardrailResult("not_already_refunded", not clash, "" if not clash else f"items {clash} already have an active return/refund")


def check_velocity(session, customer_unique_id: str) -> GuardrailResult:
    n = rules.recent_refund_count(session, customer_unique_id)
    return GuardrailResult("refund_velocity", n < settings.velocity_count, f"{n} refunds in {settings.velocity_days}d")


def check_session_rate(ctx, now_ts: float | None = None) -> GuardrailResult:
    t = now_ts if now_ts is not None else time.time()
    ctx.msg_times = [x for x in ctx.msg_times if t - x < 60] + [t]
    ok = len(ctx.msg_times) <= settings.max_messages_per_minute
    return GuardrailResult("session_rate_limit", ok, "" if ok else "too many messages per minute")


def check_verification_lockout(ctx) -> GuardrailResult:
    ok = ctx.failed_verifications < settings.max_failed_verifications
    return GuardrailResult("verification_lockout", ok, "" if ok else "too many failed identity checks in this session")


def check_refund_attempts(ctx, limit: int = 3) -> GuardrailResult:
    ok = ctx.refund_attempts < limit
    return GuardrailResult("refund_attempts", ok, "" if ok else "too many refund attempts in one session")
