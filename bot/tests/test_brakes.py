"""
Tests for the new safety brakes added on top of the rotation bot:
- BtcRegimeTracker: requires N consecutive cycles of BTC > 50d EMA
- manage_open_position: BE move, profit lock, time-flat exit, hard time exit, BTC-dump exit
- startup_reconcile orphan detection (basic)
"""
from __future__ import annotations

import time
from types import SimpleNamespace
from typing import Any

import numpy as np
import pandas as pd
import pytest

import bot
import config
import indicators
import state_manager as sm


# ----- BtcRegimeTracker --------------------------------------------------
def test_regime_tracker_needs_consecutive_ok():
    t = bot.BtcRegimeTracker(required_cycles=3)
    assert t.is_stable() is False
    assert t.update(True) is False
    assert t.update(True) is False
    assert t.update(True) is True
    assert t.is_stable() is True
    # one False resets the streak immediately
    assert t.update(False) is False
    assert t.streak == 0
    # need to rebuild the streak from scratch
    t.update(True)
    t.update(True)
    assert t.is_stable() is False
    t.update(True)
    assert t.is_stable() is True


# ----- manage_open_position helpers --------------------------------------
class _FakeExch:
    """In-memory replacement for exchange_interface during management tests."""

    def __init__(self, *, last_price: float):
        self.last_price = last_price
        self.cancel_calls: list[tuple[str, int]] = []
        self.market_sells: list[tuple[str, float]] = []
        self.oco_calls: list[dict] = []
        self.next_order_list_id = 999

    def fetch_last_price(self, symbol: str):
        return self.last_price

    def cancel_oco(self, symbol: str, oco_id: int):
        self.cancel_calls.append((symbol, int(oco_id)))
        return {"orderListId": oco_id, "listStatusType": "ALL_DONE"}

    def place_market_sell(self, symbol: str, quantity: float):
        self.market_sells.append((symbol, float(quantity)))
        return {"executedQty": str(quantity), "orderId": 1}

    def place_oco_sell(self, **kwargs):
        self.oco_calls.append(kwargs)
        self.next_order_list_id += 1
        return {"orderListId": self.next_order_list_id, "listStatusType": "EXEC_STARTED"}


@pytest.fixture
def fake_exch(monkeypatch):
    fx = _FakeExch(last_price=100.0)
    monkeypatch.setattr(bot.exch, "fetch_last_price", fx.fetch_last_price)
    monkeypatch.setattr(bot.exch, "cancel_oco", fx.cancel_oco)
    monkeypatch.setattr(bot.exch, "place_market_sell", fx.place_market_sell)
    monkeypatch.setattr(bot.exch, "place_oco_sell", fx.place_oco_sell)
    monkeypatch.setattr(
        bot.exch,
        "adjust_oco_sell_prices",
        lambda sym, last, tp, stop: (tp, stop),
    )

    def _account_qty(symbol: str) -> float:
        return float(sm.get_state(symbol).get("quantity") or 0)

    monkeypatch.setattr(bot, "_account_base_qty", _account_qty)
    return fx


def _open_position(symbol: str, *, buy_price: float, qty: float, entered_minutes_ago: float = 0.0,
                   be_moved: bool = False, lock_moved: bool = False, trail_moved: bool = False):
    sm.reset_symbol(symbol)
    sm.set_state(
        symbol, "POSITION_OPEN",
        buy_price=buy_price,
        quantity=qty,
        order_list_id=123,
        entered_at=time.time() - entered_minutes_ago * 60,
        be_moved=be_moved,
        lock_moved=lock_moved,
        trail_moved=trail_moved,
    )


def test_be_move_triggers_at_threshold(fake_exch):
    sym = "BEMOVEUSDT"
    _open_position(sym, buy_price=100.0, qty=1.0)
    # +0.8% gross (above BE_TRIGGER_PCT=0.7%)
    fake_exch.last_price = 100.0 * (1.0 + config.BE_TRIGGER_PCT + 0.001)
    bot.manage_open_position(sym, df_btc_1h=None, btc_dump=False)
    st = sm.get_state(sym)
    assert st["status"] == "POSITION_OPEN"
    assert st["be_moved"] is True
    assert fake_exch.cancel_calls and fake_exch.oco_calls
    # SL was placed at entry × (1 + BE_STOP_PCT)
    placed = fake_exch.oco_calls[-1]
    assert float(placed["stop_price"]) == pytest.approx(100.0 * (1.0 + config.BE_STOP_PCT), abs=1e-6)
    sm.reset_symbol(sym)


