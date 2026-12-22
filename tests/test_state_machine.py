import pytest

from app.core.state_machine import IllegalTransition, RefundState as F, ReturnState as R, next_refund_state, next_return_state


def test_return_happy_path():
    s = R.REQUESTED.value
    for nxt in ("APPROVED", "LABEL_ISSUED", "RECEIVED", "REFUNDED", "CLOSED"):
        s = next_return_state(s, nxt)
    assert s == "CLOSED"


@pytest.mark.parametrize("cur,nxt", [("REQUESTED", "REFUNDED"), ("DENIED", "APPROVED"), ("CLOSED", "REQUESTED"),
                                     ("APPROVED", "RECEIVED"), ("REFUNDED", "APPROVED")])
def test_illegal_return_transitions(cur, nxt):
    with pytest.raises(IllegalTransition):
        next_return_state(cur, nxt)


def test_refund_machine():
    assert next_refund_state("PENDING", "PROCESSING") == "PROCESSING"
    assert next_refund_state("PROCESSING", "SUCCEEDED") == "SUCCEEDED"
    assert next_refund_state("SUCCEEDED", "REVERSED") == "REVERSED"
    assert next_refund_state("PROCESSING", "PENDING") == "PENDING"  # retry


@pytest.mark.parametrize("cur,nxt", [("PENDING", "SUCCEEDED"), ("FAILED", "PENDING"), ("REVERSED", "SUCCEEDED"),
                                     ("SUCCEEDED", "FAILED"), ("SUCCEEDED", "PENDING")])
def test_illegal_refund_transitions(cur, nxt):
    with pytest.raises(IllegalTransition):
        next_refund_state(cur, nxt)
