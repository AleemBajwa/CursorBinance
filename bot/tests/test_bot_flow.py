"""
End-to-end-ish tests for the bot decision flow using a fake exchange.
No network, no real keys.
"""
from __future__ import annotations

import time

import numpy as np
import pandas as pd
import pytest

import bot
import config
import indicators
import state_manager as sm


def _make_uptrend_df(bars: int = 80, start: float = 100.0, end: float = 115.0) -> pd.DataFrame:
    """Realistic up-trending DataFrame (only used for the macro daily filter)."""
    rng = np.random.default_rng(7)
    down = np.linspace(start + 5, start - 2, 25) + rng.normal(0, 0.3, 25)
    up = np.linspace(start - 2, end, bars - 25) + rng.normal(0, 0.3, bars - 25)
    closes = np.concatenate([down, up])
    opens = np.concatenate([[closes[0]], closes[:-1]])
    return pd.DataFrame({
        "open_time": list(range(bars)),
        "open": opens,
        "high": closes + 0.1,
        "low": closes - 0.1,
        "close": closes,
        "volume": [1.0] * bars,
    })


def _make_macro_below(last_alt_price: float = 100.0, bars: int = 70) -> pd.DataFrame:
    """
    Daily series whose 50-EMA sits comfortably BELOW `last_alt_price`, so the
    macro filter (last_price > daily 50 EMA) clears. Used by the moderate-alt
    setup which lives around price 100.
    """
    # Series climbs slowly from 70 to 95. 50 EMA lands ~80 — well below 100.
    rng = np.random.default_rng(7)
    closes = np.linspace(last_alt_price * 0.70, last_alt_price * 0.95, bars) + rng.normal(0, 0.3, bars)
    opens = np.concatenate([[closes[0]], closes[:-1]])
    return pd.DataFrame({
        "open_time": list(range(bars)),
        "open": opens,
        "high": closes + 0.1,
        "low": closes - 0.1,
        "close": closes,
        "volume": [1.0] * bars,
    })


def _make_declining_btc(bars: int = 80) -> pd.DataFrame:
    """BTC firmly down over the last 24 bars so a flat alt clears RS>=1.1."""
    rng = np.random.default_rng(11)
    pre = np.full(bars - 24, 110.0) + rng.normal(0, 0.3, bars - 24)
    last24 = np.linspace(110.0, 95.0, 24) + rng.normal(0, 0.3, 24)
    closes = np.concatenate([pre, last24])
    opens = np.concatenate([[closes[0]], closes[:-1]])
    return pd.DataFrame({
        "open_time": list(range(bars)),
        "open": opens,
        "high": closes + 0.1,
        "low": closes - 0.1,
        "close": closes,
        "volume": [1.0] * bars,
    })


def _make_flat_btc(bars: int = 80, price: float = 100.0) -> pd.DataFrame:
    """BTC barely moving (used by some tests where RS is not the focus)."""
    rng = np.random.default_rng(11)
    closes = np.full(bars, price) + rng.normal(0, 0.05, bars)
    opens = np.concatenate([[closes[0]], closes[:-1]])
    return pd.DataFrame({
        "open_time": list(range(bars)),
        "open": opens,
        "high": closes + 0.1,
        "low": closes - 0.1,
        "close": closes,
        "volume": [1.0] * bars,
    })


def _make_moderate_alt(bars: int = 80) -> pd.DataFrame:
    """
    Moderate setup that should pass ALL the strict brakes:
      - RSI within [45, 60] (high-noise chop with small final uptick keeps RSI ~53)
      - velocity in (0.8, 3]%
      - last bar up, small upper wick
      - price within 4% of 1h 20 EMA
    Designed to be paired with `_make_declining_btc` so RS clears >= 1.1.
    """
    rng = np.random.default_rng(13)
    # noisy chop keeps avg_loss healthy so RSI stays in band even after a final uptick
    chop = 100.0 + rng.normal(0.0, 1.0, bars - 3)
    # last 3 bars: steady 1.0% climb so 3-bar ROC ≈ 1.0%
    end = np.linspace(chop[-1], chop[-1] * 1.01, 4)[1:]
    closes = np.concatenate([chop, end])
    opens = np.concatenate([[closes[0]], closes[:-1]])
    # Tight candles -> tiny wicks (passes upper-wick filter)
    high = np.maximum(opens, closes) + 0.05
    low = np.minimum(opens, closes) - 0.05
    return pd.DataFrame({
        "open_time": list(range(bars)),
        "open": opens,
        "high": high,
        "low": low,
        "close": closes,
        "volume": [1.0] * bars,
    })