def test_be_move_not_triggered_below_threshold(fake_exch):
    sym = "NOBEUSDT"
    _open_position(sym, buy_price=100.0, qty=1.0)
    fake_exch.last_price = 100.0 * 1.003  # +0.3%, below BE trigger
    bot.manage_open_position(sym, df_btc_1h=None, btc_dump=False)
    st = sm.get_state(sym)
    assert st["be_moved"] is False
    assert not fake_exch.cancel_calls
    sm.reset_symbol(sym)


def test_profit_lock_triggers_and_skips_be(fake_exch):
    sym = "LOCKUSDT"
    _open_position(sym, buy_price=100.0, qty=1.0)
    # +1.0% gross — between LOCK_TRIGGER (1.0%) and TRAIL_TRIGGER (1.7%)
    fake_exch.last_price = 100.0 * (1.0 + config.LOCK_TRIGGER_PCT + 0.001)
    bot.manage_open_position(sym, df_btc_1h=None, btc_dump=False)
    st = sm.get_state(sym)
    assert st["lock_moved"] is True and st["be_moved"] is True
    assert st["trail_moved"] is False
    placed = fake_exch.oco_calls[-1]
    assert float(placed["stop_price"]) == pytest.approx(100.0 * (1.0 + config.LOCK_STOP_PCT), abs=1e-6)
    sm.reset_symbol(sym)


def test_trail_step_triggers_and_marks_all_flags(fake_exch):
    """At +1.7% gross, SL ratchets up to +1.1% and all 3 flags set."""
    sym = "TRAILUSDT"
    _open_position(sym, buy_price=100.0, qty=1.0)
    fake_exch.last_price = 100.0 * (1.0 + config.TRAIL_TRIGGER_PCT + 0.001)
    bot.manage_open_position(sym, df_btc_1h=None, btc_dump=False)
    st = sm.get_state(sym)
    assert st["trail_moved"] is True
    assert st["lock_moved"] is True and st["be_moved"] is True
    placed = fake_exch.oco_calls[-1]
    assert float(placed["stop_price"]) == pytest.approx(100.0 * (1.0 + config.TRAIL_STOP_PCT), abs=1e-6)
    sm.reset_symbol(sym)


def test_trail_does_not_re_trigger(fake_exch):
    """Once trail_moved is set, further price moves do nothing (no double-bracket)."""
    sym = "NOREUSDT"
    _open_position(sym, buy_price=100.0, qty=1.0,
                   be_moved=True, lock_moved=True, trail_moved=True)
    fake_exch.last_price = 100.0 * 1.025  # well above trail trigger
    bot.manage_open_position(sym, df_btc_1h=None, btc_dump=False)
    assert fake_exch.cancel_calls == []
    assert fake_exch.oco_calls == []
    sm.reset_symbol(sym)


def test_trail_ordering_beats_lock_when_both_eligible(fake_exch):
    """If price jumps straight to +2% (past both lock and trail), trail wins (most protective)."""
    sym = "JUMPUSDT"
    _open_position(sym, buy_price=100.0, qty=1.0)
    fake_exch.last_price = 100.0 * 1.020   # +2.0% — past lock AND trail
    bot.manage_open_position(sym, df_btc_1h=None, btc_dump=False)
    st = sm.get_state(sym)
    assert st["trail_moved"] is True
    placed = fake_exch.oco_calls[-1]
    # Stop must be at TRAIL level (+1.1%), not the lower LOCK level (+0.6%)
    assert float(placed["stop_price"]) == pytest.approx(100.0 * (1.0 + config.TRAIL_STOP_PCT), abs=1e-6)
    sm.reset_symbol(sym)


