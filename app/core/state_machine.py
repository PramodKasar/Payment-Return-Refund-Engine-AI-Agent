"""Return and refund state machines. Illegal transitions raise IllegalTransition."""
from __future__ import annotations

from enum import Enum


class IllegalTransition(Exception):
    pass


class ReturnState(str, Enum):
    REQUESTED = "REQUESTED"
    APPROVED = "APPROVED"
    LABEL_ISSUED = "LABEL_ISSUED"
    RECEIVED = "RECEIVED"
    REFUNDED = "REFUNDED"
    DENIED = "DENIED"
    ESCALATED = "ESCALATED"
    CLOSED = "CLOSED"


class RefundState(str, Enum):
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    REVERSED = "REVERSED"


R, F = ReturnState, RefundState

RETURN_TRANSITIONS = {
    R.REQUESTED: {R.APPROVED, R.DENIED, R.ESCALATED},
    R.ESCALATED: {R.APPROVED, R.DENIED},
    R.APPROVED: {R.LABEL_ISSUED, R.CLOSED},
    R.LABEL_ISSUED: {R.RECEIVED, R.CLOSED},
    R.RECEIVED: {R.REFUNDED, R.CLOSED},
    R.REFUNDED: {R.CLOSED},
    R.DENIED: {R.CLOSED},
    R.CLOSED: set(),
}

REFUND_TRANSITIONS = {
    F.PENDING: {F.PROCESSING, F.FAILED},
    F.PROCESSING: {F.SUCCEEDED, F.FAILED, F.PENDING},  # PENDING = scheduled retry after a transient error
    F.SUCCEEDED: {F.REVERSED},
    F.FAILED: set(),
    F.REVERSED: set(),
}

# Refunds that count against the order's paid amount.
ACTIVE_REFUND_STATES = (F.PENDING.value, F.PROCESSING.value, F.SUCCEEDED.value)
# Returns that "hold" items (duplicate-request prevention).
ACTIVE_RETURN_STATES = (
    R.REQUESTED.value, R.ESCALATED.value, R.APPROVED.value, R.LABEL_ISSUED.value, R.RECEIVED.value, R.REFUNDED.value,
)


def _check(table, current, target, label):
    cur, tgt = type(next(iter(table)))(current), type(next(iter(table)))(target)
    if tgt not in table[cur]:
        raise IllegalTransition(f"{label}: {cur.value} -> {tgt.value} is not allowed")
    return tgt.value


def next_return_state(current: str, target: str) -> str:
    return _check(RETURN_TRANSITIONS, current, target, "return")


def next_refund_state(current: str, target: str) -> str:
    return _check(REFUND_TRANSITIONS, current, target, "refund")
