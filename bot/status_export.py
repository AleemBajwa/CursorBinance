"""
Writes status.json snapshot for the Next.js dashboard.
Bot calls write_status() at the end of each scan loop.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from typing import Any

import state_manager
from config import STATUS_FILE, USE_TESTNET
import risk

logger = logging.getLogger(__name__)

_WRITE_LOCK = threading.Lock()


def build_snapshot(
    *,
    free_usdt: float,
    safe_usdt: float,
    max_slots: int,
    universe: list[str],
    last_scan_ts: float,
    halted: bool,
    notes: str = "",
) -> dict[str, Any]:
    positions = state_manager.open_positions()
    return {
        "version": 1,
        "generated_at": time.time(),
        "use_testnet": USE_TESTNET,
        "halted": halted,
        "notes": notes,
        "account": {
            "free_usdt": free_usdt,
            "safe_usdt": safe_usdt,
            "max_slots": max_slots,
            "open_positions": len(positions),
        },
        "daily": {
            "pnl_usdt": risk.today_pnl(),
            "loss_cap_hit": risk.daily_loss_hit(),
        },
        "universe": universe,
        "positions": [
            {
                "symbol": p.get("symbol"),
                "buy_price": p.get("buy_price"),
                "quantity": p.get("quantity"),
                "order_list_id": p.get("order_list_id"),
                "entered_at": p.get("entered_at"),
            }
            for p in positions
        ],
        "scanning": [
            {
                "symbol": s.get("symbol"),
                "status": s.get("status"),
                "last_exit_time": s.get("last_exit_time"),
                "last_error": s.get("last_error"),
            }
            for s in state_manager.all_states()
        ],
        "last_scan_ts": last_scan_ts,
    }


def write_status(snapshot: dict[str, Any]) -> None:
    tmp = STATUS_FILE.with_suffix(STATUS_FILE.suffix + ".tmp")
    with _WRITE_LOCK:
        try:
            with tmp.open("w", encoding="utf-8") as f:
                json.dump(snapshot, f, indent=2, sort_keys=True, default=str)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, STATUS_FILE)
        except Exception as exc:
            logger.error("write_status failed: %s", exc)
