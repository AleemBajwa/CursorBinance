"""
Thin wrapper over python-binance for spot + testnet.

- Thread-safe singleton client.
- Stateless balance fetch (no caching).
- Symbol filter helpers (LOT_SIZE, PRICE_FILTER, MIN_NOTIONAL).
- Safe OCO placement helper.
- All network calls have try/except so the bot loop never dies.
"""
from __future__ import annotations

import logging
import math
import threading
import time
from decimal import ROUND_DOWN, Decimal
from typing import Any, Optional

import pandas as pd

from binance.client import Client
from binance.exceptions import BinanceAPIException, BinanceOrderException

from config import (
    BINANCE_API_KEY,
    BINANCE_SECRET_KEY,
    CANDLES_MACRO,
    CANDLES_SIGNAL,
    EMA_DAILY_PERIOD,
    INTERVAL_MACRO,
    INTERVAL_SIGNAL,
    USE_MAINNET_DATA,
    USE_TESTNET,
)

logger = logging.getLogger(__name__)

_CLIENT: Optional[Client] = None
_PUBLIC_CLIENT: Optional[Client] = None
_CLIENT_LOCK = threading.Lock()
_PUBLIC_CLIENT_LOCK = threading.Lock()
_FILTERS_CACHE: dict[str, dict[str, Any]] = {}
_FILTERS_LOCK = threading.Lock()


# ----- Client -------------------------------------------------------------
def get_client() -> Client:
    global _CLIENT
    with _CLIENT_LOCK:
        if _CLIENT is None:
            if not BINANCE_API_KEY or not BINANCE_SECRET_KEY:
                raise RuntimeError(
                    "BINANCE_API_KEY / BINANCE_SECRET_KEY not set. "
                    "Create bot/.env from .env.example."
                )
            _CLIENT = Client(
                BINANCE_API_KEY,
                BINANCE_SECRET_KEY,
                testnet=USE_TESTNET,
            )
            _sync_client_time(_CLIENT)
            logger.info(
                "Binance client initialised (testnet=%s).", USE_TESTNET
            )
        return _CLIENT


def get_public_client() -> Client:
    """
    Anonymous mainnet client for read-only market data.
    Used on testnet so indicators have real history (testnet is capped at ~18 days).
    """
    global _PUBLIC_CLIENT
    with _PUBLIC_CLIENT_LOCK:
        if _PUBLIC_CLIENT is None:
            _PUBLIC_CLIENT = Client()  # no auth, no testnet flag → mainnet public
            logger.info("Public mainnet market-data client initialised.")
        return _PUBLIC_CLIENT


def _data_client() -> Client:
    """Pick the client that should serve market-data reads (klines, ticker, depth)."""
    if USE_MAINNET_DATA:
        try:
            return get_public_client()
        except Exception as exc:
            logger.warning("public client unavailable, falling back to main client: %s", exc)
    return get_client()


def _sync_client_time(client: Client) -> None:
    """
    Fix Binance -1021 'timestamp ahead/behind server' when Windows clock drifts.
    python-binance applies timestamp_offset on signed requests.
    """
    try:
        server_ms = int(client.get_server_time()["serverTime"])
        local_ms = int(time.time() * 1000)
        client.timestamp_offset = server_ms - local_ms
        drift = abs(client.timestamp_offset)
        if drift > 500:
            logger.warning(
                "Clock drift vs Binance server: %d ms (offset applied). "
                "Consider enabling Windows 'Set time automatically'.",
                client.timestamp_offset,
            )
    except Exception as exc:
        logger.warning("Could not sync Binance server time: %s", exc)


def reset_client_for_tests() -> None:
    """Allow tests to swap in a fake."""
    global _CLIENT
    with _CLIENT_LOCK:
        _CLIENT = None


def test_connection() -> bool:
    try:
        get_client().ping()
        return True
    except Exception as exc:
        logger.error("Binance ping failed: %s", exc)
        return False


