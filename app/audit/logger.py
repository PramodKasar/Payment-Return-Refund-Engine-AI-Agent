"""Audit trail + PII-minimising structured logging + optional LangSmith trace ids."""
from __future__ import annotations

import json
import logging
import re

from app.config import now, settings
from app.db.models import AuditLog

log = logging.getLogger("refund_engine.audit")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_PHONE = re.compile(r"\b(?:\+?55\s?)?\(?\d{2}\)?\s?9?\d{4}[-\s]?\d{4}\b")
_CPF = re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b")
_CARD = re.compile(r"\b(?:\d[ -]?){13,19}\b")


def mask_email(email: str) -> str:
    local, _, domain = (email or "").partition("@")
    return f"{local[:1]}***@{domain}" if domain else "***"


def scrub(text: str) -> str:
    """Remove emails, phones, CPF and card numbers from anything that is logged."""
    t = _EMAIL.sub(lambda m: mask_email(m.group(0)), text or "")
    for rx, repl in ((_CPF, "[cpf]"), (_CARD, "[card]"), (_PHONE, "[phone]")):
        t = rx.sub(repl, t)
    return t


def current_trace_id() -> str | None:
    try:
        from langsmith.run_helpers import get_current_run_tree

        rt = get_current_run_tree()
        return str(rt.trace_id) if rt is not None else None
    except Exception:  # noqa: BLE001
        return None


def traced(name: str):
    """LangSmith tracing decorator; a no-op unless LANGSMITH_API_KEY is configured."""
    def deco(fn):
        if not settings.langsmith_api_key:
            return fn
        try:
            from langsmith import traceable

            return traceable(name=name, run_type="chain", project_name=settings.langsmith_project)(fn)
        except Exception:  # noqa: BLE001
            return fn
    return deco


def log_decision(session, *, session_id: str, order_id: str | None, decision: str | None, clause_ids, reasoning: str,
                 guardrails, risk_flags, event: str = "decision", trace_id: str | None = None) -> AuditLog:
    row = AuditLog(ts=now(), session_id=session_id, order_id=order_id, event=event, decision=decision, clause_ids=list(clause_ids or []),
                   reasoning=scrub(reasoning)[:2000], guardrails=[g if isinstance(g, dict) else g.as_dict() for g in (guardrails or [])],
                   risk_flags=list(risk_flags or []), trace_id=trace_id or current_trace_id())
    session.add(row)
    log.info(json.dumps({"event": event, "session": session_id, "order": order_id, "decision": decision, "clauses": list(clause_ids or []),
                         "guardrails_failed": [g["name"] for g in row.guardrails if not g["passed"]], "trace_id": row.trace_id}))
    return row