def _make_alt_outperforming(bars: int = 80) -> pd.DataFrame:
    """Back-compat alias for tests that just need an outperforming alt."""
    return _make_moderate_alt(bars)


def _make_downtrend_df(bars: int = 80) -> pd.DataFrame:
    rng = np.random.default_rng(9)
    closes = np.linspace(120, 80, bars) + rng.normal(0, 0.2, bars)
    opens = np.concatenate([[closes[0]], closes[:-1]])
    return pd.DataFrame({
        "open_time": list(range(bars)),
        "open": opens,
        "high": closes + 0.1,
        "low": closes - 0.1,
        "close": closes,
        "volume": [1.0] * bars,
    })


def _ob(spread_pct=0.0005, bid_qty=10, ask_qty=5):
    bid_price = 100.0
    ask_price = bid_price * (1.0 + spread_pct)
    return {
        "bids": [[str(bid_price - i * 0.1), str(bid_qty)] for i in range(5)],
        "asks": [[str(ask_price + i * 0.1), str(ask_qty)] for i in range(5)],
    }


# ----- evaluate_buy gate tests -------------------------------------------
def test_evaluate_buy_passes_on_strong_setup():
    df_alt = _make_moderate_alt()
    last_price = float(df_alt["close"].iloc[-1])
    df_daily = _make_macro_below(last_price)
    df_btc_1h = _make_declining_btc()  # BTC down -> alt flat-up beats RS gate
    ok, reason = bot.evaluate_buy(
        symbol="FAKEUSDT",
        df_1h=df_alt,
        df_daily=df_daily,
        df_btc_1h=df_btc_1h,
        change_24h=2.5,
        order_book=_ob(),
        last_price=last_price,
    )
    assert ok, f"Expected pass, got: {reason}"


def test_evaluate_buy_fails_on_downtrend():
    df_alt = _make_downtrend_df()
    df_daily = _make_downtrend_df(bars=70)
    df_btc_1h = _make_uptrend_df(bars=80)
    last_price = float(df_alt["close"].iloc[-1])
    ok, reason = bot.evaluate_buy(
        symbol="FAKEUSDT",
        df_1h=df_alt,
        df_daily=df_daily,
        df_btc_1h=df_btc_1h,
        change_24h=-12.0,
        order_book=_ob(),
        last_price=last_price,
    )
    assert not ok
    assert reason  # some specific failure reason


def test_evaluate_buy_fails_on_wide_spread():
    df = _make_moderate_alt()
    last_price = float(df["close"].iloc[-1])
    df_btc = _make_declining_btc()
    df_daily = _make_macro_below(last_price)
    ok, reason = bot.evaluate_buy(
        symbol="FAKEUSDT",
        df_1h=df,
        df_daily=df_daily,
        df_btc_1h=df_btc,
        change_24h=1.0,
        order_book=_ob(spread_pct=0.05),  # 5% spread
        last_price=last_price,
    )
    assert not ok
    assert "spread" in reason


def test_evaluate_buy_fails_on_24h_dump():
    df = _make_moderate_alt()
    last_price = float(df["close"].iloc[-1])
    df_btc = _make_declining_btc()
    df_daily = _make_macro_below(last_price)
    ok, reason = bot.evaluate_buy(
        symbol="FAKEUSDT",
        df_1h=df,
        df_daily=df_daily,
        df_btc_1h=df_btc,
        change_24h=-7.0,
        order_book=_ob(),
        last_price=last_price,
    )
    assert not ok
    assert "24h_drop" in reason


def test_evaluate_buy_fails_on_24h_pump(monkeypatch):
    """New brake: refuse to chase parabolic 24h movers."""
    import indicators as ind
    monkeypatch.setattr(ind, "MAX_24H_GAIN_PCT", 12.0)
    df = _make_moderate_alt()
    last_price = float(df["close"].iloc[-1])
    df_btc = _make_declining_btc()
    df_daily = _make_macro_below(last_price)
    ok, reason = bot.evaluate_buy(
        symbol="FAKEUSDT",
        df_1h=df,
        df_daily=df_daily,
        df_btc_1h=df_btc,
        change_24h=15.0,
        order_book=_ob(),
        last_price=last_price,
    )
    assert not ok
    assert "24h_pump" in reason


