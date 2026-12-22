"""Reconciliation job: python -m workers.reconcile_job"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import database  # noqa: E402
from app.payments.mock_gateway import MockGateway  # noqa: E402
from app.payments.reconciliation import run_reconciliation  # noqa: E402


def run(gateway=None) -> dict:
    return run_reconciliation(gateway or MockGateway())


if __name__ == "__main__":
    database.init_engine()
    print(json.dumps(run(), indent=2))
