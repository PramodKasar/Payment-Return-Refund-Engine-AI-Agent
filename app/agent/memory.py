"""Per-session conversation memory + security/verification state."""
from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field


@dataclass
class SessionContext:
    session_id: str
    messages: list = field(default_factory=list)          # Anthropic-format message history
    verified_order_id: str | None = None
    verified_customer_unique_id: str | None = None
    failed_verifications: int = 0
    injection_blocking: bool = False                      # sticky for the session
    injection_categories: list = field(default_factory=list)
    decision: dict | None = None                          # last ACCEPTED decision
    decision_order_id: str | None = None
    last_eligibility: dict | None = None
    last_risk: dict | None = None
    outcome: dict | None = None                           # return/refund/escalation ids and statuses
    msg_times: list = field(default_factory=list)
    refund_attempts: int = 0
    turn: int = 0
    trace_ids: list = field(default_factory=list)
    guardrail_log: list = field(default_factory=list)     # guardrail results of the latest turn
    llm_used: str = ""                                     # backend that produced the latest reply (shows fallbacks)
    llm_error: str = ""
    created: float = field(default_factory=time.time)


class SessionStore:
    def __init__(self, max_sessions: int = 5000, ttl_seconds: int = 6 * 3600):
        self._d: dict = {}
        self._lock = threading.Lock()
        self.max_sessions, self.ttl = max_sessions, ttl_seconds

    def get(self, session_id: str | None) -> SessionContext:
        with self._lock:
            self._evict()
            sid = session_id or uuid.uuid4().hex
            if sid not in self._d:
                self._d[sid] = SessionContext(session_id=sid)
            return self._d[sid]

    def drop(self, session_id: str) -> None:
        with self._lock:
            self._d.pop(session_id, None)

    def _evict(self) -> None:
        cutoff = time.time() - self.ttl
        for k in [k for k, v in self._d.items() if v.created < cutoff]:
            del self._d[k]
        while len(self._d) >= self.max_sessions:
            self._d.pop(next(iter(self._d)))
