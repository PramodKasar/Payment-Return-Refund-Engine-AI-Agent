"""FastAPI backend: /chat, /refunds, /webhooks/gateway, /escalations, /metrics, /reconcile, /sample-orders, /eval-report, /health."""
from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from contextlib import asynccontextmanager
from datetime import timedelta

from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field, StrictInt
from sqlalchemy import func, select

from app import analytics
from app.agent.agent import RefundAgent
from app.ai import client as claude_client, insights
from app.config import ROOT, now, settings
from app.core import ledger
from app.core.idempotency import IdempotencyConflict, IdempotencyKeyMissing, execute_once
from app.core.state_machine import IllegalTransition, next_return_state
from app.db import database
from app.db.database import session_scope
from app.db.models import (Customer, DeadLetter, Escalation, Order, OrderItem, ReconciliationMismatch, ReconciliationRun,
                           Refund, ReturnRequest, Scenario)
from app.payments import refund_service as rs
from app.payments.gateway_base import InvalidSignature
from app.payments.mock_gateway import MockGateway
from app.payments.reconciliation import run_reconciliation
from app.payments.webhooks import handle_webhook
from app.policy.policy_loader import policy_text
from workers import refund_worker

_state: dict = {}
_lock = threading.Lock()


def get_agent() -> RefundAgent:
    with _lock:
        if "agent" not in _state:
            _state["agent"] = RefundAgent()
        return _state["agent"]


def get_gateway() -> MockGateway:
    with _lock:
        if "gateway" not in _state:
            _state["gateway"] = MockGateway()
        return _state["gateway"]


def _worker_loop(stop: threading.Event):
    while not stop.wait(3.0):
        try:
            refund_worker.run_once(get_gateway())
        except Exception:  # noqa: BLE001
            pass


@asynccontextmanager
async def lifespan(_app):
    database.get_engine()
    stop = threading.Event()
    if settings.enable_worker:
        threading.Thread(target=_worker_loop, args=(stop,), daemon=True).start()
    yield
    stop.set()


app = FastAPI(title="Payment Return & Refund Engine", version="1.0", lifespan=lifespan)


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def home():
    return """<body style="font-family:sans-serif;background:#0B1020;color:#E6E9F5;max-width:640px;margin:60px auto;line-height:1.6">
<h2>💸 Refund Engine API is running</h2>
<p>This is the backend. The app you want to use is the Streamlit UI:</p>
<p>👉 <a style="color:#7C83FF" href="http://localhost:8501">http://localhost:8501</a>
<small>(start it in a second terminal: <code>python -m streamlit run ui/Home.py</code>)</small></p>
<p>API docs: <a style="color:#7C83FF" href="/docs">/docs</a> · health: <a style="color:#7C83FF" href="/health">/health</a></p></body>"""


# ------------------------------------------------------------------------------------------------ models
class ChatIn(BaseModel):
    session_id: str | None = Field(default=None, max_length=80)
    message: str = Field(max_length=4000)


class RefundIn(BaseModel):
    order_id: str
    return_id: StrictInt
    amount_minor: StrictInt = Field(gt=0)


class ResolveIn(BaseModel):
    action: str = Field(pattern="^(approve|reject)$")
    note: str = Field(min_length=5, max_length=1000)
    reviewer: str = Field(default="admin", max_length=80)


class ChargebackIn(BaseModel):
    order_id: str
    amount_minor: StrictInt = Field(gt=0)


# ------------------------------------------------------------------------------------------------ health
@app.get("/health")
def health():
    try:
        with session_scope() as s:
            inv = ledger.invariant(s)
            orders = s.scalar(select(func.count()).select_from(Order))
        src = (ROOT / "data" / "processed" / "data_source.txt")
        return {"status": "ok", "simulated_today": settings.simulated_today.isoformat(), "orders": orders, "ledger_ok": inv["ok"],
                "llm_backend": settings.effective_llm_backend, "data_source": src.read_text().strip() if src.exists() else "unknown",
                "currency": "BRL"}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(503, f"database unavailable: {type(exc).__name__}")


