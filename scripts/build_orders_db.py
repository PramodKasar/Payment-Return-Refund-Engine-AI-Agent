"""Load Olist CSVs into SQLite (prices as integer centavos, deterministic synthetic emails)."""
from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

import pandas as pd
from sqlalchemy import insert

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import settings  # noqa: E402
from app.core.money import brl_to_minor  # noqa: E402
from app.db import database  # noqa: E402
from app.db.models import Base, Customer, Order, OrderItem, Payment, Review  # noqa: E402

EMAIL_DOMAIN = "example.test"


def synthetic_email(unique_id: str) -> str:
    """Olist is anonymised, so emails are derived deterministically from customer_unique_id."""
    return f"c{hashlib.sha256(unique_id.encode()).hexdigest()[:12]}@{EMAIL_DOMAIN}"


def _ts(v):
    return None if pd.isna(v) else v.to_pydatetime()


def build(raw_dir: Path, db_url: str, sample_size: int, seed: int, reset: bool = True, write_marker: bool = True) -> dict:
    rd = lambda n: pd.read_csv(raw_dir / n, dtype=str, keep_default_na=False, na_values=[""])  # noqa: E731
    orders = rd("olist_orders_dataset.csv")
    orders = orders[(orders.order_status == "delivered") & orders.order_delivered_customer_date.notna()]
    items, pays = rd("olist_order_items_dataset.csv"), rd("olist_order_payments_dataset.csv")
    ok_ids = set(items.order_id) & set(pays.order_id)
    orders = orders[orders.order_id.isin(ok_ids)]
    if sample_size and len(orders) > sample_size:   # 0 = full dataset
        orders = orders.sample(n=sample_size, random_state=seed)
    ids = set(orders.order_id)
    items, pays = items[items.order_id.isin(ids)], pays[pays.order_id.isin(ids)]
    custs = rd("olist_customers_dataset.csv")
    custs = custs[custs.customer_id.isin(set(orders.customer_id))]
    prod, trans = rd("olist_products_dataset.csv"), rd("product_category_name_translation.csv")
    en = dict(zip(trans.product_category_name, trans.product_category_name_english))
    # Real Olist quirks: blank categories (NaN) and two Portuguese names missing from the translation file.
    extra = {"pc_gamer": "pc_gamer", "portateis_cozinha_e_preparadores_de_alimentos": "kitchen_portables"}

    def _category(name) -> str:
        if not isinstance(name, str) or not name.strip():
            return "unknown"
        return en.get(name) or extra.get(name) or name

    cat_of = {r.product_id: _category(r.product_category_name) for r in prod.itertuples()}
    rev = rd("olist_order_reviews_dataset.csv")
    rev = rev[rev.order_id.isin(ids)].drop_duplicates("order_id")

    if reset and db_url.startswith("sqlite"):
        p = Path(db_url.replace("sqlite:///", "", 1))
        for suffix in ("", "-wal", "-shm"):
            Path(str(p) + suffix).unlink(missing_ok=True)
    eng = database.init_engine(db_url, create=False)
    Base.metadata.create_all(eng)

    item_rows, pay_rows = [], []
    items_total, freight, paid = {}, {}, {}
    for r in items.itertuples():
        pm, fm = brl_to_minor(r.price), brl_to_minor(r.freight_value)
        item_rows.append(dict(order_id=r.order_id, seq=int(r.order_item_id), product_id=r.product_id,
                              category=cat_of.get(r.product_id) or "unknown", price_minor=pm, freight_minor=fm))
        items_total[r.order_id] = items_total.get(r.order_id, 0) + pm
        freight[r.order_id] = freight.get(r.order_id, 0) + fm
    for r in pays.itertuples():
        vm = brl_to_minor(r.payment_value)
        pay_rows.append(dict(order_id=r.order_id, seq=int(r.payment_sequential), type=r.payment_type,
                             installments=int(r.payment_installments or 1), value_minor=vm))
        paid[r.order_id] = paid.get(r.order_id, 0) + vm
    order_rows = [dict(id=r.order_id, customer_id=r.customer_id, status=r.order_status,
                       purchase_ts=_ts(pd.to_datetime(r.order_purchase_timestamp)),
                       delivered_ts=_ts(pd.to_datetime(r.order_delivered_customer_date)),
                       items_total_minor=items_total.get(r.order_id, 0), freight_minor=freight.get(r.order_id, 0),
                       paid_minor=paid.get(r.order_id, 0), version=0, rebased=False) for r in orders.itertuples()]
    cust_rows = [dict(id=r.customer_id, unique_id=r.customer_unique_id, email=synthetic_email(r.customer_unique_id),
                      city=r.customer_city or "", state=r.customer_state or "") for r in custs.itertuples()]
    rev_rows = [dict(order_id=r.order_id, score=int(r.review_score), title=(r.review_comment_title or "")[:200] if isinstance(r.review_comment_title, str) else "",
                     comment=r.review_comment_message if isinstance(r.review_comment_message, str) else "") for r in rev.itertuples()]
    with database.session_scope() as s:
        for model, rows in ((Customer, cust_rows), (Order, order_rows), (OrderItem, item_rows), (Payment, pay_rows), (Review, rev_rows)):
            if rows:
                s.execute(insert(model), rows)
    src = (raw_dir / "SOURCE.txt").read_text().strip() if (raw_dir / "SOURCE.txt").exists() else "olist"
    if write_marker:  # tests build throw-away DBs and must not relabel the real one
        marker = ROOT / "data" / "processed" / "data_source.txt"
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(src + "\n")
    return dict(orders=len(order_rows), items=len(item_rows), payments=len(pay_rows), customers=len(cust_rows),
                reviews=len(rev_rows), source=src)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw-dir", type=Path, default=ROOT / "data" / "raw")
    ap.add_argument("--db-url", default=settings.database_url)
    ap.add_argument("--sample-size", type=int, default=settings.sample_size)
    ap.add_argument("--seed", type=int, default=settings.data_seed)
    a = ap.parse_args(argv)
    print(build(a.raw_dir, a.db_url, a.sample_size, a.seed))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
