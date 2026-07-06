import time

import pytest

import state_manager as sm
from config import COOLDOWN_MINUTES


SYMBOL = "TESTUSDT"


@pytest.fixture(autouse=True)
def clean_state():
    sm.reset_symbol(SYMBOL)
    yield
    sm.reset_symbol(SYMBOL)


def test_default_state():
    st = sm.get_state(SYMBOL)
    assert st["symbol"] == SYMBOL
    assert st["status"] == "SCANNING"
    assert st["last_exit_time"] == 0.0
    assert st["order_list_id"] is None


def test_set_and_update_fields():
    sm.set_state(SYMBOL, "POSITION_OPEN", buy_price=100.0, quantity=0.5, order_list_id=42)
    st = sm.get_state(SYMBOL)
    assert st["status"] == "POSITION_OPEN"
    assert st["buy_price"] == 100.0
    assert st["quantity"] == 0.5
    assert st["order_list_id"] == 42

    sm.update_fields(SYMBOL, last_error="x")
    assert sm.get_state(SYMBOL)["last_error"] == "x"


def test_invalid_status_rejected():
    with pytest.raises(ValueError):
        sm.set_state(SYMBOL, "NOT_A_STATE")


def test_cooldown_logic():
    now = time.time()
    sm.update_fields(SYMBOL, last_exit_time=now - 10)
    assert sm.in_cooldown(SYMBOL, COOLDOWN_MINUTES * 60) is True

    sm.update_fields(SYMBOL, last_exit_time=now - (COOLDOWN_MINUTES * 60 + 5))
    assert sm.in_cooldown(SYMBOL, COOLDOWN_MINUTES * 60) is False


def test_corrupt_state_recovers(tmp_path, monkeypatch):
    # write garbage into the state file
    path = sm._path_for(SYMBOL)
    path.parent.mkdir(exist_ok=True)
    path.write_text("{not_valid_json", encoding="utf-8")
    st = sm.get_state(SYMBOL)
    assert st["status"] == "SCANNING"  # auto-recovered


def test_open_positions_filter():
    sm.set_state(SYMBOL, "POSITION_OPEN", buy_price=1, quantity=1, order_list_id=1)
    opens = sm.open_positions()
    assert any(p["symbol"] == SYMBOL for p in opens)