# ------------------------------------------------------------------------------------------------ chat
@app.post("/chat")
def chat(body: ChatIn, background: BackgroundTasks):
    result = get_agent().chat(body.session_id, body.message)
    if result["decision_card"].get("refund_id"):
        background.add_task(refund_worker.run_once, get_gateway())
    return result


@app.get("/sample-orders")
def sample_orders(limit: int = 10):
    """Demo helper: a few real orders (with the synthetic email on file) covering different policy paths."""
    wanted = ["in_window", "day_30", "day_31", "damaged_in_window", "used_item", "bundle", "final_sale", "high_value", "open_dispute", "repeat_returner"]
    out = []
    with session_scope() as s:
        for tag in wanted:
            for sc in s.scalars(select(Scenario).where(Scenario.tag == tag).order_by(Scenario.order_id)):
                if s.scalar(select(ReturnRequest.id).where(ReturnRequest.order_id == sc.order_id)) is not None:
                    continue
                o = s.get(Order, sc.order_id)
                out.append({"order_id": o.id, "email": s.get(Customer, o.customer_id).email, "scenario": tag, "note": sc.note,
                            "claim": sc.claim, "paid_minor": o.paid_minor})
                break
    return out[:limit]


# ------------------------------------------------------------------------------------------------ refunds
def _idem_error(exc):
    if isinstance(exc, IdempotencyKeyMissing):
        raise HTTPException(400, str(exc))
    raise HTTPException(409, str(exc))