# ----- Balance ------------------------------------------------------------
def get_asset_balance(asset: str = "USDT") -> dict[str, float]:
    """Live free + locked for one asset. Never cached."""
    try:
        client = get_client()
        bal = client.get_asset_balance(asset=asset)
        if not bal:
            return {"free": 0.0, "locked": 0.0, "total": 0.0}
        free = float(bal.get("free", 0.0) or 0.0)
        locked = float(bal.get("locked", 0.0) or 0.0)
        return {"free": free, "locked": locked, "total": free + locked}
    except BinanceAPIException as exc:
        logger.error("get_asset_balance(%s) API error: %s", asset, exc)
        return {"free": 0.0, "locked": 0.0, "total": 0.0}
    except Exception as exc:
        logger.error("get_asset_balance(%s) unexpected: %s", asset, exc)
        return {"free": 0.0, "locked": 0.0, "total": 0.0}


def get_free_balance(asset: str = "USDT") -> float:
    """Always live; never cached."""
    return get_asset_balance(asset)["free"]


# Assets ignored when marking non-USDT holdings to equity (stables + gas).
_EQUITY_SKIP_ASSETS = frozenset(
    {"USDT", "BUSD", "USDC", "FDUSD", "TUSD", "DAI", "USD1", "RLUSD", "BNB"}
)


def compute_account_equity_usdt(
    *,
    assets_allowlist: Optional[frozenset[str]] = None,
    min_position_usdt: float = 5.0,
) -> dict[str, Any]:
    """
    Mark-to-market account equity from live balances and last prices.
    Returns free/locked USDT, per-asset holdings, and total USDT equity.

    assets_allowlist: when set, only those base assets are valued (plus USDT).
    Use this to ignore testnet seed balances (WBTC, etc.) outside the bot universe.
    """
    usdt = get_asset_balance("USDT")
    free_usdt = usdt["free"]
    locked_usdt = usdt["locked"]
    total = usdt["total"]
    holdings_by_asset: dict[str, float] = {}
    positions: list[dict[str, Any]] = []

    for asset, qty in get_open_positions_from_account().items():
        if qty <= 0:
            continue
        if assets_allowlist is not None and asset not in assets_allowlist:
            continue
        symbol = f"{asset}USDT"
        price = fetch_last_price(symbol)
        if price is None or price <= 0:
            logger.warning("compute_account_equity: no price for %s", symbol)
            continue
        value_usdt = qty * price
        if value_usdt < min_position_usdt:
            continue
        holdings_by_asset[asset] = qty
        positions.append(
            {
                "asset": asset,
                "symbol": symbol,
                "qty": qty,
                "price": price,
                "value_usdt": value_usdt,
            }
        )
        total += value_usdt

    return {
        "free_usdt": free_usdt,
        "locked_usdt": locked_usdt,
        "holdings_by_asset": holdings_by_asset,
        "positions": positions,
        "total_usdt": total,
    }


# ----- Symbol filters -----------------------------------------------------
def get_symbol_filters(symbol: str) -> dict[str, Any]:
    """
    Returns {'step_size': float, 'tick_size': float, 'min_notional': float}.
    Cached per process.
    """
    with _FILTERS_LOCK:
        if symbol in _FILTERS_CACHE:
            return _FILTERS_CACHE[symbol]
    try:
        info = get_client().get_symbol_info(symbol)
    except Exception as exc:
        logger.error("get_symbol_info(%s) failed: %s", symbol, exc)
        return {}
    if not info:
        return {}
    step_size = tick_size = min_notional = 0.0
    for f in info.get("filters", []):
        ftype = f.get("filterType")
        if ftype == "LOT_SIZE":
            step_size = float(f.get("stepSize", 0))
        elif ftype == "PRICE_FILTER":
            tick_size = float(f.get("tickSize", 0))
        elif ftype in ("MIN_NOTIONAL", "NOTIONAL"):
            mn = f.get("minNotional") or f.get("notional") or 0
            try:
                min_notional = float(mn)
            except (TypeError, ValueError):
                min_notional = 0.0
    out = {
        "step_size": step_size,
        "tick_size": tick_size,
        "min_notional": min_notional,
    }
    with _FILTERS_LOCK:
        _FILTERS_CACHE[symbol] = out
    return out


