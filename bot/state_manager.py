"""
Per-symbol state, persisted as JSON, thread-safe.

State shape per symbol:
{
    "symbol": "BTCUSDT",
    "status": "SCANNING" | "POSITION_OPEN" | "CRITICAL_ERROR",
    "last_exit_time": 0,             # epoch seconds of last sell
    "buy_price": null,               # average fill price per base unit
    "cost_usdt": null,               # quote USDT spent on the bot buy (from fills)
    "quantity": null,                # base units the bot bought (not full wallet balance)
    "order_list_id": null,            # OCO id
    "entered_at": null,
    "last_error": null,
    "updated_at": 1700000000.0
}
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Optional

from config import STATE_DIR

logger = logging.getLogger(__name__)

_FILE_LOCK = threading.RLock()
_SYMBOL_LOCKS: dict[str, threading.RLock] = {}
_SYMBOL_LOCKS_GUARD = threading.Lock()


VALID_STATUSES = {"SCANNING", "POSITION_OPEN", "CRITICAL_ERROR"}


def _path_for(symbol: str) -> Path:
    safe = symbol.upper().replace("/", "_")
    return STATE_DIR / f"{safe}.json"


def _lock_for(symbol: str) -> threading.RLock:
    with _SYMBOL_LOCKS_GUARD:
        lock = _SYMBOL_LOCKS.get(symbol)
        if lock is None:
            lock = threading.RLock()
            _SYMBOL_LOCKS[symbol] = lock
        return lock


def _default(symbol: str) -> dict[str, Any]:
    return {
        "symbol": symbol,
        "status": "SCANNING",
        "last_exit_time": 0.0,
        "buy_price": None,
        "cost_usdt": None,
        "quantity": None,
        "order_list_id": None,
        "entered_at": None,
        "peak_price": None,
        "be_moved": False,
        "lock_moved": False,
        "trail_moved": False,
        "last_error": None,
        "updated_at": time.time(),
    }


def get_state(symbol: str) -> dict[str, Any]:
    path = _path_for(symbol)
    lock = _lock_for(symbol)
    with lock:
        if not path.exists():
            data = _default(symbol)
            _atomic_write(path, data)
            return data
        try:
            with path.open("r", encoding="utf-8") as f:
                data = json.load(f)
        except (json.JSONDecodeError, OSError) as exc:
            logger.error("Corrupt state for %s: %s. Recreating.", symbol, exc)
            data = _default(symbol)
            _atomic_write(path, data)
            return data
        # Backfill missing keys to keep older states compatible.
        defaults = _default(symbol)
        for k, v in defaults.items():
            data.setdefault(k, v)
        if data.get("status") not in VALID_STATUSES:
            data["status"] = "SCANNING"
        return data


def set_state(symbol: str, status: str, **fields: Any) -> dict[str, Any]:
    if status not in VALID_STATUSES:
        raise ValueError(f"Invalid status: {status}")
    lock = _lock_for(symbol)
    with lock:
        data = get_state(symbol)
        data["status"] = status
        for k, v in fields.items():
            data[k] = v
        data["updated_at"] = time.time()
        _atomic_write(_path_for(symbol), data)
        return data


def update_fields(symbol: str, **fields: Any) -> dict[str, Any]:
    lock = _lock_for(symbol)
    with lock:
        data = get_state(symbol)
        for k, v in fields.items():
            data[k] = v
        data["updated_at"] = time.time()
        _atomic_write(_path_for(symbol), data)
        return data


def all_states() -> list[dict[str, Any]]:
    """Return state for every symbol that has a file."""
    out = []
    with _FILE_LOCK:
        for path in STATE_DIR.glob("*.json"):
            if path.name.startswith("_"):
                continue
            symbol = path.stem
            try:
                out.append(get_state(symbol))
            except Exception as exc:  # never blow up the caller
                logger.error("Failed reading state for %s: %s", symbol, exc)
    return out


def open_positions() -> list[dict[str, Any]]:
    return [s for s in all_states() if s.get("status") == "POSITION_OPEN"]


def in_cooldown(symbol: str, cooldown_seconds: int, now: Optional[float] = None) -> bool:
    if now is None:
        now = time.time()
    data = get_state(symbol)
    last_exit = float(data.get("last_exit_time") or 0.0)
    if last_exit <= 0:
        return False
    return (now - last_exit) < cooldown_seconds


# ----- Internals ----------------------------------------------------------
def _atomic_write(path: Path, data: dict[str, Any]) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with _FILE_LOCK:
        with tmp.open("w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)


# ----- Test / admin helpers ----------------------------------------------
def reset_symbol(symbol: str) -> None:
    """Delete on-disk state for one symbol (use in tests only)."""
    path = _path_for(symbol)
    lock = _lock_for(symbol)
    with lock:
        if path.exists():
            try:
                path.unlink()
            except OSError as exc:
                logger.error("Could not delete state for %s: %s", symbol, exc)


def reset_all() -> None:
    """DANGER: wipe all state files."""
    with _FILE_LOCK:
        for path in STATE_DIR.glob("*.json"):
            try:
                path.unlink()
            except OSError as exc:
                logger.error("Could not delete %s: %s", path, exc)
