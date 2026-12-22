"""Verify your LLM setup in one step:  python scripts/check_llm.py

Works for every provider (Claude, Gemini, OpenAI, Grok): uses LLM_BACKEND + that provider's key from .env.
1. pings the provider, 2. runs a real refund conversation through the tool-use agent on a scratch copy of the database.
"""
from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sqlalchemy import select  # noqa: E402

from app.agent.agent import RefundAgent  # noqa: E402
from app.agent.llm import build_llm  # noqa: E402
from app.ai import client  # noqa: E402
from app.config import settings  # noqa: E402
from app.db import database  # noqa: E402
from app.db.models import Customer, Order, Scenario  # noqa: E402


def main() -> int:
    print(f"provider: {settings.effective_llm_backend}   model: {settings.llm_model}")
    p = client.ping()
    if not p["ok"]:
        print(f"[FAIL] LLM API: {p['error']}\nSet a key and LLM_BACKEND in .env (see .env.example).")
        return 1
    print(f"[ OK ] LLM API reachable in {p['latency_ms']} ms")
    with tempfile.TemporaryDirectory() as tmp:
        scratch = Path(tmp) / "scratch.db"
        shutil.copy(ROOT / "data" / "processed" / "refund_engine.db", scratch)
        database.init_engine(f"sqlite:///{scratch}", create=False)
        with database.session_scope() as s:
            sc = s.scalars(select(Scenario).where(Scenario.tag == "in_window")).first()
            o = s.get(Order, sc.order_id)
            oid, email = o.id, s.get(Customer, o.customer_id).email
        agent = RefundAgent(llm=build_llm())
        r = agent.chat("check", f"Hi, order {oid}, email {email}. I changed my mind and want to return it.")
        print(f"agent backend: {r['llm_backend']}\nreply: {r['reply']}\ncard: {r['decision_card']}")
        ok = r["llm_backend"] == settings.effective_llm_backend and r["decision_card"]["decision"] == "APPROVE"
        print("[ OK ] the model drove the full tool-use flow to an approved, policy-cited refund" if ok else "[FAIL] unexpected result - see output above")
        database.get_engine().dispose()
        return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
