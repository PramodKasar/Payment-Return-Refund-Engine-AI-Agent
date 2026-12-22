"""Fetch the Olist dataset into data/raw (never committed).

  python scripts/download_data.py                      # Kaggle API (needs KAGGLE_USERNAME/KAGGLE_KEY or ~/.kaggle/kaggle.json)
  python scripts/download_data.py --csv-dir ~/olist    # copy a local, already-downloaded copy
  python scripts/download_data.py --zip ~/Downloads/archive.zip   # the Kaggle download as-is
  python scripts/download_data.py --synthetic          # Olist-schema synthetic data (offline demo only)
  python scripts/download_data.py --fallback-synthetic # try Kaggle, fall back to synthetic (used by `make data`)
"""
from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

REQUIRED = ["olist_customers_dataset.csv", "olist_orders_dataset.csv", "olist_order_items_dataset.csv",
            "olist_order_payments_dataset.csv", "olist_products_dataset.csv", "olist_order_reviews_dataset.csv",
            "product_category_name_translation.csv"]


def from_local(src: Path, dest: Path) -> None:
    missing = [f for f in REQUIRED if not (src / f).exists()]
    if missing:
        raise FileNotFoundError(f"missing files in {src}: {missing}")
    dest.mkdir(parents=True, exist_ok=True)
    for f in REQUIRED:
        shutil.copy2(src / f, dest / f)
    (dest / "SOURCE.txt").write_text("olist\n")


def from_kaggle(dest: Path) -> None:
    from kaggle.api.kaggle_api_extended import KaggleApi  # import authenticates lazily on some versions

    api = KaggleApi()
    api.authenticate()
    dest.mkdir(parents=True, exist_ok=True)
    api.dataset_download_files("olistbr/brazilian-ecommerce", path=str(dest), unzip=True)
    (dest / "SOURCE.txt").write_text("olist\n")


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--csv-dir", type=Path)
    p.add_argument("--zip", type=Path, help="the Olist archive.zip downloaded from Kaggle")
    p.add_argument("--synthetic", action="store_true")
    p.add_argument("--fallback-synthetic", action="store_true")
    p.add_argument("--dest", type=Path, default=ROOT / "data" / "raw")
    p.add_argument("--orders", type=int, default=4000, help="synthetic only: number of orders")
    a = p.parse_args(argv)
    try:
        if a.zip:
            with tempfile.TemporaryDirectory() as tmp:
                with zipfile.ZipFile(a.zip) as z:
                    z.extractall(tmp)
                root = Path(tmp)
                nested = [d for d in root.iterdir() if d.is_dir()]
                from_local(root if (root / REQUIRED[0]).exists() or not nested else nested[0], a.dest)
        elif a.csv_dir:
            from_local(a.csv_dir, a.dest)
        elif a.synthetic:
            raise RuntimeError("synthetic requested")
        else:
            from_kaggle(a.dest)
        print(f"Olist data ready in {a.dest}")
        return 0
    except (Exception, SystemExit) as exc:  # the kaggle package calls exit() when credentials are missing
        if not (a.synthetic or a.fallback_synthetic):
            print(f"Download failed: {exc}\nUse --csv-dir, --synthetic or --fallback-synthetic.", file=sys.stderr)
            return 1
        from scripts.synthetic_olist import generate

        if not a.synthetic:
            print(f"[warn] Kaggle download unavailable ({type(exc).__name__}: {exc}); generating SYNTHETIC Olist-schema data.")
        generate(a.dest, n_orders=a.orders)
        print(f"Synthetic Olist-schema data written to {a.dest} (NOT real Olist data)")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
