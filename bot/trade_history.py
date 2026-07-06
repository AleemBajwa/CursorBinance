"""
Persistent log of closed bot trades for the dashboard.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path
from typing import Any, Optional

from config import BASE_DIR

logger = logging.getLogger(__name__)

HISTORY_FILE = BASE_DIR / "state" / "trade_history.json"
_MAX_TRADES = 500
_LOCK = threading.Lock()

_EXIT_LABELS: dict[str, str] = {
    "btc_dump": "BTC dump exit",
    "time_hard": "Max hold (hard)",
    "time_flat": "Flat timeout (no BE)",
    "orphan_auto": "Orphan recovery",
    "orphan_no_bot_qty": "Cleared (no bot qty)",
    "rebracket_failed_after_cancel": "Re-bracket failed",
    "stale_position_cleared": "Stale position cleared",
    "oco_tp": "Take profit (OCO)",
    "oco_sl": "Stop loss (OCO)",
    "oco_fill": "OCO filled",
    "close_failed": "Close failed",
}


def _base_asset(symbol: str) -> str:
    return symbol[:-4] if symbol.endswith("USDT") else symbol


def exit_reason_label(reason: str) -> str:
    if not reason:
        return "Unknown"
    key = reason.split(":")[0].strip()
    if key in _EXIT_LABELS:
        return _EXIT_LABELS[key]
    return key.replace("_", " ").title()


def infer_oco_exit_reason(
    oco_status: dict,
    st: dict,
    exit_price: float,
) -> str:
    """Guess TP vs SL from OCO order list or fill price vs entry."""
    for order in oco_status.get("orders") or []:
        if str(order.get("status", "")).upper() != "FILLED":
            continue
        otype = str(order.get("type") or "").upper()
        if "STOP" in otype:
            return "oco_sl"
        if "LIMIT" in otype:
            return "oco_tp"

    buy = float(st.get("buy_price") or 0)
    if buy > 0 and exit_price > 0:
        if exit_price >= buy * 1.003:
            return "oco_tp"
        if exit_price <= buy * 0.997:
            return "oco_sl"
    return "oco_fill"


def _load_all() -> list[dict[str, Any]]:
    if not HISTORY_FILE.exists():
        return []
    try:
        with HISTORY_FILE.open("r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            return list(data.get("trades") or [])
    except (json.JSONDecodeError, OSError) as exc:
        logger.warning("trade_history load failed: %s", exc)
    return []


def _save_all(trades: list[dict[str, Any]]) -> None:
    HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = HISTORY_FILE.with_suffix(".json.tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(trades, f, indent=2)
    tmp.replace(HISTORY_FILE)


def record_close(
    *,
    symbol: str,
    st: dict,
    sell_qty: float,
    exit_price: float,
    pnl_usdt: float,
    reason: str,
    exit_kind: str = "market",
) -> dict[str, Any]:
    """
    Append one closed trade. `st` is the position state before it is cleared.
    """
    sym = symbol.upper()
    qty = float(sell_qty or 0)
    px = float(exit_price or 0)
    bot_qty = float(st.get("quantity") or 0)
    cost = float(st.get("cost_usdt") or 0)
    buy_price = float(st.get("buy_price") or 0)
    entered_at = float(st.get("entered_at") or 0)

    if cost > 0 and bot_qty > 0 and qty > 0:
        invested = cost * (qty / bot_qty)
    elif buy_price > 0 and qty > 0:
        invested = buy_price * qty
    else:
        invested = 0.0

    returned = invested + float(pnl_usdt)
    pnl_pct = (float(pnl_usdt) / invested * 100.0) if invested > 0 else 0.0
    closed_at = time.time()
    hold_min = (
        (closed_at - entered_at) / 60.0 if entered_at > 0 else None
    )

    row: dict[str, Any] = {
        "id": f"{sym}-{int(closed_at * 1000)}",
        "symbol": sym,
        "token": _base_asset(sym),
        "closed_at": closed_at,
        "entered_at": entered_at if entered_at > 0 else None,
        "hold_minutes": round(hold_min, 1) if hold_min is not None else None,
        "quantity": qty,
        "entry_price": buy_price if buy_price > 0 else None,
        "exit_price": px if px > 0 else None,
        "invested_usdt": round(invested, 4),
        "returned_usdt": round(returned, 4),
        "pnl_usdt": round(float(pnl_usdt), 4),
        "pnl_pct": round(pnl_pct, 2),
        "exit_reason": reason,
        "exit_label": exit_reason_label(reason),
        "exit_kind": exit_kind,
    }

    with _LOCK:
        trades = _load_all()
        trades.insert(0, row)
        if len(trades) > _MAX_TRADES:
            trades = trades[:_MAX_TRADES]
        _save_all(trades)

    return row


def list_trades(limit: Optional[int] = None) -> list[dict[str, Any]]:
    """Newest first."""
    with _LOCK:
        trades = _load_all()
    if limit is not None and limit > 0:
        return trades[:limit]
    return trades


def summarize_trades(trades: list[dict[str, Any]]) -> dict[str, Any]:
    if not trades:
        return {
            "count": 0,
            "wins": 0,
            "losses": 0,
            "invested_usdt": 0.0,
            "returned_usdt": 0.0,
            "pnl_usdt": 0.0,
            "pnl_pct": 0.0,
        }
    invested = sum(float(t.get("invested_usdt") or 0) for t in trades)
    returned = sum(float(t.get("returned_usdt") or 0) for t in trades)
    pnl = sum(float(t.get("pnl_usdt") or 0) for t in trades)
    wins = sum(1 for t in trades if float(t.get("pnl_usdt") or 0) > 0)
    losses = sum(1 for t in trades if float(t.get("pnl_usdt") or 0) < 0)
    pnl_pct = ((returned - invested) / invested * 100.0) if invested > 0 else 0.0
    return {
        "count": len(trades),
        "wins": wins,
        "losses": losses,
        "invested_usdt": round(invested, 2),
        "returned_usdt": round(returned, 2),
        "pnl_usdt": round(pnl, 2),
        "pnl_pct": round(pnl_pct, 2),
    }
