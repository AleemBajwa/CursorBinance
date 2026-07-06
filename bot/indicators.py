"""
Indicator math: RSI, EMA, ROC (velocity), RS vs BTC, OBS checks.

All functions take pandas DataFrames with at least a 'close' column
(indexed 0..N-1, most recent at the end). No external TA library
to stay compatible with Python 3.13.
"""
from __future__ import annotations

from typing import Optional

import numpy as np
import pandas as pd

from config import (
    EMA_1H_PERIOD,
    EMA_DAILY_PERIOD,
    MAX_24H_DROP_PCT,
    MAX_24H_GAIN_PCT,
    MAX_PCT_ABOVE_1H_EMA,
    MAX_SPREAD_PCT,
    MAX_UPPER_WICK_FRACTION,
    OBS_BID_ASK_RATIO_MIN,
    OBS_DEPTH_LEVELS,
    RS_LOOKBACK_HOURS,
    RS_MIN,
    RSI_MAX,
    RSI_MIN,
    RSI_PERIOD,
    RSI_RISING_LOOKBACK,
    VELOCITY_MAX,
    VELOCITY_MIN,
    VELOCITY_PERIOD,
)


# ----- Core math ----------------------------------------------------------
def rsi(series: pd.Series, period: int = RSI_PERIOD) -> pd.Series:
    """
    Wilder's RSI (standard 14-period).
    Returns NaN until `period` bars exist.
    """
    if len(series) < period + 1:
        return pd.Series([np.nan] * len(series), index=series.index)

    delta = series.diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)

    # Wilder's smoothing (EMA with alpha=1/period)
    avg_gain = gain.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    avg_loss = loss.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()

    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    rsi_series = 100.0 - (100.0 / (1.0 + rs))
    return rsi_series.fillna(100.0).where(avg_loss != 0, 100.0)


def ema(series: pd.Series, period: int) -> pd.Series:
    """Exponential moving average."""
    if len(series) < period:
        return pd.Series([np.nan] * len(series), index=series.index)
    return series.ewm(span=period, adjust=False, min_periods=period).mean()


def roc(series: pd.Series, period: int = VELOCITY_PERIOD) -> pd.Series:
    """
    Rate of change in percent over the last `period` bars.
    velocity = (close - close[-period]) / close[-period] * 100
    """
    if len(series) < period + 1:
        return pd.Series([np.nan] * len(series), index=series.index)
    return (series - series.shift(period)) / series.shift(period) * 100.0


# ----- Single-symbol convenience -----------------------------------------
def latest(value: pd.Series) -> Optional[float]:
    """Last non-NaN value or None."""
    if value is None or len(value) == 0:
        return None
    v = value.iloc[-1]
    if pd.isna(v):
        return None
    return float(v)


def calc_rsi(df: pd.DataFrame, period: int = RSI_PERIOD) -> Optional[float]:
    return latest(rsi(df["close"], period))


def calc_rsi_history(df: pd.DataFrame, period: int = RSI_PERIOD) -> pd.Series:
    return rsi(df["close"], period)


def calc_velocity(df: pd.DataFrame, period: int = VELOCITY_PERIOD) -> Optional[float]:
    return latest(roc(df["close"], period))


def calc_ema_1h(df_1h: pd.DataFrame, period: int = EMA_1H_PERIOD) -> Optional[float]:
    return latest(ema(df_1h["close"], period))


def calc_ema_daily(df_1d: pd.DataFrame, period: int = EMA_DAILY_PERIOD) -> Optional[float]:
    return latest(ema(df_1d["close"], period))


def last_bar_up(df_1h: pd.DataFrame) -> bool:
    """Most recent candle: close >= open (price rising/holding, not red)."""
    if len(df_1h) == 0:
        return False
    last = df_1h.iloc[-1]
    return float(last["close"]) > float(last["open"])


def rsi_rising(df: pd.DataFrame, lookback: int = RSI_RISING_LOOKBACK) -> bool:
    """RSI(now) > RSI(now - lookback)."""
    rsi_series = rsi(df["close"])
    if len(rsi_series) < lookback + 1:
        return False
    now = rsi_series.iloc[-1]
    then = rsi_series.iloc[-1 - lookback]
    if pd.isna(now) or pd.isna(then):
        return False
    return float(now) > float(then)


# ----- Relative Strength vs BTC ------------------------------------------
def _window_return(df: pd.DataFrame, bars: int) -> Optional[float]:
    """Percent return over the last `bars` bars based on close."""
    if len(df) < bars + 1:
        return None
    start = float(df["close"].iloc[-1 - bars])
    end = float(df["close"].iloc[-1])
    if start <= 0:
        return None
    return (end - start) / start * 100.0


