import shutil
from pathlib import Path

import pytest

from app.config import settings
from app.db import database

_BASE = {}


@pytest.fixture()
def empty_db(tmp_path):
    database.init_engine(f"sqlite:///{tmp_path / 'test.db'}")
    yield
    database.get_engine().dispose()


@pytest.fixture(autouse=True)
def _fast_settings():
    saved = (settings.retry_base_seconds, settings.gateway_timeout_bps, settings.gateway_error_bps,
             settings.gateway_decline_bps, settings.gateway_fail_after_accept_bps,
             settings.gateway_duplicate_webhook_bps, settings.gateway_reorder_bps, settings.llm_backend)
    settings.llm_backend = "scripted"
    settings.gateway_timeout_bps = settings.gateway_error_bps = settings.gateway_decline_bps = 0
    settings.gateway_fail_after_accept_bps = settings.gateway_duplicate_webhook_bps = settings.gateway_reorder_bps = 0
    yield
    (settings.retry_base_seconds, settings.gateway_timeout_bps, settings.gateway_error_bps,
     settings.gateway_decline_bps, settings.gateway_fail_after_accept_bps,
     settings.gateway_duplicate_webhook_bps, settings.gateway_reorder_bps, settings.llm_backend) = saved


@pytest.fixture(scope="session")
def base_db(tmp_path_factory):
    """Prebuilt Olist-schema DB (synthetic CSVs) with scenarios; copied per test."""
    from scripts import build_orders_db, build_scenarios
    from scripts.synthetic_olist import generate

    d = tmp_path_factory.mktemp("olist")
    raw = generate(d / "raw", n_orders=1300, seed=7)
    url = f"sqlite:///{d / 'base.db'}"
    build_orders_db.build(raw, url, 1200, 7, write_marker=False)
    build_scenarios.build(7)
    database.get_engine().dispose()
    return d / "base.db"


@pytest.fixture()
def db(base_db, tmp_path):
    dst = tmp_path / "work.db"
    shutil.copy(base_db, dst)
    database.init_engine(f"sqlite:///{dst}", create=False)
    yield dst
    database.get_engine().dispose()


def pick_order(tag="in_window", skip=0):
    from sqlalchemy import select
    from app.db.database import session_scope
    from app.db.models import Order, Scenario

    with session_scope() as s:
        sc = list(s.scalars(select(Scenario).where(Scenario.tag == tag)))[skip]
        o = s.get(Order, sc.order_id)
        return o.id, o.paid_minor
