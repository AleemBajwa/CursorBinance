"""
Rolling scan journal.

Tracks per-cycle buy-gate evaluations across a rolling window
(default 45 min) and emits a Discord summary highlighting:
- scans / trades / errors counts
- BTC regime stability
- top symbols closest to a BUY (most gates passed) and the rule that
  blocked them on the latest evaluation in the window.
"""
from __future__ import annotations

import logging
import time
from typing import Optional

logger = logging.getLogger(__name__)


# Order of buy gates in evaluate_buy() — higher = closer to BUY.
# The keys match the leading token of each reason string before "(".
_GATE_ORDER: tuple[tuple[str, int], ...] = (
    ("no_price", 0),
    ("insufficient_1h_candles", 0),
    ("insufficient_daily_candles", 1),
    ("ema_daily_unavailable", 1),
    ("below_daily_50ema", 2),
    ("rsi_unavailable", 3),
    ("rsi_low", 3),
    ("rsi_high", 3),
    ("rsi_not_rising", 4),
    ("velocity_unavailable", 5),
    ("velocity_low", 5),
    ("velocity_high", 5),
    ("last_bar_red", 6),
    ("upper_wick_big", 7),
    ("below_1h_20ema", 8),
    ("too_far_above_ema", 9),
    ("24h_drop", 10),
    ("24h_pump", 10),
    ("rs_low", 11),
    ("no_order_book", 12),
    ("bad_order_book", 12),
    ("spread_wide", 12),
    ("obs_depth_low", 13),
)
MAX_SCORE = 14   # score awarded to a full pass (all gates cleared)


def gate_score(reason: str) -> int:
    """Map a reject reason to its position in the gate checklist."""
    if not reason:
        return MAX_SCORE
    head = reason.split("(", 1)[0]
    for key, score in _GATE_ORDER:
        if head == key:
            return score
    return 0


class ScanJournal:
    """Rolling per-window summariser. Not thread-safe; bot loop is single-threaded."""

    def __init__(self, window_seconds: int) -> None:
        self.window = max(60, int(window_seconds))
        self.last_summary_ts = time.time()
        self._reset_counters()

    def _reset_counters(self) -> None:
        self.scans = 0
        self.buys = 0
        self.exits = 0
        self.errors = 0
        self.regime_samples: list[bool] = []
        # best (highest score) result per symbol within the current window
        self.cycle_results: dict[str, dict] = {}

    # ----- recording ------------------------------------------------------
    def start_cycle(self, btc_ok: bool) -> None:
        self.scans += 1
        self.regime_samples.append(bool(btc_ok))

    def record_eval(self, symbol: str, ok: bool, reason: str) -> None:
        if not symbol:
            return
        score = gate_score(reason if not ok else "")
        prev = self.cycle_results.get(symbol)
        if prev is None or score >= prev["score"]:
            self.cycle_results[symbol] = {
                "symbol": symbol,
                "ok": bool(ok),
                "reason": reason if reason else "passed",
                "score": score,
                "last_seen": time.time(),
            }

    def record_buy(self) -> None:
        self.buys += 1

    def record_exit(self) -> None:
        self.exits += 1

    def record_error(self) -> None:
        self.errors += 1

    # ----- emission -------------------------------------------------------
    def due(self, now: Optional[float] = None) -> bool:
        if now is None:
            now = time.time()
        return (now - self.last_summary_ts) >= self.window

    def build_summary(
        self,
        *,
        free_usdt: float,
        open_count: int,
        max_slots: int,
        use_testnet: bool,
    ) -> str:
        regime_total = len(self.regime_samples) or 1
        regime_ok = sum(1 for b in self.regime_samples if b)
        btc_pct = int(round(100.0 * regime_ok / regime_total))

        near_misses = sorted(
            (r for r in self.cycle_results.values() if not r["ok"]),
            key=lambda r: (r["score"], r["symbol"]),
            reverse=True,
        )[:5]

        ready = [r["symbol"] for r in self.cycle_results.values() if r["ok"]]

        env = "TESTNET" if use_testnet else "LIVE"
        mins = self.window // 60
        lines = [
            f"[SUMMARY {mins}m | {env}]",
            f"Scans={self.scans}  Buys={self.buys}  Exits={self.exits}  Errors={self.errors}",
            f"Balance={free_usdt:.2f} USDT  Open={open_count}/{max_slots}",
            f"BTC macro OK: {btc_pct}% of cycles",
        ]
        if ready:
            lines.append(f"Passed all gates this window: {', '.join(ready[:5])}")
        if near_misses:
            lines.append(f"Closest to BUY (gate score / {MAX_SCORE}):")
            for i, r in enumerate(near_misses, 1):
                lines.append(f"  {i}. {r['symbol']:<10} {r['score']:>2}/{MAX_SCORE}  blocked: {r['reason']}")
        else:
            lines.append("No evaluations recorded this window (data missing or universe empty).")
        return "\n".join(lines)

    def maybe_emit(
        self,
        notify_fn,
        *,
        free_usdt: float,
        open_count: int,
        max_slots: int,
        use_testnet: bool,
    ) -> bool:
        """Emit summary via notify_fn(text) if window elapsed. Always resets if emitted."""
        if not self.due():
            return False
        text = self.build_summary(
            free_usdt=free_usdt,
            open_count=open_count,
            max_slots=max_slots,
            use_testnet=use_testnet,
        )
        try:
            notify_fn(text)
        except Exception as exc:
            logger.warning("scan journal notify failed: %s", exc)
        self.last_summary_ts = time.time()
        self._reset_counters()
        return True