def calc_rs_vs_btc(
    df_alt_1h: pd.DataFrame,
    df_btc_1h: pd.DataFrame,
    lookback_hours: int = RS_LOOKBACK_HOURS,
) -> Optional[float]:
    """
    RS ratio = (1 + alt_return) / (1 + btc_return).
    >= 1.0 means alt matched BTC, > 1.0 means alt outperformed.

    We use (1+r) form (price ratio) instead of raw return ratio to
    avoid divide-by-zero and sign flips when BTC return ~ 0 or negative.
    """
    alt_ret = _window_return(df_alt_1h, lookback_hours)
    btc_ret = _window_return(df_btc_1h, lookback_hours)
    if alt_ret is None or btc_ret is None:
        return None
    alt_factor = 1.0 + alt_ret / 100.0
    btc_factor = 1.0 + btc_ret / 100.0
    if btc_factor <= 0:
        return None
    return alt_factor / btc_factor


# ----- OBS (Order Book Strength) -----------------------------------------
def obs_spread_pct(best_bid: float, best_ask: float) -> Optional[float]:
    if best_ask <= 0:
        return None
    return (best_ask - best_bid) / best_ask


def obs_depth_ratio(bids: list, asks: list, levels: int = OBS_DEPTH_LEVELS) -> Optional[float]:
    """
    bids / asks are lists of [price_str, qty_str] from Binance order book.
    Returns sum(bid_qty[:levels]) / sum(ask_qty[:levels]) or None on bad input.
    """
    if not bids or not asks:
        return None
    try:
        bid_vol = sum(float(b[1]) for b in bids[:levels])
        ask_vol = sum(float(a[1]) for a in asks[:levels])
    except (TypeError, ValueError, IndexError):
        return None
    if ask_vol <= 0:
        return None
    return bid_vol / ask_vol


# ----- High-level gate checks (used by bot.py) ---------------------------
def passes_rsi(value: Optional[float]) -> bool:
    """RSI in [RSI_MIN, RSI_MAX] — neither too oversold nor overbought."""
    return value is not None and RSI_MIN <= value <= RSI_MAX


def passes_velocity(value: Optional[float]) -> bool:
    """Velocity in (VELOCITY_MIN, VELOCITY_MAX] — momentum present, not parabolic."""
    return value is not None and VELOCITY_MIN < value <= VELOCITY_MAX


def passes_rs(value: Optional[float]) -> bool:
    return value is not None and value >= RS_MIN


def passes_24h_dump_filter(change_24h_pct: Optional[float]) -> bool:
    """coin 24h change > MAX_24H_DROP_PCT (anti falling knife)."""
    if change_24h_pct is None:
        return False
    return change_24h_pct > MAX_24H_DROP_PCT


def passes_24h_pump_filter(change_24h_pct: Optional[float]) -> bool:
    """coin 24h change < MAX_24H_GAIN_PCT (don't chase parabolic moves)."""
    if change_24h_pct is None:
        return False
    return change_24h_pct < MAX_24H_GAIN_PCT


def pct_above_ema(price: float, ema: Optional[float]) -> Optional[float]:
    """How far price is above ema in percent. Negative if below."""
    if ema is None or ema <= 0:
        return None
    return (price - ema) / ema * 100.0


def passes_ema_distance(price: float, ema_1h: Optional[float]) -> bool:
    """Reject if price is too far above 1h 20 EMA (stretched / mean-reversion target)."""
    pct = pct_above_ema(price, ema_1h)
    if pct is None:
        return False
    return pct <= MAX_PCT_ABOVE_1H_EMA


def upper_wick_fraction(df_1h: pd.DataFrame) -> Optional[float]:
    """Upper wick / total range of the last 1h bar. None if range is 0."""
    if df_1h is None or len(df_1h) == 0:
        return None
    last = df_1h.iloc[-1]
    high = float(last["high"])
    low = float(last["low"])
    close = float(last["close"])
    open_ = float(last["open"])
    rng = high - low
    if rng <= 0:
        return None
    body_top = max(open_, close)
    return (high - body_top) / rng


def passes_upper_wick(df_1h: pd.DataFrame) -> bool:
    """Reject if last 1h candle has a big upper wick (supply was hit at the top)."""
    frac = upper_wick_fraction(df_1h)
    if frac is None:
        return False
    return frac < MAX_UPPER_WICK_FRACTION


def passes_spread(spread: Optional[float]) -> bool:
    return spread is not None and spread <= MAX_SPREAD_PCT


def passes_obs_depth(ratio: Optional[float]) -> bool:
    return ratio is not None and ratio >= OBS_BID_ASK_RATIO_MIN


def btc_dropped_recently(df_btc_1h: pd.DataFrame, threshold_pct: float) -> bool:
    """True if BTC dropped >= threshold_pct in the last 1h bar (close vs open)."""
    if df_btc_1h is None or len(df_btc_1h) == 0:
        return False
    last = df_btc_1h.iloc[-1]
    o = float(last["open"])
    c = float(last["close"])
    if o <= 0:
        return False
    change = (c - o) / o * 100.0
    return change <= -abs(threshold_pct)