def test_evaluate_buy_fails_on_rsi_high():
    """New brake: refuse to buy overbought (pure uptrend pushes RSI to 100)."""
    rng = np.random.default_rng(99)
    closes = np.linspace(80, 130, 80) + rng.normal(0, 0.2, 80)
    opens = np.concatenate([[closes[0]], closes[:-1]])
    df = pd.DataFrame({
        "open_time": list(range(80)),
        "open": opens,
        "high": closes + 0.1,
        "low": closes - 0.1,
        "close": closes,
        "volume": [1.0] * 80,
    })
    last_price = float(closes[-1])
    df_btc = _make_declining_btc()
    df_daily = _make_macro_below(last_price)
    ok, reason = bot.evaluate_buy(
        symbol="FAKEUSDT",
        df_1h=df,
        df_daily=df_daily,
        df_btc_1h=df_btc,
        change_24h=5.0,
        order_book=_ob(),
        last_price=last_price,
    )
    assert not ok
    # could fail on rsi_high OR too_far_above_ema OR velocity_high — all are valid "no top-buy" brakes
    assert any(g in reason for g in ("rsi_high", "too_far_above_ema", "velocity_high"))


def test_evaluate_buy_fails_on_big_upper_wick():
    """New brake: last 1h candle that printed a big upper wick = supply hit."""
    df = _make_moderate_alt()
    last_idx = df.index[-1]
    prev_close = float(df.iloc[-2]["close"])
    # Keep last close above prev close so rsi_rising / last_bar_up still pass,
    # but stretch high WAY above the body to create a giant upper wick.
    df.loc[last_idx, "open"] = prev_close
    df.loc[last_idx, "close"] = prev_close + 0.2
    df.loc[last_idx, "high"] = prev_close + 5.0   # huge upper wick
    df.loc[last_idx, "low"] = prev_close - 0.05
    last_price = prev_close + 0.2
    df_btc = _make_declining_btc()
    df_daily = _make_macro_below(last_price)
    ok, reason = bot.evaluate_buy(
        symbol="FAKEUSDT",
        df_1h=df,
        df_daily=df_daily,
        df_btc_1h=df_btc,
        change_24h=1.0,
        order_book=_ob(),
        last_price=last_price,
    )
    assert not ok
    assert "upper_wick" in reason


def test_evaluate_buy_fails_on_low_bid_depth():
    df = _make_moderate_alt()
    last_price = float(df["close"].iloc[-1])
    df_btc = _make_declining_btc()
    df_daily = _make_macro_below(last_price)
    ok, reason = bot.evaluate_buy(
        symbol="FAKEUSDT",
        df_1h=df,
        df_daily=df_daily,
        df_btc_1h=df_btc,
        change_24h=1.0,
        order_book=_ob(bid_qty=1, ask_qty=10),
        last_price=last_price,
    )
    assert not ok
    assert "obs_depth" in reason


def test_evaluate_buy_fails_below_daily_ema(monkeypatch):
    monkeypatch.setattr(bot, "REQUIRE_ALT_ABOVE_50D_EMA", True)
    df = _make_moderate_alt()
    # Daily series that ends BELOW its own 50 EMA: bouncing inside a downtrend
    closes = np.concatenate([np.linspace(200, 100, 60), np.linspace(100, 105, 20)])
    df_daily = pd.DataFrame({
        "open_time": list(range(80)),
        "open": closes,
        "high": closes + 0.5,
        "low": closes - 0.5,
        "close": closes,
        "volume": [1.0] * 80,
    })
    df_btc = _make_flat_btc()
    ok, reason = bot.evaluate_buy(
        symbol="FAKEUSDT",
        df_1h=df,
        df_daily=df_daily,
        df_btc_1h=df_btc,
        change_24h=1.0,
        order_book=_ob(),
        last_price=float(closes[-1]),
    )
    assert not ok
    assert reason == "below_daily_50ema"


