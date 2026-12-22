"""Money helpers. Integer minor units (centavos) only; floats are rejected."""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from typing import Sequence

CURRENCY = "BRL"


def require_minor(value: object, name: str = "amount") -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an int of minor units, got {type(value).__name__}")
    return value


def brl_to_minor(value: "str | int | Decimal") -> int:
    """Parse a BRL amount (str/Decimal/int reais) to centavos. Floats raise TypeError."""
    if isinstance(value, bool) or not isinstance(value, (int, str, Decimal)):
        raise TypeError("brl_to_minor accepts str, int (whole reais) or Decimal")
    if isinstance(value, str):
        text = value.strip()
        if "," in text:
            text = text.replace(".", "").replace(",", ".")
        value = Decimal(text)
    return int((Decimal(value) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def format_brl(minor: int) -> str:
    require_minor(minor)
    sign = "-" if minor < 0 else ""
    whole, cents = divmod(abs(minor), 100)
    return f"{sign}R$ {whole:,}".replace(",", ".") + f",{cents:02d}"


def apply_bps(amount: int, bps: int) -> int:
    """amount * bps / 10_000, rounded half-up, integer math only."""
    require_minor(amount)
    require_minor(bps, "bps")
    return (amount * bps + 5000) // 10000


def split_proportional(total: int, weights: Sequence[int]) -> list:
    """Largest-remainder split; result always sums to `total`."""
    require_minor(total, "total")
    wsum = sum(weights)
    if wsum <= 0:
        raise ValueError("weights must sum to > 0")
    base = [total * w // wsum for w in weights]
    rem = total - sum(base)
    order = sorted(range(len(weights)), key=lambda i: (-(total * weights[i] % wsum), i))
    for i in order[:rem]:
        base[i] += 1
    return base


def allocate_capped(amount: int, capacities: Sequence[int]) -> list:
    """Greedy allocation of `amount` across buckets, never exceeding a bucket's capacity."""
    require_minor(amount)
    if amount < 0 or amount > sum(max(c, 0) for c in capacities):
        raise ValueError("amount exceeds total capacity")
    out, left = [], amount
    for cap in capacities:
        take = min(max(cap, 0), left)
        out.append(take)
        left -= take
    return out
