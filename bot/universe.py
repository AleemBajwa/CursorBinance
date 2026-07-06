"""
Universe = top N USDT spot pairs by 24h quote volume, minus blacklist.
Refreshed once per day (controlled by caller).
"""
from __future__ import annotations

import logging
import time
from typing import Optional

from config import BLACKLISTED_BASES, QUOTE_ASSET, TOP_N

logger = logging.getLogger(__name__)


def _is_blacklisted_base(base: str) -> bool:
    return base.upper() in BLACKLISTED_BASES


def filter_usdt_pairs(tickers: list[dict]) -> list[dict]:
    """
    Keep only valid <BASE>USDT spot tickers that are not blacklisted.
    `tickers` is the output of client.get_ticker() (24h ticker list).
    """
    out = []
    for t in tickers:
        sym = t.get("symbol", "")
        if not sym.endswith(QUOTE_ASSET):
            continue
        base = sym[: -len(QUOTE_ASSET)]
        if not base or _is_blacklisted_base(base):
            continue
        # Skip leveraged tokens (UP, DOWN, BULL, BEAR) often present on Binance
        upper = base.upper()
        if upper.endswith(("UP", "DOWN", "BULL", "BEAR")):
            continue
        try:
            vol = float(t.get("quoteVolume", 0))
            count = int(t.get("count", 0))
        except (TypeError, ValueError):
            continue
        if vol <= 0 or count <= 0:
            continue
        t["_quote_volume"] = vol
        out.append(t)
    return out


def rank_top_n(tickers: list[dict], n: int = TOP_N) -> list[str]:
    """Return symbols sorted by quote volume desc, capped at n."""
    filtered = filter_usdt_pairs(tickers)
    filtered.sort(key=lambda t: t["_quote_volume"], reverse=True)
    return [t["symbol"] for t in filtered[:n]]


class UniverseManager:
    """
    Holds the current top-N list and refreshes it on demand.
    Pass in a callable that returns Binance 24h tickers.
    """

    def __init__(self, get_tickers, refresh_seconds: int = 24 * 3600) -> None:
        self._get_tickers = get_tickers
        self._refresh_seconds = refresh_seconds
        self._symbols: list[str] = []
        self._last_refresh: float = 0.0

    @property
    def symbols(self) -> list[str]:
        return list(self._symbols)

    def needs_refresh(self, now: Optional[float] = None) -> bool:
        if not self._symbols:
            return True
        if now is None:
            now = time.time()
        return (now - self._last_refresh) >= self._refresh_seconds

    def refresh(self, force: bool = False) -> list[str]:
        if not force and not self.needs_refresh():
            return self._symbols
        try:
            tickers = self._get_tickers()
        except Exception as exc:  # network / API issue
            logger.error("Failed to fetch tickers for universe refresh: %s", exc)
            return self._symbols
        if not tickers:
            logger.warning("Universe refresh returned no tickers; keeping previous list.")
            return self._symbols
        symbols = rank_top_n(tickers, TOP_N)
        if not symbols:
            logger.warning("Universe refresh produced empty list; keeping previous.")
            return self._symbols
        self._symbols = symbols
        self._last_refresh = time.time()
        logger.info("Universe refreshed: %d symbols", len(self._symbols))
        return self._symbols
