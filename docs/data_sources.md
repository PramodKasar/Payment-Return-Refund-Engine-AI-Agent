# Data sources

**Olist Brazilian E-Commerce Public Dataset** – https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce (CC BY-NC-SA 4.0).
Files used: customers, orders, order_items, order_payments, products, product_category_name_translation, order_reviews.

* `scripts/download_data.py` – Kaggle API, `--csv-dir` (local copy), or `--synthetic` / `--fallback-synthetic`.
* **Real data (default)**: `make data-zip ZIP=archive.zip` (or `--csv-dir`, or the Kaggle API) loads the real Olist CSVs. **All 96,469 delivered orders** are loaded with their items, payments, reviews and customers (`SAMPLE_SIZE=0`, the default; set `SAMPLE_SIZE=N` in `.env` for a random subset of N orders, seed 42). Real-data quirks handled: blank product categories and two untranslated Portuguese categories.
* **Synthetic fallback**: `scripts/synthetic_olist.py` writes CSVs with the exact Olist file names/columns. It is **not real Olist data**; the UI and `/health` show `data_source: synthetic`. The test-suite uses it for fast throw-away databases and never touches the real data marker.
* Prices/freight/payments are parsed with `Decimal` and stored as integer centavos.
* **Emails** – Olist is anonymised, so emails are derived deterministically: `c` + first 12 hex chars of `sha256(customer_unique_id)` + `@example.test`.
* **Rebased dates** – Olist dates are 2016-18. For scenario orders, `delivered_ts` is rebased to `SIMULATED_TODAY - offset days` (purchase shifted equally, `orders.rebased = true`) so day 29/30/31 boundaries are real.
* Optional: Bitext customer-support dataset (Hugging Face) for extra phrasing; not required by any test.
