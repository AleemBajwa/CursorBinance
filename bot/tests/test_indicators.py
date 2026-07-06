import numpy as np
import pandas as pd
import pytest

import indicators


def _df(closes, opens=None):
    n = len(closes)
    if opens is None:
        opens = closes
    return pd.DataFrame({
        "open": opens,
        "high": closes,
        "low": closes,
        "close": closes,
        "volume": [1.0] * n,
    })


def test_rsi_on_constant_series_handles_zero_loss():
    # All flat -> avg_loss = 0 -> RSI handled as 100 in our impl.
    s = pd.Series([100.0] * 30)
    val = indicators.latest(indicators.rsi(s))
    assert val == 100.0


def test_rsi_rising_after_uptrend():
    # Build an uptrend
    closes = pd.Series(np.linspace(100, 130, 60))
    val = indicators.latest(indicators.rsi(closes))
    assert val is not None and val > 70  # uptrending closes -> high RSI


def test_rsi_in_downtrend_low():
    closes = pd.Series(np.linspace(130, 100, 60))
    val = indicators.latest(indicators.rsi(closes))
    assert val is not None and val < 30


def test_rsi_rising_helper():
    """
    Use a realistic series that goes down then up so RSI can move from
    low-to-high. A perfectly linear uptrend pins RSI at 100 which is not
    "rising" in the literal sense.
    """
    rng = np.random.default_rng(42)
    base_down = np.linspace(120, 100, 30) + rng.normal(0, 0.1, 30)
    base_up = np.linspace(100, 115, 15) + rng.normal(0, 0.1, 15)
    rising = pd.Series(np.concatenate([base_down, base_up]))
    df = _df(rising)
    assert indicators.rsi_rising(df) is True

    # Series that goes up then down -> last bars have RSI falling.
    falling = pd.Series(np.concatenate([base_up, base_down]))
    df2 = _df(falling)
    assert indicators.rsi_rising(df2) is False


def test_roc_velocity():
    closes = pd.Series([100, 101, 102, 103])
    df = _df(closes)
    v = indicators.calc_velocity(df, period=3)
    # (103-100)/100*100 = 3.0
    assert v == pytest.approx(3.0)


def test_last_bar_up_and_down():
    df_up = pd.DataFrame({
        "open":  [10, 10, 10],
        "high":  [11, 11, 11],
        "low":   [9, 9, 9],
        "close": [10, 10, 11],
        "volume":[1, 1, 1],
    })
    df_down = df_up.copy()
    df_down.loc[df_down.index[-1], "close"] = 9.0
    assert indicators.last_bar_up(df_up) is True
    assert indicators.last_bar_up(df_down) is False


def test_ema_basic():
    closes = pd.Series([1.0] * 30)
    val = indicators.latest(indicators.ema(closes, 10))
    assert val == pytest.approx(1.0)


def test_rs_vs_btc_outperformance():
    # Alt up 10%, BTC up 5% over last 24 1h bars
    alt = pd.Series([100 + i * (10 / 30) for i in range(31)])   # ~+10%
    btc = pd.Series([100 + i * (5 / 30) for i in range(31)])    # ~+5%
    df_alt = _df(alt)
    df_btc = _df(btc)
    rs = indicators.calc_rs_vs_btc(df_alt, df_btc, lookback_hours=24)
    assert rs is not None and rs > 1.0


def test_rs_when_btc_flat():
    alt = pd.Series([100 + i * 0.1 for i in range(31)])
    btc = pd.Series([100.0] * 31)
    rs = indicators.calc_rs_vs_btc(_df(alt), _df(btc), lookback_hours=24)
    assert rs is not None and rs > 1.0


def test_obs_spread_pct():
    spread = indicators.obs_spread_pct(99.9, 100.0)
    assert spread == pytest.approx((100.0 - 99.9) / 100.0)
    assert indicators.obs_spread_pct(100.0, 0.0) is None