def _decimals_from_step(step: float) -> int:
    if step <= 0:
        return 8
    s = f"{step:.16f}".rstrip("0")
    if "." not in s:
        return 0
    return max(0, len(s.split(".")[1]))


def format_qty(qty: float, step_size: float) -> str:
    if step_size <= 0:
        return f"{qty:.8f}".rstrip("0").rstrip(".")
    d_qty = Decimal(str(qty))
    d_step = Decimal(str(step_size))
    floored = (d_qty // d_step) * d_step
    decimals = _decimals_from_step(step_size)
    return f"{floored:.{decimals}f}"


def format_price(price: float, tick_size: float) -> str:
    if tick_size <= 0:
        return f"{price:.8f}".rstrip("0").rstrip(".")
    d_price = Decimal(str(price))
    d_tick = Decimal(str(tick_size))
    rounded = (d_price / d_tick).to_integral_value(rounding=ROUND_DOWN) * d_tick
    decimals = _decimals_from_step(tick_size)
    return f"{rounded:.{decimals}f}"


# ----- Market data --------------------------------------------------------
def _klines_to_df(raw: list) -> pd.DataFrame:
    if not raw:
        return pd.DataFrame()
    df = pd.DataFrame(
        raw,
        columns=[
            "open_time", "open", "high", "low", "close", "volume",
            "close_time", "quote_volume", "trades",
            "tb_base_vol", "tb_quote_vol", "ignore",
        ],
    )
    for c in ["open", "high", "low", "close", "volume", "quote_volume"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df.dropna(subset=["open", "close"], inplace=True)
    df.reset_index(drop=True, inplace=True)
    return df[["open_time", "open", "high", "low", "close", "volume"]]


def resample_1h_to_daily(df_1h: pd.DataFrame) -> pd.DataFrame:
    """Build daily OHLCV from 1h candles when exchange daily klines are incomplete."""
    if df_1h is None or df_1h.empty:
        return pd.DataFrame()
    df = df_1h.copy()
    df["day"] = pd.to_datetime(df["open_time"], unit="ms", utc=True).dt.floor("D")
    daily = (
        df.groupby("day", sort=True)
        .agg(
            open=("open", "first"),
            high=("high", "max"),
            low=("low", "min"),
            close=("close", "last"),
            volume=("volume", "sum"),
        )
        .reset_index(drop=True)
    )
    return daily[["open", "high", "low", "close", "volume"]]


def fetch_candles(
    symbol: str,
    interval: str = INTERVAL_SIGNAL,
    limit: int = CANDLES_SIGNAL,
) -> pd.DataFrame:
    """Returns DataFrame with columns: open, high, low, close, volume."""
    try:
        raw = _data_client().get_klines(symbol=symbol, interval=interval, limit=limit)
    except Exception as exc:
        logger.error("fetch_candles(%s, %s) failed: %s", symbol, interval, exc)
        return pd.DataFrame()
    return _klines_to_df(raw)


def fetch_candles_paged(
    symbol: str,
    interval: str,
    min_bars: int,
    *,
    page_size: int = 1000,
) -> pd.DataFrame:
    """Fetch at least min_bars candles, walking backwards through history."""
    min_bars = max(1, min_bars)
    chunks: list[list] = []
    end_time: Optional[int] = None
    try:
        while sum(len(c) for c in chunks) < min_bars:
            limit = min(page_size, min_bars - sum(len(c) for c in chunks))
            kwargs: dict[str, Any] = {
                "symbol": symbol,
                "interval": interval,
                "limit": limit,
            }
            if end_time is not None:
                kwargs["endTime"] = end_time
            raw = _data_client().get_klines(**kwargs)
            if not raw:
                break
            chunks.insert(0, raw)
            if len(raw) < limit:
                break
            end_time = int(raw[0][0]) - 1
    except Exception as exc:
        logger.error("fetch_candles_paged(%s, %s) failed: %s", symbol, interval, exc)
        if not chunks:
            return pd.DataFrame()
    merged = [row for chunk in chunks for row in chunk]
    df = _klines_to_df(merged)
    if len(df) > min_bars:
        df = df.iloc[-min_bars:].reset_index(drop=True)
    return df


def fetch_macro_candles(symbol: str) -> pd.DataFrame:
    """
    Daily candles for 50 EMA macro filter.
    Uses native 1d klines; if too short (common on testnet), builds daily from 1h history.
    """
    min_daily = EMA_DAILY_PERIOD + 1
    df_daily = fetch_candles(symbol, INTERVAL_MACRO, CANDLES_MACRO)
    if len(df_daily) >= min_daily:
        return df_daily

    hours_needed = min_daily * 24 + 24  # buffer for partial days
    df_1h = fetch_candles_paged(symbol, INTERVAL_SIGNAL, hours_needed)
    built = resample_1h_to_daily(df_1h)
    if len(built) >= min_daily:
        if len(df_daily) < min_daily:
            logger.info(
                "fetch_macro_candles(%s): using 1h-resampled daily (%d bars, native=%d)",
                symbol, len(built), len(df_daily),
            )
        return built.iloc[-CANDLES_MACRO:].reset_index(drop=True)

    # Return whichever source has more history (caller may still reject if < min_daily)
    if len(built) > len(df_daily):
        return built
    return df_daily


def fetch_signal_candles(symbol: str) -> pd.DataFrame:
    return fetch_candles(symbol, INTERVAL_SIGNAL, CANDLES_SIGNAL)


def fetch_24h_tickers() -> list[dict]:
    try:
        return _data_client().get_ticker()
    except Exception as exc:
        logger.error("get_ticker() failed: %s", exc)
        return []


def fetch_24h_change_pct(symbol: str) -> Optional[float]:
    try:
        t = _data_client().get_ticker(symbol=symbol)
        return float(t.get("priceChangePercent"))
    except Exception as exc:
        logger.error("fetch_24h_change_pct(%s) failed: %s", symbol, exc)
        return None


def fetch_order_book(symbol: str, limit: int = 10) -> Optional[dict]:
    try:
        return _data_client().get_order_book(symbol=symbol, limit=limit)
    except Exception as exc:
        logger.error("get_order_book(%s) failed: %s", symbol, exc)
        return None


def fetch_last_price(symbol: str) -> Optional[float]:
    try:
        t = _data_client().get_symbol_ticker(symbol=symbol)
        return float(t["price"])
    except Exception as exc:
        logger.error("fetch_last_price(%s) failed: %s", symbol, exc)
        return None


# ----- Trading -----------------------------------------------------------
def place_market_buy(symbol: str, quote_amount_usdt: float) -> Optional[dict]:
    """
    Market BUY using quoteOrderQty.
    Returns the order dict on success, None on failure.
    """
    try:
        order = get_client().create_order(
            symbol=symbol,
            side="BUY",
            type="MARKET",
            quoteOrderQty=round(quote_amount_usdt, 2),
        )
        return order
    except (BinanceAPIException, BinanceOrderException) as exc:
        logger.error("place_market_buy(%s, %.2f) API error: %s", symbol, quote_amount_usdt, exc)
        return None
    except Exception as exc:
        logger.error("place_market_buy(%s, %.2f) unexpected: %s", symbol, quote_amount_usdt, exc)
        return None


def average_fill_price(order: dict) -> Optional[float]:
    """Average price = cummulativeQuoteQty / executedQty."""
    try:
        cq = float(order.get("cummulativeQuoteQty", 0))
        eq = float(order.get("executedQty", 0))
        if eq <= 0:
            return None
        return cq / eq
    except (TypeError, ValueError):
        return None


def net_filled_quantity(order: dict, base_asset: str) -> float:
    """
    Quantity actually credited after fees (fees in base asset reduce it).
    """
    total = 0.0
    for fill in order.get("fills") or []:
        try:
            qty = float(fill.get("qty", 0))
        except (TypeError, ValueError):
            continue
        commission = 0.0
        try:
            commission = float(fill.get("commission", 0))
        except (TypeError, ValueError):
            commission = 0.0
        if fill.get("commissionAsset") == base_asset:
            total += qty - commission
        else:
            total += qty
    if total > 0:
        return total
    # Fallback to executedQty if fills are not present
    try:
        return float(order.get("executedQty", 0))
    except (TypeError, ValueError):
        return 0.0


# Minimum gap between last price and OCO legs (SELL bracket).
_OCO_LAST_PRICE_GAP_PCT = 0.003  # 0.3%


def adjust_oco_sell_prices(
    symbol: str,
    last_price: float,
    take_profit_price: float,
    stop_price: float,
) -> Optional[tuple[float, float]]:
    """
    Adjust TP/SL so a SELL OCO satisfies Binance price rules vs last:
      - take profit (limit) above last
      - stop trigger below last
      - take profit > stop

    Returns None if a valid bracket cannot be built (caller should skip re-bracket).
    """
    if last_price <= 0:
        return None
    filters = get_symbol_filters(symbol)
    tick = float(filters.get("tick_size", 0) or 0.00000001)
    if tick <= 0:
        tick = 0.00000001

    max_stop = last_price * (1.0 - _OCO_LAST_PRICE_GAP_PCT)
    min_tp = last_price * (1.0 + _OCO_LAST_PRICE_GAP_PCT)

    stop = min(float(stop_price), max_stop)
    tp = max(float(take_profit_price), min_tp)

    if stop >= last_price or tp <= last_price or tp <= stop:
        return None

    stop = float(format_price(stop, tick))
    tp = float(format_price(tp, tick))
    if stop >= last_price or tp <= last_price or tp <= stop:
        return None
    return tp, stop


def place_oco_sell(
    symbol: str,
    quantity: float,
    take_profit_price: float,
    stop_price: float,
    stop_limit_price: float,
) -> Optional[dict]:
    """
    OCO SELL bracket.

    Uses the new /api/v3/orderList/oco endpoint (above/below schema):
      - aboveType=LIMIT_MAKER, abovePrice=TP            (sell into strength)
      - belowType=STOP_LOSS, belowStopPrice=stop trigger (market exit when hit;
        avoids partial fills from STOP_LOSS_LIMIT)
    The legacy create_oco_order(price=, stopPrice=, stopLimitPrice=) shape was
    rejected by Binance with code -1102 once they migrated this endpoint.
    """
    filters = get_symbol_filters(symbol)
    step = filters.get("step_size", 0.0)
    tick = filters.get("tick_size", 0.0)
    qty_str = format_qty(quantity, step)
    last = fetch_last_price(symbol)
    if last and last > 0:
        adjusted = adjust_oco_sell_prices(symbol, last, take_profit_price, stop_price)
        if adjusted is None:
            logger.error(
                "place_oco_sell(%s): invalid OCO prices vs last=%.8f tp=%.8f stop=%.8f",
                symbol, last, take_profit_price, stop_price,
            )
            return None
        take_profit_price, stop_price = adjusted
        stop_limit_price = stop_price * 0.999

    tp_str = format_price(take_profit_price, tick)
    sp_str = format_price(stop_price, tick)
    try:
        return get_client().create_oco_order(
            symbol=symbol,
            side="SELL",
            quantity=qty_str,
            aboveType="LIMIT_MAKER",
            abovePrice=tp_str,
            belowType="STOP_LOSS",
            belowStopPrice=sp_str,
        )
    except (BinanceAPIException, BinanceOrderException) as exc:
        logger.error("place_oco_sell(%s) API error: %s", symbol, exc)
        return None
    except Exception as exc:
        logger.error("place_oco_sell(%s) unexpected: %s", symbol, exc)
        return None


def get_oco_status(symbol: str, order_list_id: int) -> Optional[dict]:
    """Query OCO list status via GET /api/v3/orderList."""
    client = get_client()
    last_exc: Optional[Exception] = None
    for params in (
        {"symbol": symbol, "orderListId": order_list_id},
        {"orderListId": order_list_id},
    ):
        try:
            return client._get("orderList", True, data=params)
        except Exception as exc:
            last_exc = exc
            continue
    logger.error("get_oco_status(%s, %s) failed: %s", symbol, order_list_id, last_exc)
    return None


def cancel_oco(symbol: str, order_list_id: int) -> Optional[dict]:
    """Cancel an OCO bracket. Required before re-bracketing or hand-selling.

    python-binance 1.0.36 does not expose a public spot `cancel_order_list`,
    so we drop one level down and hit the REST endpoint directly:
        DELETE /api/v3/orderList
    """
    try:
        client = get_client()
        return client._delete(
            "orderList",
            True,
            data={"symbol": symbol, "orderListId": order_list_id},
        )
    except (BinanceAPIException, BinanceOrderException) as exc:
        logger.error("cancel_oco(%s, %s) API error: %s", symbol, order_list_id, exc)
        return None
    except Exception as exc:
        logger.error("cancel_oco(%s, %s) unexpected: %s", symbol, order_list_id, exc)
        return None


def place_market_sell(symbol: str, quantity: float) -> Optional[dict]:
    """Market SELL by base quantity. Used by time-exit / BTC-dump exit."""
    filters = get_symbol_filters(symbol)
    step = filters.get("step_size", 0.0)
    qty_str = format_qty(quantity, step)
    try:
        return get_client().create_order(
            symbol=symbol,
            side="SELL",
            type="MARKET",
            quantity=qty_str,
        )
    except (BinanceAPIException, BinanceOrderException) as exc:
        logger.error("place_market_sell(%s, %s) API error: %s", symbol, qty_str, exc)
        return None
    except Exception as exc:
        logger.error("place_market_sell(%s, %s) unexpected: %s", symbol, qty_str, exc)
        return None


def get_open_positions_from_account() -> dict[str, float]:
    """
    Discover any non-USDT balances on the account (used by startup_reconcile
    to detect crash-survived positions).
    Returns dict {asset: free_qty} for assets with non-trivial holdings.
    """
    try:
        info = get_client().get_account()
    except Exception as exc:
        logger.error("get_account() failed: %s", exc)
        return {}
    out: dict[str, float] = {}
    for bal in info.get("balances", []):
        asset = bal.get("asset")
        if not asset or asset in ("USDT", "BUSD", "BNB"):  # ignore stables + gas
            continue
        try:
            free = float(bal.get("free", 0))
            locked = float(bal.get("locked", 0))
        except (TypeError, ValueError):
            continue
        if free + locked > 0:
            out[asset] = free + locked
    return out


def get_open_oco_orders(symbol: Optional[str] = None) -> list[dict]:
    """List open OCO order lists (GET /api/v3/openOrderList)."""
    try:
        client = get_client()
        # Binance openOrderList does not accept symbol filter on all deployments.
        # Fetch all and filter client-side.
        raw = client.get_open_oco_orders()
        if isinstance(raw, list):
            lists = raw
        elif isinstance(raw, dict):
            lists = raw.get("orders", raw.get("orderLists", []))
        else:
            lists = []
    except Exception as exc:
        logger.error("get_open_oco_orders() failed: %s", exc)
        return []
    out: list[dict] = []
    for item in lists:
        olid = item.get("orderListId")
        sym = item.get("symbol")
        if olid is None or not sym:
            continue
        if symbol and sym != symbol:
            continue
        out.append({"orderListId": int(olid), "symbol": sym})
    return out
