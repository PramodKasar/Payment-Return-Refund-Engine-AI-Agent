"""httpx wrapper around the FastAPI backend. Never raises into the UI: every call returns an ApiResult."""
from __future__ import annotations

import os
import uuid
from dataclasses import dataclass, field
from typing import Any

import httpx

DEFAULT_TIMEOUT = httpx.Timeout(20.0, connect=5.0)
_client_override: httpx.Client | None = None


@dataclass
class ApiResult:
    ok: bool
    data: Any = None
    error: str = ""
    status: int = 0


def api_url() -> str:
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:
        pass
    url = os.getenv("API_URL", "http://127.0.0.1:8000").rstrip("/")
    # Windows resolves "localhost" to IPv6 (::1) first, but uvicorn listens on IPv4 only, which stalls every request until the
    # connect timeout. Always talk to the IPv4 loopback address directly.
    return url.replace("//localhost", "//127.0.0.1", 1)


def set_client(client: httpx.Client | None) -> None:
    """Inject a client (tests use FastAPI's TestClient or an httpx.MockTransport client)."""
    global _client_override
    _client_override = client


def _request(method: str, path: str, *, timeout=DEFAULT_TIMEOUT, retries: int = 1, **kw) -> ApiResult:
    attempts = retries + 1 if method == "GET" else 1      # only idempotent reads are retried blindly
    last = ""
    for _ in range(attempts):
        try:
            if _client_override is not None:
                r = _client_override.request(method, path if path.startswith("http") else f"{_client_override.base_url}{path}", **kw)
            else:
                with httpx.Client(base_url=api_url(), timeout=timeout) as c:
                    r = c.request(method, path, **kw)
        except httpx.TimeoutException:
            last = "The server took too long to respond. Please try again."
            continue
        except httpx.TransportError:
            last = f"Cannot reach the API at {api_url()}. Is the backend running (make api)?"
            continue
        except Exception as exc:  # noqa: BLE001
            return ApiResult(False, error=f"Unexpected client error: {type(exc).__name__}")
        try:
            body = r.json()
        except ValueError:
            body = None
        if r.status_code >= 400:
            detail = body.get("detail") if isinstance(body, dict) else None
            if isinstance(detail, list):
                detail = "; ".join(str(d.get("msg", d)) for d in detail)
            return ApiResult(False, data=body, error=str(detail or f"HTTP {r.status_code}"), status=r.status_code)
        return ApiResult(True, data=body, status=r.status_code)
    return ApiResult(False, error=last or "request failed")


def health() -> ApiResult:
    return _request("GET", "/health", timeout=httpx.Timeout(8.0, connect=3.0), retries=1)


def chat(session_id: str, message: str) -> ApiResult:
    return _request("POST", "/chat", json={"session_id": session_id, "message": message}, timeout=httpx.Timeout(60.0, connect=5.0))


def sample_orders() -> ApiResult:
    return _request("GET", "/sample-orders")


def escalations(state: str = "open") -> ApiResult:
    return _request("GET", "/escalations", params={"state": state})


def resolve_escalation(esc_id: int, action: str, note: str, reviewer: str, idempotency_key: str | None = None) -> ApiResult:
    return _request("POST", f"/escalations/{esc_id}/resolve", json={"action": action, "note": note, "reviewer": reviewer},
                    headers={"Idempotency-Key": idempotency_key or uuid.uuid4().hex})


def metrics() -> ApiResult:
    return _request("GET", "/metrics")


def reconcile() -> ApiResult:
    return _request("POST", "/reconcile", timeout=httpx.Timeout(60.0, connect=5.0))


def run_worker() -> ApiResult:
    return _request("POST", "/worker/run")


def eval_report() -> ApiResult:
    return _request("GET", "/eval-report")


def eval_run() -> ApiResult:
    return _request("POST", "/eval-run")


# ---- v2 endpoints ---------------------------------------------------------------------------------
def llm_status() -> ApiResult:
    return _request("GET", "/llm/status", timeout=httpx.Timeout(8.0, connect=3.0), retries=1)


def llm_test() -> ApiResult:
    return _request("POST", "/llm/test", timeout=httpx.Timeout(60.0, connect=5.0))


def policy() -> ApiResult:
    return _request("GET", "/policy")


def case_brief(esc_id: int) -> ApiResult:
    return _request("POST", f"/escalations/{esc_id}/brief", timeout=httpx.Timeout(60.0, connect=5.0))


def review_insights(limit: int = 12, max_score: int = 2) -> ApiResult:
    return _request("GET", "/insights/reviews", params={"limit": limit, "max_score": max_score}, timeout=httpx.Timeout(90.0, connect=5.0))


def analytics_overview() -> ApiResult:
    return _request("GET", "/analytics/overview")


def search_orders(q: str = "", limit: int = 25) -> ApiResult:
    return _request("GET", "/orders/search", params={"q": q, "limit": limit})


def order_detail(order_id: str) -> ApiResult:
    return _request("GET", f"/orders/{order_id}")


def refunds(limit: int = 100) -> ApiResult:
    return _request("GET", "/refunds", params={"limit": limit})


def audit(limit: int = 100) -> ApiResult:
    return _request("GET", "/audit", params={"limit": limit})


def simulate_chargeback(order_id: str, amount_minor: int) -> ApiResult:
    return _request("POST", "/simulate/chargeback", json={"order_id": order_id, "amount_minor": int(amount_minor)})