# ----- Buy execution + double-buy trap -----------------------------------
class FakeExchange:
    def __init__(self, *, buy_ok=True, oco_ok=True):
        self.buy_ok = buy_ok
        self.oco_ok = oco_ok
        self.buy_calls = []
        self.oco_calls = []

    def place_market_buy(self, symbol, quote_amount_usdt):
        self.buy_calls.append((symbol, quote_amount_usdt))
        if not self.buy_ok:
            return None
        # Pretend full fill at $1, qty = quote / 1
        qty = quote_amount_usdt / 1.0
        return {
            "cummulativeQuoteQty": str(quote_amount_usdt),
            "executedQty": str(qty),
            "fills": [{"qty": str(qty), "commission": "0", "commissionAsset": "BNB"}],
        }

    def average_fill_price(self, order):
        return float(order["cummulativeQuoteQty"]) / float(order["executedQty"])

    def net_filled_quantity(self, order, base_asset):
        return float(order["executedQty"])

    def place_oco_sell(self, **kw):
        self.oco_calls.append(kw)
        if not self.oco_ok:
            return None
        return {"orderListId": 123, "listStatusType": "EXEC_STARTED"}


@pytest.fixture
def fake_exchange(monkeypatch):
    fx = FakeExchange()
    monkeypatch.setattr(bot.exch, "place_market_buy", fx.place_market_buy)
    monkeypatch.setattr(bot.exch, "average_fill_price", fx.average_fill_price)
    monkeypatch.setattr(bot.exch, "net_filled_quantity", fx.net_filled_quantity)
    monkeypatch.setattr(bot.exch, "place_oco_sell", fx.place_oco_sell)
    return fx


def test_execute_buy_and_oco_success(fake_exchange):
    sm.reset_symbol("FAKEUSDT")
    ok = bot.execute_buy_and_oco("FAKEUSDT", 50.0)
    assert ok is True
    st = sm.get_state("FAKEUSDT")
    assert st["status"] == "POSITION_OPEN"
    assert st["order_list_id"] == 123
    assert st["buy_price"] == 1.0
    assert st["quantity"] == 50.0
    sm.reset_symbol("FAKEUSDT")


def test_buy_failure_keeps_scanning(monkeypatch):
    fx = FakeExchange(buy_ok=False)
    monkeypatch.setattr(bot.exch, "place_market_buy", fx.place_market_buy)
    sm.reset_symbol("FAKEUSDT")
    ok = bot.execute_buy_and_oco("FAKEUSDT", 50.0)
    assert ok is False
    st = sm.get_state("FAKEUSDT")
    assert st["status"] == "SCANNING"
    sm.reset_symbol("FAKEUSDT")


def test_oco_failure_triggers_critical_error(monkeypatch):
    fx = FakeExchange(buy_ok=True, oco_ok=False)
    monkeypatch.setattr(bot.exch, "place_market_buy", fx.place_market_buy)
    monkeypatch.setattr(bot.exch, "average_fill_price", fx.average_fill_price)
    monkeypatch.setattr(bot.exch, "net_filled_quantity", fx.net_filled_quantity)
    monkeypatch.setattr(bot.exch, "place_oco_sell", fx.place_oco_sell)

    sm.reset_symbol("FAKEUSDT")
    ok = bot.execute_buy_and_oco("FAKEUSDT", 50.0)
    assert ok is False
    st = sm.get_state("FAKEUSDT")
    assert st["status"] == "CRITICAL_ERROR"
    assert st["last_error"]
    sm.reset_symbol("FAKEUSDT")


# ----- TP/SL math sanity --------------------------------------------------
def test_take_profit_and_stop_levels():
    fill = 100.0
    tp = fill * (1.0 + config.TAKE_PROFIT_GROSS_PCT)
    sl = fill * (1.0 - config.STOP_LOSS_PCT)
    # Gross TP must clear net 1.4% after ~0.2% round-trip fees
    assert tp - fill >= 0.014 * fill - 1e-9
    # SL must be 10% below
    assert abs(sl - 90.0) < 1e-6


# ----- in_cooldown wired correctly ---------------------------------------
def test_cooldown_in_scanner():
    sm.reset_symbol("FAKEUSDT")
    sm.update_fields("FAKEUSDT", last_exit_time=time.time() - 10)
    assert sm.in_cooldown("FAKEUSDT", config.COOLDOWN_MINUTES * 60) is True
    sm.update_fields("FAKEUSDT", last_exit_time=time.time() - (config.COOLDOWN_MINUTES * 60 + 5))
    assert sm.in_cooldown("FAKEUSDT", config.COOLDOWN_MINUTES * 60) is False
    sm.reset_symbol("FAKEUSDT")
