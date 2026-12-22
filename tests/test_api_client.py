import httpx
import pytest

from ui import api_client


@pytest.fixture(autouse=True)
def _reset():
    yield
    api_client.set_client(None)


def _client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler), base_url="http://api.test")


def test_success_and_json():
    api_client.set_client(_client(lambda req: httpx.Response(200, json={"status": "ok"})))
    r = api_client.health()
    assert r.ok and r.data["status"] == "ok"


def test_timeout_is_handled_and_get_retried():
    calls = []

    def handler(req):
        calls.append(1)
        raise httpx.ReadTimeout("slow", request=req)

    api_client.set_client(_client(handler))
    r = api_client.metrics()
    assert not r.ok and "too long" in r.error and len(calls) == 2      # GET retried once


def test_post_not_retried_on_timeout():
    calls = []

    def handler(req):
        calls.append(1)
        raise httpx.ReadTimeout("slow", request=req)

    api_client.set_client(_client(handler))
    assert not api_client.chat("s", "hi").ok and len(calls) == 1


def test_connection_error_message():
    def handler(req):
        raise httpx.ConnectError("refused", request=req)

    api_client.set_client(_client(handler))
    r = api_client.health()
    assert not r.ok and "Cannot reach the API" in r.error


@pytest.mark.parametrize("status,body,expected", [(400, {"detail": "bad key"}, "bad key"), (409, {"detail": "conflict"}, "conflict"),
                                                  (422, {"detail": [{"msg": "too short"}]}, "too short"), (500, None, "HTTP 500")])
def test_api_errors(status, body, expected):
    api_client.set_client(_client(lambda req: httpx.Response(status, json=body) if body else httpx.Response(status, text="boom")))
    r = api_client.escalations()
    assert not r.ok and r.status == status and expected in r.error


def test_resolve_sends_idempotency_key():
    seen = {}

    def handler(req):
        seen.update(req.headers)
        return httpx.Response(200, json={"id": 1, "state": "approved"})

    api_client.set_client(_client(handler))
    assert api_client.resolve_escalation(1, "approve", "looks fine", "ana", "k-1").ok
    assert seen["idempotency-key"] == "k-1"
    api_client.resolve_escalation(1, "approve", "looks fine", "ana")
    assert seen["idempotency-key"] != "k-1"            # auto-generated when absent


def test_non_json_body_handled():
    api_client.set_client(_client(lambda req: httpx.Response(200, text="<html>")))
    r = api_client.metrics()
    assert r.ok and r.data is None


def test_localhost_is_normalised_to_ipv4_loopback(monkeypatch):
    """Windows resolves 'localhost' to ::1 first and stalls; the client must use 127.0.0.1."""
    monkeypatch.setenv("API_URL", "http://localhost:8000/")
    assert api_client.api_url() == "http://127.0.0.1:8000"
    monkeypatch.setenv("API_URL", "https://api.example.com")
    assert api_client.api_url() == "https://api.example.com"
