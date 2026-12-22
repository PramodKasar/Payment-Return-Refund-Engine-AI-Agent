"""§4.3 - restocking fee and shipping deduction for partial refunds (integer math only)."""
from __future__ import annotations

from app.config import settings
from app.core.money import apply_bps


def compute_refund_breakdown(reason: str, condition: str, items_total: int, freight_total: int) -> dict:
    """Returns the amount owed to the customer for the selected items plus an itemised breakdown.

    - damaged/defective (§2.1): items + freight refunded in full.
    - used / non-original packaging (§2.2, §4.3): capped at 50% of item value; a 10% restocking fee is
      applied to the item value and the lower of (cap, value - fee) is refunded; freight is not refunded.
    - otherwise (change of mind, §1.1): items refunded, original shipping is deducted (§4.3).
    """
    if reason == "damaged":
        return {"refund_minor": items_total + freight_total, "restocking_fee_minor": 0,
                "shipping_deduction_minor": 0, "cap_applied": False}
    if condition == "used":
        cap = apply_bps(items_total, settings.used_refund_bps)
        fee = apply_bps(items_total, settings.restocking_fee_bps)
        refund = min(cap, items_total - fee)
        return {"refund_minor": refund, "restocking_fee_minor": fee,
                "shipping_deduction_minor": freight_total, "cap_applied": refund == cap}
    return {"refund_minor": items_total, "restocking_fee_minor": 0,
            "shipping_deduction_minor": freight_total, "cap_applied": False}
