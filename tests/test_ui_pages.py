"""Smoke tests: every Streamlit page renders against the real FastAPI app, and degrades gracefully when the API is down."""
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from app import main
from ui import api_client

ROOT = Path(__file__).resolve().parent.parent
PAGES = ["ui/Home.py", "ui/pages/1_Customer_Chat.py", "ui/pages/2_Admin_Review_Queue.py", "ui/pages/3_Payments_Dashboard.py", "ui/pages/4_Eval_Results.py", "ui/pages/5_Data_Explorer.py"]


@pytest.fixture()
def live(db):
    main._state.clear()
    api_client.set_client(TestClient(main.app))
    yield
    api_client.set_client(None)


@pytest.mark.parametrize("page", PAGES)
def test_page_renders_without_exceptions(live, page):
    at = AppTest.from_file(str(ROOT / page), default_timeout=30).run()
    assert not at.exception, at.exception


@pytest.mark.parametrize("page", PAGES)
def test_page_survives_api_outage(page):
    def down(req):
        raise httpx.ConnectError("refused", request=req)

    api_client.set_client(httpx.Client(transport=httpx.MockTransport(down), base_url="http://api.test"))
    try:
        at = AppTest.from_file(str(ROOT / page), default_timeout=30).run()
        assert not at.exception, at.exception
    finally:
        api_client.set_client(None)


def test_chat_page_full_turn(live):
    at = AppTest.from_file(str(ROOT / "ui/pages/1_Customer_Chat.py"), default_timeout=30).run()
    at.chat_input[0].set_value("Hello, I need help with a return").run()
    assert not at.exception
    texts = [md.value for m in at.chat_message for md in m.markdown]
    assert any("order ID" in x for x in texts), texts


def test_data_explorer_review_intelligence_button(live):
    at = AppTest.from_file(str(ROOT / "ui/pages/5_Data_Explorer.py"), default_timeout=60).run()
    assert not at.exception
    next(b for b in at.button if "Analyse reviews" in b.label).click().run()
    assert not at.exception, at.exception
    assert any("Offline keyword classifier" in md.value for md in at.markdown)


def test_chat_sample_order_to_decision_card(live):
    """Full UI path: pick a real order, send the prefilled claim, get a decision card back."""
    at = AppTest.from_file(str(ROOT / "ui/pages/1_Customer_Chat.py"), default_timeout=60).run()
    start = next(b for b in at.button if b.label == "Start with this order")
    start.click().run()
    assert not at.exception, at.exception
    html = " ".join(md.value for md in at.markdown)
    assert "dcard" in html and "DECISION" in html


def test_admin_page_shows_ai_brief(live):
    from sqlalchemy import select
    from app.db.database import session_scope
    from app.db.models import Customer, Order, Scenario

    with session_scope() as s:
        sc = list(s.scalars(select(Scenario).where(Scenario.tag == "high_value")))[0]
        o = s.get(Order, sc.order_id)
        oid, email = o.id, s.get(Customer, o.customer_id).email
    main.get_agent().chat("ui-admin", f"Order {oid}, email {email}. I changed my mind and want to return it.")
    at = AppTest.from_file(str(ROOT / "ui/pages/2_Admin_Review_Queue.py"), default_timeout=60).run()
    assert not at.exception
    next(b for b in at.button if "AI case brief" in b.label).click().run()
    assert not at.exception, at.exception
    assert any("Suggested action" in md.value for md in at.markdown)
