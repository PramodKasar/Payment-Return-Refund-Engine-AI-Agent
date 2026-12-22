"""Offline fallback: generates CSVs with the exact Olist file names and column schemas.

NOT real Olist data. Used only when the Kaggle download is unavailable (CI, sandboxes, no credentials).
The generator mimics the shape of the public dataset (price/freight scale, payment mix, installments,
low-score Portuguese review text, a few high-value and perishable-category orders).
"""
from __future__ import annotations

import csv
import hashlib
import random
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

CATEGORIES = [  # (pt, en, weight)
    ("cama_mesa_banho", "bed_bath_table", 10), ("beleza_saude", "health_beauty", 9), ("esporte_lazer", "sports_leisure", 8),
    ("moveis_decoracao", "furniture_decor", 8), ("informatica_acessorios", "computers_accessories", 8),
    ("utilidades_domesticas", "housewares", 7), ("relogios_presentes", "watches_gifts", 6), ("telefonia", "telephony", 4),
    ("automotivo", "auto", 4), ("brinquedos", "toys", 4), ("cool_stuff", "cool_stuff", 4), ("ferramentas_jardim", "garden_tools", 4),
    ("perfumaria", "perfumery", 3), ("bebes", "baby", 3), ("eletronicos", "electronics", 3), ("papelaria", "stationery", 2),
    ("fashion_bolsas_e_acessorios", "fashion_bags_accessories", 2), ("pet_shop", "pet_shop", 2),
    ("moveis_escritorio", "office_furniture", 2), ("consoles_games", "consoles_games", 2),
    ("flores", "flowers", 1), ("alimentos", "food", 1), ("bebidas", "drinks", 1), ("alimentos_bebidas", "food_drink", 1),
    ("la_cuisine", "la_cuisine", 1), ("fashion_underwear_e_moda_praia", "fashion_underwear_and_swimwear", 1),
    ("malas_acessorios", "luggage_accessories", 2), ("eletrodomesticos", "small_appliances", 2),
    ("instrumentos_musicais", "musical_instruments", 2),
]
STATES = ["SP", "RJ", "MG", "RS", "PR", "SC", "BA", "DF", "GO", "PE"]
CITIES = ["sao paulo", "rio de janeiro", "belo horizonte", "porto alegre", "curitiba", "florianopolis", "salvador", "brasilia", "goiania", "recife"]
BAD = [("Defeito", "Produto chegou quebrado, a caixa estava amassada"), ("", "Veio com defeito e não funciona"),
       ("Péssimo", "Chegou danificado, a tela está rachada"), ("", "Produto com defeito, não liga"),
       ("Não recomendo", "Item quebrado na embalagem, qualidade ruim"), ("", "Faltou uma peça e o produto veio riscado")]
OK = ["Chegou rápido, recomendo", "Produto conforme descrito", "Muito bom", "", "Entrega dentro do prazo"]


def _money(rng, lo, hi) -> Decimal:
    return Decimal(str(round(rng.uniform(lo, hi), 2))).quantize(Decimal("0.01"))


def _hid(rng) -> str:
    return "%032x" % rng.getrandbits(128)


