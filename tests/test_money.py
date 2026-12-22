import ast
from decimal import Decimal
from pathlib import Path

import pytest

from app.core import money

ROOT = Path(__file__).resolve().parent.parent


def test_parse_and_format():
    assert money.brl_to_minor("129.90") == 12990
    assert money.brl_to_minor("1.234,56") == 123456
    assert money.brl_to_minor(Decimal("0.005")) == 1  # half-up
    assert money.format_brl(123456) == "R$ 1.234,56"
    assert money.format_brl(-5) == "-R$ 0,05"


def test_floats_rejected():
    with pytest.raises(TypeError):
        money.brl_to_minor(1.5)
    with pytest.raises(TypeError):
        money.require_minor(1.0)
    with pytest.raises(TypeError):
        money.require_minor(True)


def test_bps_rounding_and_split():
    assert money.apply_bps(10001, 5000) == 5001  # half-up
    assert money.apply_bps(9999, 1000) == 1000
    parts = money.split_proportional(100, [1, 1, 1])
    assert sum(parts) == 100 and sorted(parts) == [33, 33, 34]


def test_allocate_capped():
    assert money.allocate_capped(150, [100, 100]) == [100, 50]
    with pytest.raises(ValueError):
        money.allocate_capped(250, [100, 100])


MONEY_FILES = ["app/core/money.py", "app/core/ledger.py", "app/core/fees.py", "app/tools/request_refund.py",
               "app/payments/refund_service.py", "app/disputes/chargebacks.py"]


@pytest.mark.parametrize("rel", MONEY_FILES)
def test_no_floats_in_money_code(rel):
    path = ROOT / rel
    if not path.exists():
        pytest.skip(f"{rel} not built yet")
    tree = ast.parse(path.read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, float):
            pytest.fail(f"float literal in {rel}:{node.lineno}")
        if isinstance(node, ast.Name) and node.id == "float":
            pytest.fail(f"float() used in {rel}:{node.lineno}")
        if isinstance(node, ast.Div):
            pytest.fail(f"true division in {rel}")
