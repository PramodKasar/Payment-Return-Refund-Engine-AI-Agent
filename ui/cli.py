"""Optional terminal demo: python -m ui.cli  (talks to the running API)."""
from __future__ import annotations

import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from ui import api_client, components  # noqa: E402


def main() -> None:
    sid = uuid.uuid4().hex
    print("Refund agent CLI. Type 'quit' to exit.")
    while True:
        try:
            msg = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if msg.lower() in ("quit", "exit"):
            break
        r = api_client.chat(sid, msg)
        if not r.ok:
            print(f"[error] {r.error}")
            continue
        print("agent>", r.data["reply"])
        c = r.data["decision_card"]
        if c["decision"]:
            print(f"        [{c['decision']}] {' '.join(c['clause_ids'])} {components.format_brl(c['refund_amount_minor'])} refund={c['refund_status']}")


if __name__ == "__main__":
    main()