def generate(out_dir: Path, n_orders: int = 4000, seed: int = 42) -> Path:
    rng = random.Random(seed)
    out_dir.mkdir(parents=True, exist_ok=True)
    weights = [c[2] for c in CATEGORIES]
    products = []
    for i in range(400):
        cat = rng.choices(CATEGORIES, weights)[0]
        products.append((_hid(rng), cat[0]))
    unique_pool = [_hid(rng) for _ in range(int(n_orders * 0.97))]
    fmt = "%Y-%m-%d %H:%M:%S"
    customers, orders, items, pays, reviews = [], [], [], [], []
    start = datetime(2017, 1, 5)
    for _ in range(n_orders):
        oid, cid = _hid(rng), _hid(rng)
        uid = rng.choice(unique_pool)
        k = rng.randrange(len(CITIES))
        customers.append([cid, uid, str(rng.randrange(1000, 99999)), CITIES[k], STATES[k]])
        purchase = start + timedelta(days=rng.randrange(0, 600), minutes=rng.randrange(0, 1440))
        delivered = purchase + timedelta(days=rng.randrange(3, 21), hours=rng.randrange(0, 24))
        status = rng.choices(["delivered", "shipped", "canceled"], [96, 2, 2])[0]
        orders.append([oid, cid, status, purchase.strftime(fmt), (purchase + timedelta(hours=2)).strftime(fmt),
                       (purchase + timedelta(days=2)).strftime(fmt), delivered.strftime(fmt) if status == "delivered" else "",
                       (purchase + timedelta(days=25)).strftime(fmt)])
        n_items = rng.choices([1, 2, 3, 4], [78, 14, 6, 2])[0]
        total = Decimal("0")
        for seq in range(1, n_items + 1):
            pid, _cat = rng.choice(products)
            price = _money(rng, 9.9, 140) if rng.random() > 0.06 else _money(rng, 520, 2400)
            freight = _money(rng, 7, 45)
            total += price + freight
            items.append([oid, seq, pid, _hid(rng), (purchase + timedelta(days=3)).strftime(fmt), str(price), str(freight)])
        mix = rng.random()
        if mix < 0.72:
            plan = [("credit_card", rng.choice([1, 1, 1, 2, 3, 4, 6, 8, 10]), total)]
        elif mix < 0.88:
            plan = [("boleto", 1, total)]
        elif mix < 0.94:
            v = (total * Decimal("0.3")).quantize(Decimal("0.01"))
            plan = [("voucher", 1, v), ("credit_card", rng.choice([1, 2, 3]), total - v)]
        else:
            plan = [("debit_card", 1, total)]
        for sq, (ptype, inst, val) in enumerate(plan, 1):
            pays.append([oid, sq, ptype, inst, str(val)])
        if rng.random() < 0.62:
            score = rng.choices([1, 2, 3, 4, 5], [9, 5, 8, 20, 58])[0]
            title, msg = rng.choice(BAD) if score <= 2 else ("", rng.choice(OK))
            reviews.append([_hid(rng), oid, score, title, msg, delivered.strftime(fmt), delivered.strftime(fmt)])

    def w(name, header, rows):
        with open(out_dir / name, "w", newline="", encoding="utf-8") as f:
            cw = csv.writer(f)
            cw.writerow(header)
            cw.writerows(rows)

    w("olist_customers_dataset.csv", ["customer_id", "customer_unique_id", "customer_zip_code_prefix", "customer_city", "customer_state"], customers)
    w("olist_orders_dataset.csv", ["order_id", "customer_id", "order_status", "order_purchase_timestamp", "order_approved_at",
                                   "order_delivered_carrier_date", "order_delivered_customer_date", "order_estimated_delivery_date"], orders)
    w("olist_order_items_dataset.csv", ["order_id", "order_item_id", "product_id", "seller_id", "shipping_limit_date", "price", "freight_value"], items)
    w("olist_order_payments_dataset.csv", ["order_id", "payment_sequential", "payment_type", "payment_installments", "payment_value"], pays)
    w("olist_products_dataset.csv", ["product_id", "product_category_name", "product_name_lenght", "product_description_lenght",
                                     "product_photos_qty", "product_weight_g", "product_length_cm", "product_height_cm", "product_width_cm"],
      [[pid, cat, 40, 300, 2, 500, 20, 10, 15] for pid, cat in products])
    w("product_category_name_translation.csv", ["product_category_name", "product_category_name_english"], [[c[0], c[1]] for c in CATEGORIES])
    w("olist_order_reviews_dataset.csv", ["review_id", "order_id", "review_score", "review_comment_title", "review_comment_message",
                                          "review_creation_date", "review_answer_timestamp"], reviews)
    (out_dir / "SOURCE.txt").write_text("synthetic\n")
    return out_dir
