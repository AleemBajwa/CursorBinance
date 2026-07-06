"""Position accounting: bot qty vs wallet dust, cost basis from fills."""

import time

import pytest

import position_accounting as pa
import state_manager as sm


def test_position_metrics_uses_cost_usdt_not_wallet_qty():
    st = {
        "buy_price": 2011.0,
        "cost_usdt": 782.72,
        "quantity": 0.3892,
        "peak_price": 2012.0,
    }
    pm = pa.position_metrics(st, 2011.6)
    assert pm["invested"] == pytest.approx(782.72, rel=1e-4)
    assert pm["amount"] == pytest.approx(0.3892 * 2011.6, rel=1e-3)
    assert pm["entry"] == pytest.approx(2011.0, rel=1e-3)
    assert abs(pm["pnl_pct"]) < 5.0


def test_position_metrics_with_cost_usdt_matches_entry_times_qty():
    st = {
        "buy_price": 2.508,
        "cost_usdt": 868.52,
        "quantity": 346.3,
        "peak_price": 2.509,
    }
    pm = pa.position_metrics(st, 2.49)
    assert pm["invested"] == pytest.approx(868.52, rel=1e-4)
    assert pm["entry"] == pytest.approx(2.508, rel=1e-4)


def test_normalize_does_not_inflate_quantity(monkeypatch):
    sym = "TESTNORMUSDT"
    sm.reset_symbol(sym)
    entered = time.time() - 60
    sm.set_state(
        sym,
        "POSITION_OPEN",
        buy_price=10.0,
        cost_usdt=100.0,
        quantity=10.0,
        entered_at=entered,
        order_list_id=1,
    )
    monkeypatch.setattr(
        pa.exch,
        "fetch_last_price",
        lambda s: 10.0,
    )
    monkeypatch.setattr(
        pa,
        "fetch_buy_fill_since",
        lambda s, t: {"cost_usdt": 100.0, "quantity": 10.0, "buy_price": 10.0},
    )
    pa.normalize_position_state(sym, 50.0)
    st = sm.get_state(sym)
    assert st["quantity"] == pytest.approx(10.0, rel=1e-6)
    assert st["cost_usdt"] == pytest.approx(100.0, rel=1e-4)
    sm.reset_symbol(sym)


def test_compute_tracked_equity_ignores_wallet_dust():
    states = [
        {"symbol": "AAAUSDT", "quantity": 1.0},
    ]
    total = pa.compute_tracked_equity_usdt(states, {"AAAUSDT": 100.0})
    assert total >= 100.0
