"""Refund worker: submits due PENDING refunds, settles the (mock) gateway and delivers its webhooks."""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select  # noqa: E402

from app.config import now, settings  # noqa: E402
from app.db import database  # noqa: E402
from app.db.models import Refund  # noqa: E402
from app.payments import refund_service as rs  # noqa: E402
from app.payments.gateway_base import InvalidSignature  # noqa: E402
from app.payments.mock_gateway import MockGateway  # noqa: E402
from app.payments.retry import RetryPolicy  # noqa: E402
from app.payments.webhooks import handle_webhook  # noqa: E402


def _deliver(raw: bytes, sig: str):
    with database.session_scope() as s:
        return handle_webhook(s, raw, sig)


def run_once(gateway=None, policy: RetryPolicy | None = None) -> dict:
    gateway = gateway or MockGateway()
    stats = {}
    with database.session_scope() as s:
        due = [r.id for r in s.scalars(select(Refund).where(Refund.state == "PENDING").order_by(Refund.id))
               if r.next_attempt_at is None or r.next_attempt_at <= now()]
    for rid in due:
        res = rs.process_refund(database.session_scope, rid, gateway, policy)
        stats[res] = stats.get(res, 0) + 1
    stats["settled"] = gateway.settle_pending()
    stats["webhooks"] = gateway.flush_webhooks(_deliver)
    return stats


def drain(gateway=None, policy: RetryPolicy | None = None, max_rounds: int = 25) -> None:
    """Run until nothing is left to do (used by tests and the demo)."""
    gateway = gateway or MockGateway()
    for _ in range(max_rounds):
        st = run_once(gateway, policy)
        if not any(st.get(k, 0) for k in ("submitted", "settled", "webhooks", "retry_scheduled", "declined", "dead_lettered")):
            break


def loop(interval: float = 3.0):
    gw = MockGateway()
    while True:
        run_once(gw)
        time.sleep(interval)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--loop", action="store_true")
    a = ap.parse_args()
    database.init_engine()
    print(run_once()) if not a.loop else loop()
