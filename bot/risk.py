"""
Risk gates: position tier, daily loss cap, slot counting.
Pure logic — no exchange calls here.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from config import (
    BASE_DIR,
    DAILY_LOSS_CAP_USDT,
    MAX_LOSSES_PER_DAY,
    MAX_SLOTS_HARD_CAP,
    MIN_TRADE_USDT,
    POSITION_TIERS,
    POST_LOSS_COOLDOWN_MINUTES,
    SAFE_BALANCE_FACTOR,
)

logger = logging.getLogger(__name__)

DAILY_FILE = BASE_DIR / "state" / "_daily_pnl.json"
# Reentrant: halt_reason() calls daily_loss_hit() while already holding the lock.
_DAILY_LOCK = threading.RLock()


# ----- Position sizing ---------------------------------------------------
def safe_balance(free_usdt: float) -> float:
    return max(0.0, float(free_usdt) * SAFE_BALANCE_FACTOR)


def max_coins_for(safe_usdt: float) -> int:
    """
    Tier lookup using boundaries (low, high, slots). low is inclusive only
    for the very first row (< 12 -> 0). For all others use strict > low and
    <= high. Anything above the last row gets the hard cap.
    """
    if safe_usdt < POSITION_TIERS[0][1]:  # < 12 USDT
        return 0
    for low, high, slots in POSITION_TIERS:
        if low == 0.0:
            # Skip the < 12 row already handled above.
            continue
        if safe_usdt > low - 1e-9 and safe_usdt <= high + 1e-9:
            # `>` strict from spec, but inclusive of the upper bound.
            # The tuple uses (12, 50, 1) meaning 12 < x <= 50, etc.
            if safe_usdt > low:
                return slots
    # Above the highest defined tier
    last_high = POSITION_TIERS[-1][1]
    if safe_usdt > last_high:
        return MAX_SLOTS_HARD_CAP
    return 0


def per_trade_size(free_usdt: float) -> tuple[float, int]:
    """
    Returns (trade_amount_usdt, max_slots).
    trade_amount_usdt = 0 means do not trade.
    """
    sb = safe_balance(free_usdt)
    slots = max_coins_for(sb)
    if slots <= 0:
        return 0.0, 0
    amount = sb / slots
    if amount < MIN_TRADE_USDT:
        return 0.0, slots
    return amount, slots


# ----- Slot accounting ---------------------------------------------------
def slot_available(open_positions_count: int, max_slots: int) -> bool:
    return open_positions_count < max_slots


# ----- Daily PnL tracker -------------------------------------------------
def _today_key(now: float | None = None) -> str:
    ts = now if now is not None else time.time()
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")


def _load() -> dict[str, Any]:
    if not DAILY_FILE.exists():
        return {}
    try:
        with DAILY_FILE.open("r", encoding="utf-8") as f:
            return json.load(f) or {}
    except (json.JSONDecodeError, OSError) as exc:
        logger.error("Daily PnL file unreadable: %s. Resetting.", exc)
        return {}


def _save(data: dict[str, Any]) -> None:
    DAILY_FILE.parent.mkdir(exist_ok=True)
    tmp = DAILY_FILE.with_suffix(DAILY_FILE.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, sort_keys=True)
    tmp.replace(DAILY_FILE)


def _default_day() -> dict[str, Any]:
    return {
        "pnl": 0.0,
        "trades": 0,
        "wins": 0,
        "losses": 0,
        "consec_losses": 0,
        "halted": False,
        "halt_reason": None,
        "last_loss_ts": 0.0,
    }


def record_realized_pnl(pnl_usdt: float, now: float | None = None) -> dict[str, Any]:
    """
    Update day stats. Triggers halts:
      - daily loss cap reached
      - max losing trades per day reached
    """
    with _DAILY_LOCK:
        data = _load()
        key = _today_key(now)
        day = {**_default_day(), **data.get(key, {})}
        pnl = float(pnl_usdt)
        day["pnl"] = float(day["pnl"]) + pnl
        day["trades"] = int(day["trades"]) + 1
        ts = now if now is not None else time.time()
        if pnl < 0:
            day["losses"] = int(day["losses"]) + 1
            day["consec_losses"] = int(day["consec_losses"]) + 1
            day["last_loss_ts"] = float(ts)
        elif pnl > 0:
            day["wins"] = int(day["wins"]) + 1
            day["consec_losses"] = 0

        if day["pnl"] <= -DAILY_LOSS_CAP_USDT:
            day["halted"] = True
            day["halt_reason"] = day.get("halt_reason") or "daily_loss_cap"
        if int(day["losses"]) >= MAX_LOSSES_PER_DAY:
            day["halted"] = True
            day["halt_reason"] = day.get("halt_reason") or "max_losses_per_day"
        data[key] = day
        _save(data)
        return day


def today_pnl(now: float | None = None) -> float:
    with _DAILY_LOCK:
        data = _load()
        day = data.get(_today_key(now), {})
        return float(day.get("pnl", 0.0))


def today_trade_count(now: float | None = None) -> int:
    with _DAILY_LOCK:
        data = _load()
        day = data.get(_today_key(now), {})
        return int(day.get("trades", 0))


def today_loss_count(now: float | None = None) -> int:
    with _DAILY_LOCK:
        data = _load()
        day = data.get(_today_key(now), {})
        return int(day.get("losses", 0))


def today_consec_losses(now: float | None = None) -> int:
    with _DAILY_LOCK:
        data = _load()
        day = data.get(_today_key(now), {})
        return int(day.get("consec_losses", 0))


def _active_halt_reason(day: dict) -> str | None:
    """Current halt from live thresholds only (ignores stale flags)."""
    if float(day.get("pnl", 0.0)) <= -DAILY_LOSS_CAP_USDT:
        return "daily_loss_cap"
    if int(day.get("losses", 0)) >= MAX_LOSSES_PER_DAY:
        return "max_losses_per_day"
    return None


def daily_loss_hit(now: float | None = None) -> bool:
    """True if ANY halt condition is in effect for today."""
    with _DAILY_LOCK:
        data = _load()
        day = data.get(_today_key(now), {})
        return _active_halt_reason(day) is not None


def halt_reason(now: float | None = None) -> str | None:
    """Human-readable reason if currently halted, else None."""
    with _DAILY_LOCK:
        data = _load()
        day = data.get(_today_key(now), {})
        return _active_halt_reason(day)


def in_post_loss_cooldown(now: float | None = None) -> bool:
    """Global pause for POST_LOSS_COOLDOWN_MINUTES after any losing exit."""
    with _DAILY_LOCK:
        data = _load()
        day = data.get(_today_key(now), {})
        last = float(day.get("last_loss_ts", 0.0) or 0.0)
        if last <= 0:
            return False
        ts = now if now is not None else time.time()
        return (ts - last) < POST_LOSS_COOLDOWN_MINUTES * 60


def set_halted(value: bool, now: float | None = None, reason: str | None = None) -> None:
    with _DAILY_LOCK:
        data = _load()
        key = _today_key(now)
        day = {**_default_day(), **data.get(key, {})}
        day["halted"] = bool(value)
        if value and reason:
            day["halt_reason"] = reason
        if not value:
            day["halt_reason"] = None
        data[key] = day
        _save(data)


def reset_today(now: float | None = None) -> None:
    """Test helper — clears today's PnL row."""
    with _DAILY_LOCK:
        data = _load()
        data.pop(_today_key(now), None)
        _save(data)