def test_time_flat_exits_when_no_be_after_threshold(fake_exch):
    sym = "TIMEFLATUSDT"
    _open_position(sym, buy_price=100.0, qty=1.0,
                   entered_minutes_ago=config.MAX_HOLD_FLAT_MINUTES + 1)
    fake_exch.last_price = 100.0  # still flat, never reached BE
    bot.manage_open_position(sym, df_btc_1h=None, btc_dump=False)
    assert fake_exch.market_sells == [(sym, 1.0)]
    st = sm.get_state(sym)
    assert st["status"] == "SCANNING"
    assert st["last_error"] == "time_flat"
    sm.reset_symbol(sym)


def test_time_hard_exits_even_when_be_moved(fake_exch):
    sym = "TIMEHARDUSDT"
    _open_position(sym, buy_price=100.0, qty=1.0,
                   entered_minutes_ago=config.MAX_HOLD_HARD_MINUTES + 1,
                   be_moved=True, lock_moved=False)
    fake_exch.last_price = 100.1
    bot.manage_open_position(sym, df_btc_1h=None, btc_dump=False)
    assert fake_exch.market_sells == [(sym, 1.0)]
    st = sm.get_state(sym)
    assert st["status"] == "SCANNING"
    assert st["last_error"] == "time_hard"
    sm.reset_symbol(sym)


def test_btc_dump_exits_immediately(fake_exch):
    sym = "BTCDUMPUSDT"
    _open_position(sym, buy_price=100.0, qty=2.0)
    fake_exch.last_price = 101.0
    bot.manage_open_position(sym, df_btc_1h=None, btc_dump=True)
    assert fake_exch.market_sells == [(sym, 2.0)]
    st = sm.get_state(sym)
    assert st["status"] == "SCANNING"
    assert st["last_error"] == "btc_dump"
    sm.reset_symbol(sym)


# ----- _market_close failure path ---------------------------------------
def test_startup_reconcile_ignores_untracked_balances(monkeypatch):
    """
    Testnet seeds the account with random non-zero balances. They are not
    bot-managed positions. startup_reconcile must NOT touch state for symbols
    we never marked POSITION_OPEN.
    """
    for s in sm.open_positions():
        sm.reset_symbol(s["symbol"])

    monkeypatch.setattr(
        bot.exch, "get_open_positions_from_account",
        lambda: {"LUNA": 6854.0, "DGB": 18446.0, "UAH": 18466.0},
    )
    monkeypatch.setattr(bot.exch, "get_open_oco_orders", lambda symbol=None: [])
    notified: list[str] = []
    monkeypatch.setattr(bot.notifications, "notify_error", lambda msg: notified.append(msg))
    monkeypatch.setattr(bot.notifications, "notify_warning", lambda msg: notified.append(msg))

    bot.startup_reconcile()

    for asset in ("LUNA", "DGB", "UAH"):
        st = sm.get_state(f"{asset}USDT")
        assert st["status"] == "SCANNING"
        sm.reset_symbol(f"{asset}USDT")
    assert notified == []


def test_startup_reconcile_recovers_tracked_position(monkeypatch):
    """If state says POSITION_OPEN + balance + matching OCO -> rebind to bracket id."""
    sym = "TRKDUSDT"
    _open_position(sym, buy_price=10.0, qty=5.0)
    sm.update_fields(sym, order_list_id=None)  # missing bracket id

    monkeypatch.setattr(bot.exch, "get_open_positions_from_account",
                        lambda: {"TRKD": 5.0})
    monkeypatch.setattr(bot.exch, "get_open_oco_orders",
                        lambda symbol=None: [{"orderListId": 555, "symbol": sym}])
    bot.startup_reconcile()
    st = sm.get_state(sym)
    assert st["status"] == "POSITION_OPEN"
    assert st["order_list_id"] == 555
    sm.reset_symbol(sym)


def test_orphan_recovery_sells_bot_qty_not_full_wallet(monkeypatch):
    """Wallet dust must not be sold on orphan recovery."""
    sym = "DUSTUSDT"
    sm.set_state(
        sym, "POSITION_OPEN",
        buy_price=10.0, cost_usdt=50.0, quantity=5.0,
        order_list_id=1, entered_at=time.time(),
    )
    sells: list[float] = []
    monkeypatch.setattr(bot.exch, "get_open_positions_from_account",
                        lambda: {"DUST": 50.0})
    monkeypatch.setattr(bot.exch, "get_open_oco_orders", lambda symbol=None: [])
    monkeypatch.setattr(bot.exch, "cancel_oco", lambda s, oid: {"ok": True})
    monkeypatch.setattr(
        bot.exch, "place_market_sell",
        lambda s, q: sells.append(q) or {"orderId": 1},
    )
    monkeypatch.setattr(bot.exch, "fetch_last_price", lambda s: 10.0)
    monkeypatch.setattr(bot.notifications, "notify_trade", lambda *a, **k: None)
    monkeypatch.setattr(bot.notifications, "notify_error", lambda m: None)

    bot.reconcile_account_positions()
    assert sells == [5.0]
    assert sm.get_state(sym)["status"] == "SCANNING"
    sm.reset_symbol(sym)