@app.post("/refunds", status_code=201)
def create_refund(body: RefundIn, response: Response, idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")):
    if not idempotency_key:
        raise HTTPException(400, "Idempotency-Key header is required")
    try:
        with session_scope() as s:
            ret = s.get(ReturnRequest, body.return_id)
            if ret is None or ret.order_id != body.order_id:
                raise HTTPException(404, "return not found for this order")
            if ret.state not in ("APPROVED", "LABEL_ISSUED", "RECEIVED"):
                raise HTTPException(422, f"return is {ret.state}; refunds require an approved return")
            already = sum(r.amount_minor for r in s.scalars(select(Refund).where(Refund.return_id == ret.id)) if r.state in ("PENDING", "PROCESSING", "SUCCEEDED"))
            if body.amount_minor + already > ret.refund_amount_minor:
                raise HTTPException(422, "amount exceeds what the return was approved for")
            resp, replayed = rs.create_refund_idempotent(s, idempotency_key, order_id=body.order_id, amount_minor=body.amount_minor, return_id=ret.id)
    except (IdempotencyConflict, IdempotencyKeyMissing) as exc:
        _idem_error(exc)
    except rs.RefundError as exc:
        raise HTTPException(422 if exc.code == "limit_exceeded" else 409, f"{exc.code}: {exc}")
    if replayed:
        response.status_code = 200
        response.headers["Idempotent-Replay"] = "true"
    return resp


@app.get("/refunds/{refund_id}")
def get_refund(refund_id: int):
    with session_scope() as s:
        r = s.get(Refund, refund_id)
        if r is None:
            raise HTTPException(404, "not found")
        return rs.refund_dict(r)


@app.post("/returns/{return_id}/received")
def mark_received(return_id: int):
    """Simulated carrier scan (LABEL_ISSUED -> RECEIVED)."""
    try:
        with session_scope() as s:
            r = s.get(ReturnRequest, return_id)
            if r is None:
                raise HTTPException(404, "not found")
            r.state = next_return_state(r.state, "RECEIVED")
            return {"return_id": r.id, "state": r.state}
    except IllegalTransition as exc:
        raise HTTPException(409, str(exc))


@app.post("/webhooks/gateway")
async def gateway_webhook(request: Request, x_signature: str | None = Header(default=None, alias="X-Signature")):
    raw = await request.body()
    try:
        with session_scope() as s:
            return handle_webhook(s, raw, x_signature)
    except InvalidSignature:
        raise HTTPException(401, "invalid signature")
    except (KeyError, ValueError, json.JSONDecodeError):
        raise HTTPException(400, "malformed webhook")


@app.post("/simulate/chargeback")
def simulate_chargeback(body: ChargebackIn):
    ev = get_gateway().chargeback_event(body.order_id, body.amount_minor)
    with session_scope() as s:
        return handle_webhook(s, ev["body"], ev["signature"])


@app.post("/worker/run")
def worker_run():
    return refund_worker.run_once(get_gateway())


# ------------------------------------------------------------------------------------------------ escalations
def _esc_dict(s, e: Escalation, detail: bool = False) -> dict:
    d = {"id": e.id, "kind": e.kind, "order_id": e.order_id, "state": e.state, "amount_minor": e.amount_minor, "clause_ids": e.clause_ids,
         "reasoning": e.reasoning, "risk_flags": e.risk_flags, "created_at": e.created_at.isoformat(), "return_id": e.return_id,
         "refund_id": e.refund_id, "resolution_note": e.resolution_note, "resolved_by": e.resolved_by}
    if detail:
        o = s.get(Order, e.order_id)
        items = list(s.scalars(select(OrderItem).where(OrderItem.order_id == e.order_id).order_by(OrderItem.seq)))
        ret = s.get(ReturnRequest, e.return_id) if e.return_id else None
        d["order"] = {"delivered_on": o.delivered_ts.date().isoformat(), "paid_minor": o.paid_minor,
                      "items": [{"seq": i.seq, "category": i.category, "price_minor": i.price_minor} for i in items]}
        d["return"] = None if ret is None else {"id": ret.id, "state": ret.state, "reason": ret.reason, "condition": ret.condition, "description": ret.description, "item_seqs": ret.item_seqs}
    return d


@app.get("/escalations")
def list_escalations(state: str | None = "open"):
    with session_scope() as s:
        q = select(Escalation).order_by(Escalation.id.desc())
        if state and state != "all":
            q = q.where(Escalation.state == state)
        return [_esc_dict(s, e, detail=True) for e in s.scalars(q.limit(200))]


@app.post("/escalations/{esc_id}/resolve")
def resolve_escalation(esc_id: int, body: ResolveIn, response: Response, idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")):
    if not idempotency_key:
        raise HTTPException(400, "Idempotency-Key header is required")

    def work(s):
        e = s.get(Escalation, esc_id)
        if e is None:
            raise HTTPException(404, "not found")
        if e.state != "open":
            raise HTTPException(409, f"escalation already {e.state}")
        refund = None
        if e.kind == "agent" and e.return_id:
            ret = s.get(ReturnRequest, e.return_id)
            if body.action == "approve":
                ret.state = next_return_state(ret.state, "APPROVED")
                ret.state = next_return_state(ret.state, "LABEL_ISSUED")
                ret.label_code = f"RL-{ret.order_id[:8].upper()}-{ret.id:06d}"
                refund = rs.refund_dict(rs.create_refund(s, order_id=e.order_id, amount_minor=e.amount_minor, return_id=ret.id,
                                                          note=f"human-approved escalation {e.id}"))
            else:
                ret.state = next_return_state(ret.state, "DENIED")
        e.state, e.resolution_note, e.resolved_by, e.resolved_at = ("approved" if body.action == "approve" else "rejected"), body.note, body.reviewer, now()
        return {"id": e.id, "state": e.state, "refund": refund}

    try:
        with session_scope() as s:
            resp, replayed = execute_once(s, idempotency_key, "escalations.resolve", {"id": esc_id, **body.model_dump()}, lambda: work(s))
    except (IdempotencyConflict, IdempotencyKeyMissing) as exc:
        _idem_error(exc)
    except (rs.RefundError, IllegalTransition) as exc:
        raise HTTPException(422, str(exc))
    if replayed:
        response.headers["Idempotent-Replay"] = "true"
    return resp


# ------------------------------------------------------------------------------------------------ metrics / reconcile / evals
@app.get("/metrics")
def metrics():
    with session_scope() as s:
        by_state = dict(s.execute(select(Refund.state, func.count()).group_by(Refund.state)).all())
        refunded = int(s.scalar(select(func.coalesce(func.sum(Refund.amount_minor), 0)).where(Refund.state == "SUCCEEDED")))
        done = by_state.get("SUCCEEDED", 0) + by_state.get("FAILED", 0) + by_state.get("REVERSED", 0)
        rate = None if done == 0 else (by_state.get("SUCCEEDED", 0) * 1000 // done) / 10
        dlq = [{"refund_id": d.refund_id, "reason": d.reason, "attempts": d.attempts, "created_at": d.created_at.isoformat(), "resolved": d.resolved}
               for d in s.scalars(select(DeadLetter).order_by(DeadLetter.id.desc()).limit(50))]
        mism = [{"run_id": m.run_id, "kind": m.kind, "refund_id": m.refund_id, "ours": m.ours, "theirs": m.theirs, "detail": m.detail}
                for m in s.scalars(select(ReconciliationMismatch).order_by(ReconciliationMismatch.id.desc()).limit(20))]
        run = s.scalar(select(ReconciliationRun).order_by(ReconciliationRun.ts.desc()))
        return {"total_refunded_minor": refunded, "success_rate_pct": rate, "failures": by_state.get("FAILED", 0),
                "refunds_by_state": {k: by_state.get(k, 0) for k in ("PENDING", "PROCESSING", "SUCCEEDED", "FAILED", "REVERSED")},
                "ledger": ledger.invariant(s), "dead_letters": dlq, "recent_mismatches": mism,
                "last_reconciliation": None if run is None else {"run_id": run.id, "ts": run.ts.isoformat(), "checked": run.checked, "mismatches": run.mismatches},
                "open_escalations": s.scalar(select(func.count()).select_from(Escalation).where(Escalation.state == "open"))}


# ------------------------------------------------------------------------------------------------ Claude status + AI features
@app.get("/llm/status")
def llm_status():
    return {"backend": settings.effective_llm_backend, "model": settings.llm_model, "configured": claude_client.configured(),
            "features": {"agent": settings.effective_llm_backend != "scripted", "case_briefs": claude_client.enabled(), "review_intelligence": claude_client.enabled()}}


@app.post("/llm/test")
def llm_test():
    return claude_client.ping()


@app.get("/policy")
def policy():
    return {"markdown": policy_text()}


@app.post("/escalations/{esc_id}/brief")
def escalation_brief(esc_id: int):
    with session_scope() as s:
        e = s.get(Escalation, esc_id)
        if e is None:
            raise HTTPException(404, "not found")
        return insights.case_brief(_esc_dict(s, e, detail=True))


@app.get("/insights/reviews")
def review_insights(limit: int = 12, max_score: int = 2):
    with session_scope() as s:
        sample = analytics.review_sample(s, max(1, min(limit, 25)), max(1, min(max_score, 5)))
    res = insights.analyze_reviews(sample)
    by_id = {r["id"]: r for r in res["results"]}
    return {"source": res["source"], "note": res.get("note"),
            "reviews": [{**r, **{k: v for k, v in by_id.get(r["id"], {}).items() if k != "id"}} for r in sample]}


# ------------------------------------------------------------------------------------------------ analytics / explorer
@app.get("/analytics/overview")
def analytics_overview():
    with session_scope() as s:
        return analytics.overview(s)


@app.get("/orders/search")
def orders_search(q: str = "", limit: int = 25):
    with session_scope() as s:
        return analytics.search_orders(s, q, max(1, min(limit, 100)))


@app.get("/orders/{order_id}")
def order_detail(order_id: str):
    with session_scope() as s:
        d = analytics.order_detail(s, order_id)
    if d is None:
        raise HTTPException(404, "order not found")
    return d


@app.get("/refunds")
def list_refunds(limit: int = 100):
    with session_scope() as s:
        return analytics.recent_refunds(s, max(1, min(limit, 500)))


@app.get("/audit")
def audit_log(limit: int = 100):
    with session_scope() as s:
        return analytics.recent_audit(s, max(1, min(limit, 500)))


@app.post("/reconcile")
def reconcile():
    return run_reconciliation(get_gateway())


REPORT_DIR = ROOT / "evals" / "reports"


@app.get("/eval-report")
def eval_report():
    p = REPORT_DIR / "latest.json"
    if not p.exists():
        return {"available": False}
    return {"available": True, **json.loads(p.read_text())}


@app.post("/eval-run")
def eval_run():
    """Launches the eval suite as a subprocess (uses the offline model unless an Anthropic key is configured)."""
    proc = subprocess.Popen([sys.executable, "-m", "evals.run_evals"], cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return {"started": True, "pid": proc.pid}
