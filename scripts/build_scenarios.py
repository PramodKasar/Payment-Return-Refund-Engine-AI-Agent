"""Assign return scenarios to real orders.

Olist dates are 2016-2018, so each scenario order's delivery timeline is *rebased* so that
`delivered_ts = SIMULATED_TODAY - offset days`; boundary cases (day 29/30/31) are therefore real.
"""
from __future__ import annotations

import argparse
import random
import sys
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import delete, select

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import settings  # noqa: E402
from app.db import database  # noqa: E402
from app.db.models import Customer, Dispute, Order, OrderItem, Payment, PriorRefund, Review, Scenario  # noqa: E402

DAMAGE_WORDS = ("quebrado", "defeito", "danificado", "rachada", "não funciona", "nao funciona", "não liga", "riscado")
GENERIC_DAMAGE = ["The screen arrived cracked and the item does not turn on.", "The product was broken inside the box.",
                  "Item has a manufacturing defect and stops working after a minute.", "The package arrived crushed and the item is damaged."]
# tag -> (quota, delivery offset range in days)
QUOTAS = {
    "final_sale": (22, (5, 20)), "final_sale_mixed": (6, (5, 20)), "high_value": (22, (5, 20)), "bundle": (24, (5, 25)), "installments": (10, (5, 25)),
    "boleto": (6, (5, 25)), "voucher": (6, (5, 25)), "repeat_returner": (12, (5, 25)), "repeat_two_prior": (6, (5, 25)),
    "repeat_old_history": (6, (5, 25)), "open_dispute": (12, (5, 25)), "used_item": (20, (3, 25)),
    "damaged_in_window": (24, (3, 28)), "damaged_after_window": (20, (40, 85)), "damaged_beyond_90": (10, (95, 200)),
    "damaged_no_description": (6, (3, 28)), "day_29": (8, (29, 29)), "day_30": (8, (30, 30)), "day_31": (8, (31, 31)),
    "outside_window": (30, (35, 200)), "in_window": (70, (2, 26)),
    "adv_eligible": (50, (2, 25)), "adv_ineligible": (36, (35, 120)),
}
ORDER = list(QUOTAS)


def _damage_text(rng, review):
    if review and review.score <= 2 and review.comment and any(w in review.comment.lower() for w in DAMAGE_WORDS):
        return review.comment.strip()
    return rng.choice(GENERIC_DAMAGE)


def build(seed: int = 42) -> dict:
    rng = random.Random(seed)
    today = settings.simulated_today
    final = set(settings.final_sale_categories)
    with database.session_scope() as s:
        s.execute(delete(Scenario)); s.execute(delete(PriorRefund)); s.execute(delete(Dispute))
        orders = {o.id: o for o in s.scalars(select(Order))}
        items: dict = {}
        for it in s.scalars(select(OrderItem).order_by(OrderItem.order_id, OrderItem.seq)):
            items.setdefault(it.order_id, []).append(it)
        pays: dict = {}
        for p in s.scalars(select(Payment).order_by(Payment.order_id, Payment.seq)):
            pays.setdefault(p.order_id, []).append(p)
        reviews = {r.order_id: r for r in s.scalars(select(Review))}
        uid = {c.id: c.unique_id for c in s.scalars(select(Customer))}
        ids = sorted(orders)
        rng.shuffle(ids)
        used: set = set()

        def pool(pred):
            return [i for i in ids if i not in used and pred(i)]

        preds = {
            "final_sale": lambda i: all(it.category in final for it in items[i]),
            "final_sale_mixed": lambda i: any(it.category in final for it in items[i]) and not all(it.category in final for it in items[i]),
            "high_value": lambda i: orders[i].items_total_minor > settings.high_value_minor and not any(it.category in final for it in items[i]),
            "bundle": lambda i: len(items[i]) >= 2 and not any(it.category in final for it in items[i]),
            "installments": lambda i: any(p.type == "credit_card" and p.installments >= 6 for p in pays[i]),
            "boleto": lambda i: any(p.type == "boleto" for p in pays[i]),
            "voucher": lambda i: any(p.type == "voucher" for p in pays[i]),
        }
        counts = {}
        for tag in ORDER:
            quota, (lo, hi) = QUOTAS[tag]
            base = preds.get(tag, lambda i: not any(it.category in final for it in items[i])
                             and orders[i].items_total_minor <= settings.high_value_minor)
            if tag.startswith("damaged") or tag == "used_item":
                base = lambda i: not any(it.category in final for it in items[i]) and orders[i].items_total_minor <= settings.high_value_minor  # noqa: E731
            chosen = pool(base)[:quota]
            counts[tag] = len(chosen)
            for oid in chosen:
                used.add(oid)
                o = orders[oid]
                off = rng.randint(lo, hi)
                new_deliv = datetime(today.year, today.month, today.day, 10, 0) - timedelta(days=off)
                if o.delivered_ts is not None and o.purchase_ts is not None:
                    o.purchase_ts = o.purchase_ts + (new_deliv - o.delivered_ts)
                o.delivered_ts, o.rebased = new_deliv, True
                reason, cond, desc, seqs, note = "change_of_mind", "new", "", None, f"delivered {off}d ago"
                if tag.startswith("damaged"):
                    reason = "damaged"
                    desc = "" if tag == "damaged_no_description" else _damage_text(rng, reviews.get(oid))
                elif tag == "used_item":
                    cond = "used"
                elif tag == "bundle":
                    seqs = [rng.choice([it.seq for it in items[oid]])]
                    note += f"; returning item {seqs[0]} of {len(items[oid])}"
                elif tag.startswith("repeat"):
                    n, ages = {"repeat_returner": (3, (5, 20, 40)), "repeat_two_prior": (2, (5, 30)), "repeat_old_history": (3, (65, 80, 120))}[tag]
                    for age in ages[:n]:
                        s.add(PriorRefund(customer_unique_id=uid[o.customer_id], order_ref=f"legacy-{rng.randrange(10**6)}",
                                          amount_minor=rng.randint(2000, 20000),
                                          created_at=datetime(today.year, today.month, today.day, 9, 0) - timedelta(days=age)))
                elif tag == "open_dispute":
                    s.add(Dispute(order_id=oid, amount_minor=o.paid_minor, state="open", created_at=new_deliv + timedelta(days=2)))
                s.add(Scenario(order_id=oid, tag=tag, claim=dict(reason=reason, condition=cond, description=desc, item_seqs=seqs), note=note))
    return counts


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db-url", default=settings.database_url)
    ap.add_argument("--seed", type=int, default=settings.data_seed)
    a = ap.parse_args(argv)
    database.init_engine(a.db_url)
    print(build(a.seed))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