def test_startup_reconcile_auto_sells_orphan(monkeypatch):
    """Tracked position with balance but no OCO -> auto market-sell and SCANNING."""
    sym = "NOBRACKETUSDT"
    _open_position(sym, buy_price=10.0, qty=5.0)
    sells: list[tuple[str, float]] = []
    monkeypatch.setattr(bot.exch, "get_open_positions_from_account",
                        lambda: {"NOBRACKET": 5.0})
    monkeypatch.setattr(bot.exch, "get_open_oco_orders", lambda symbol=None: [])
    monkeypatch.setattr(bot.exch, "cancel_oco", lambda s, oid: {"ok": True})
    monkeypatch.setattr(
        bot.exch, "place_market_sell",
        lambda s, q: sells.append((s, q)) or {"orderId": 1},
    )
    monkeypatch.setattr(bot.exch, "fetch_last_price", lambda s: 10.0)
    trades: list[str] = []
    monkeypatch.setattr(bot.notifications, "notify_trade", lambda *a, **k: trades.append(str(a)))

    bot.startup_reconcile()
    st = sm.get_state(sym)
    assert st["status"] == "SCANNING"
    assert sells == [(sym, 5.0)]
    assert st.get("last_error") == "orphan_auto"
    sm.reset_symbol(sym)


def test_reconcile_account_restores_critical_when_oco_exists(monkeypatch):
    sym = "RESTOREUSDT"
    sm.set_state(
        sym, "CRITICAL_ERROR",
        buy_price=10.0, quantity=5.0, order_list_id=999,
        entered_at=time.time(), last_error="orphan_balance_no_bracket",
    )
    monkeypatch.setattr(bot.exch, "get_open_positions_from_account",
                        lambda: {"RESTORE": 5.0})
    monkeypatch.setattr(
        bot.exch, "get_open_oco_orders",
        lambda symbol=None: [{"symbol": sym, "orderListId": 555}],
    )
    bot.reconcile_account_positions()
    st = sm.get_state(sym)
    assert st["status"] == "POSITION_OPEN"
    assert st["order_list_id"] == 555
    sm.reset_symbol(sym)


def test_startup_reconcile_clears_stale_position(monkeypatch):
    """Tracked position with no balance -> back to SCANNING."""
    sym = "STALEUSDT"
    _open_position(sym, buy_price=10.0, qty=5.0)
    monkeypatch.setattr(bot.exch, "get_open_positions_from_account", lambda: {})
    monkeypatch.setattr(bot.exch, "get_open_oco_orders", lambda symbol=None: [])
    bot.startup_reconcile()
    st = sm.get_state(sym)
    assert st["status"] == "SCANNING"
    sm.reset_symbol(sym)


def test_market_close_failure_goes_critical(monkeypatch):
    sym = "FAILSELLUSDT"
    _open_position(sym, buy_price=100.0, qty=1.0,
                   entered_minutes_ago=config.MAX_HOLD_HARD_MINUTES + 5)

    monkeypatch.setattr(bot, "_account_base_qty", lambda s: 1.0)
    monkeypatch.setattr(bot.exch, "fetch_last_price", lambda s: 100.0)
    monkeypatch.setattr(bot.exch, "cancel_oco", lambda s, oid: {"ok": True})
    monkeypatch.setattr(bot.exch, "place_market_sell", lambda s, q: None)  # fail
    bot.manage_open_position(sym, df_btc_1h=None, btc_dump=False)
    st = sm.get_state(sym)
    assert st["status"] == "CRITICAL_ERROR"
    assert "close_failed" in (st["last_error"] or "")
    sm.reset_symbol(sym)