def test_obs_depth_ratio():
    bids = [["100", "1"], ["99", "2"], ["98", "3"]]
    asks = [["101", "1"], ["102", "1"], ["103", "1"]]
    r = indicators.obs_depth_ratio(bids, asks, levels=3)
    # (1+2+3) / (1+1+1) = 2.0
    assert r == pytest.approx(2.0)
    assert indicators.obs_depth_ratio([], asks) is None
    assert indicators.obs_depth_ratio(bids, []) is None


def test_passes_gates():
    import config

    assert indicators.passes_rsi(50.0) is True
    assert indicators.passes_rsi(config.RSI_MIN - 1) is False
    assert indicators.passes_rsi(config.RSI_MAX + 5) is False
    assert indicators.passes_rsi(None) is False

    assert indicators.passes_velocity(1.0) is True
    assert indicators.passes_velocity(0.7) is True
    assert indicators.passes_velocity(config.VELOCITY_MIN - 0.01) is False
    assert indicators.passes_velocity(config.VELOCITY_MAX + 0.01) is False

    assert indicators.passes_rs(1.2) is True
    assert indicators.passes_rs(config.RS_MIN) is True
    assert indicators.passes_rs(config.RS_MIN - 0.01) is False

    assert indicators.passes_24h_dump_filter(-4.9) is True
    assert indicators.passes_24h_dump_filter(-5.0) is False
    assert indicators.passes_24h_dump_filter(None) is False

    assert indicators.passes_24h_pump_filter(config.MAX_24H_GAIN_PCT - 0.1) is True
    assert indicators.passes_24h_pump_filter(config.MAX_24H_GAIN_PCT) is False
    assert indicators.passes_24h_pump_filter(None) is False

    assert indicators.passes_spread(0.001) is True
    assert indicators.passes_spread(0.01) is False

    assert indicators.passes_obs_depth(1.2) is True
    assert indicators.passes_obs_depth(0.9) is False


def test_passes_ema_distance():
    import config

    cap = config.MAX_PCT_ABOVE_1H_EMA
    assert indicators.passes_ema_distance(100.0 + cap - 0.1, 100.0) is True
    assert indicators.passes_ema_distance(100.0 + cap + 0.1, 100.0) is False
    # missing ema fails
    assert indicators.passes_ema_distance(100.0, None) is False
    # below ema is fine for this check (other gates handle that)
    assert indicators.passes_ema_distance(99.0, 100.0) is True


def test_upper_wick_filter():
    # shooting star: wick fraction 1.0 (always above any MAX_UPPER_WICK_FRACTION)
    df_bad = pd.DataFrame({
        "open": [100.0], "high": [110.0], "low": [100.0], "close": [100.0], "volume": [1.0],
    })
    assert indicators.upper_wick_fraction(df_bad) == pytest.approx(1.0)
    assert indicators.passes_upper_wick(df_bad) is False

    # small upper wick
    df2 = pd.DataFrame({
        "open":  [100.0],
        "high":  [101.2],
        "low":   [100.0],
        "close": [101.0],
        "volume":[1.0],
    })
    assert indicators.passes_upper_wick(df2) is True


def test_btc_dropped_recently():
    # last bar open 100, close 96 -> -4% drop, threshold 2.5 -> True
    df_dump = pd.DataFrame({
        "open":  [100.0, 100.0, 100.0],
        "high":  [101.0, 101.0, 101.0],
        "low":   [95.0,  95.0,  95.0],
        "close": [100.0, 100.0, 96.0],
        "volume":[1.0,   1.0,   1.0],
    })
    assert indicators.btc_dropped_recently(df_dump, 2.5) is True
    # last bar mild: open 100, close 99.5 -> -0.5%, threshold 2.5 -> False
    df_ok = df_dump.copy()
    df_ok.loc[df_ok.index[-1], "close"] = 99.5
    assert indicators.btc_dropped_recently(df_ok, 2.5) is False
    # empty
    assert indicators.btc_dropped_recently(pd.DataFrame(), 2.5) is False
