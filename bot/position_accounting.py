"""
Single source of truth for bot position cost basis, quantity, and dashboard metrics.

Rules:
- quantity / cost_usdt reflect only what the bot bought (from fills), never full wallet balance.
- reconcile may only REDUCE quantity after partial sells, never inflate to account dust.
- Dashboard invested / PnL / net equity all use these normalized fields.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Optional

import exchange_interface as exch
import risk
import state_manager as sm
from config import MIN_TRADE_USDT

logger = logging.getLogger(__name__)

# State buy_price outside this band vs live price is treated as corrupt.
_PRICE_SANITY_MIN_RATIO = 0.33
_PRICE_SANITY_MAX_RATIO = 3.0

# One rotation leg should not exceed this (sanity cap when backfilling without fills).
_MAX_SINGLE_LEG_USDT = 1500.0


def price_sane(state_price: float, live_price: Optional[float]) -> bool:
    if live_price is None or live_price <= 0 or state_price <= 0:
        return False
    ratio = state_price / live_price
    return _PRICE_SANITY_MIN_RATIO <= ratio <= _PRICE_SANITY_MAX_RATIO


def sanitize_entry_price(
    state_buy_price: float,
    live_price: Optional[float],
) -> tuple[float, bool]:
    if live_price is None or live_price <= 0:
        return (state_buy_price if state_buy_price > 0 else 0.0, False)
    if state_buy_price <= 0:
        return (live_price, False)
    if price_sane(state_buy_price, live_price):
        return (state_buy_price, False)
    return (live_price, True)


def fetch_buy_fill_since(symbol: str, since_ts: float) -> Optional[dict[str, float]]:
    """
    Sum BUY fills on symbol since entered_at (from Binance myTrades).
    Returns {cost_usdt, quantity, buy_price} or None.
    """
    if since_ts <= 0:
        return None
    start_ms = int((since_ts - 180) * 1000)  # 3 min buffer before entry
    try:
        trades = exch.get_client().get_my_trades(symbol=symbol, startTime=start_ms)
    except Exception as exc:
        logger.debug("fetch_buy_fill_since(%s): %s", symbol, exc)
        return None
    cost = 0.0
    qty = 0.0
    for t in trades or []:
        if not t.get("isBuyer"):
            continue
        try:
            q = float(t.get("qty", 0) or 0)
            quote = float(t.get("quoteQty", 0) or 0)
        except (TypeError, ValueError):
            continue
        if q <= 0:
            continue
        qty += q
        cost += quote if quote > 0 else q * float(t.get("price", 0) or 0)
    if qty <= 0 or cost <= 0:
        return None
    return {
        "cost_usdt": cost,
        "quantity": qty,
        "buy_price": cost / qty,
    }


def normalize_position_state(symbol: str, account_qty: float) -> dict[str, Any]:
    """
    Align state cost_usdt, quantity, buy_price with exchange fills.
    Does not increase quantity above bot fill when wallet holds extra testnet coins.
    """
    st = sm.get_state(symbol)
    if st.get("status") not in ("POSITION_OPEN", "CRITICAL_ERROR"):
        return st

    entered_at = float(st.get("entered_at") or 0)
    live = exch.fetch_last_price(symbol)
    updates: dict[str, Any] = {}

    fill = fetch_buy_fill_since(symbol, entered_at)
    if fill:
        updates["cost_usdt"] = fill["cost_usdt"]
        updates["quantity"] = fill["quantity"]
        updates["buy_price"] = fill["buy_price"]
        if live and live > 0:
            peak = float(st.get("peak_price") or 0)
            if peak <= 0 or peak < live:
                updates["peak_price"] = max(live, fill["buy_price"])
    else:
        cost = float(st.get("cost_usdt") or 0)
        qty = float(st.get("quantity") or 0)
        bp = float(st.get("buy_price") or 0)

        if cost > 0 and bp > 0:
            bot_qty = cost / bp
            if qty <= 0 or qty > bot_qty * 1.02:
                updates["quantity"] = bot_qty
                qty = bot_qty
        elif qty > 0 and bp > 0 and price_sane(bp, live):
            implied = bp * qty
            if implied > _MAX_SINGLE_LEG_USDT:
                free = exch.get_free_balance("USDT")
                slot_cost, _ = risk.per_trade_size(free + implied)
                if slot_cost >= MIN_TRADE_USDT:
                    implied = slot_cost
                else:
                    implied = min(implied, 950.0)
                bot_qty = implied / bp
                updates["cost_usdt"] = implied
                updates["quantity"] = bot_qty
            else:
                updates["cost_usdt"] = implied
        elif qty > 0 and live and live > 0 and bp > 0 and not price_sane(bp, live):
            repaired = live
            if cost > 0:
                repaired = cost / qty
            updates["buy_price"] = repaired
            updates["peak_price"] = repaired
            if cost <= 0:
                updates["cost_usdt"] = repaired * qty

    if updates:
        sm.update_fields(symbol, **updates)
        st = sm.get_state(symbol)

    bot_qty = float(st.get("quantity") or 0)
    if bot_qty > 0 and account_qty > 0 and account_qty < bot_qty * 0.999:
        sm.update_fields(symbol, quantity=account_qty)
        st = sm.get_state(symbol)
        bot_qty = account_qty

    if bot_qty > 0 and account_qty > bot_qty * 1.05 and live and live > 0:
        dust = (account_qty - bot_qty) * live
        if dust >= 5.0:
            logger.info(
                "[%s] wallet holds %.8f but bot tracks %.8f (≈%.2f USDT testnet dust not in PnL).",
                symbol, account_qty, bot_qty, dust,
            )

    return st


def display_entry_price(st: dict, live_price: Optional[float]) -> tuple[float, bool]:
    """Entry column = fill buy_price (sanitized), never cost/qty when wallet qty differs."""
    return sanitize_entry_price(float(st.get("buy_price") or 0), live_price)


def position_metrics(st: dict, live_price: Optional[float]) -> dict[str, Any]:
    """Dashboard row numbers from bot-tracked fields only."""
    qty = float(st.get("quantity") or 0)
    cost = float(st.get("cost_usdt") or 0)
    entry, entry_repaired = display_entry_price(st, live_price)

    if cost <= 0 and entry > 0 and qty > 0:
        cost = entry * qty

    if live_price is None or live_price <= 0 or qty <= 0:
        return {
            "qty": qty,
            "entry": entry,
            "price": live_price or 0.0,
            "invested": cost,
            "amount": 0.0,
            "peak": float(st.get("peak_price") or entry),
            "peak_val": 0.0,
            "pnl_pct": 0.0,
            "entry_repaired": entry_repaired,
        }

    invested = cost if cost > 0 else entry * qty
    current_val = live_price * qty
    peak_price = float(st.get("peak_price") or live_price)
    if (
        not entry_repaired
        and live_price > peak_price
        and price_sane(peak_price, live_price)
    ):
        peak_price = live_price

    peak_val = peak_price * qty
    pnl_pct = ((current_val - invested) / invested * 100.0) if invested > 0 else 0.0

    return {
        "qty": qty,
        "entry": entry,
        "price": live_price,
        "invested": invested,
        "amount": current_val,
        "peak": peak_price,
        "peak_val": peak_val,
        "pnl_pct": pnl_pct,
        "entry_repaired": entry_repaired,
    }


def compute_tracked_equity_usdt(
    open_states: list[dict],
    prices_by_symbol: dict[str, float],
) -> float:
    """USDT cash (free+locked) + sum(bot_qty * live_price) for open positions."""
    usdt = exch.get_asset_balance("USDT")
    total = usdt["total"]
    for st in open_states:
        sym = st.get("symbol")
        if not sym:
            continue
        qty = float(st.get("quantity") or 0)
        if qty <= 0:
            continue
        px = prices_by_symbol.get(sym)
        if px is None or px <= 0:
            px = exch.fetch_last_price(sym)
        if px is None or px <= 0:
            continue
        total += qty * px
    return total


def bot_sell_quantity(st: dict, account_qty: float) -> float:
    """
    Quantity to sell for bot actions: min(bot fill qty, wallet balance).
    Never sells unrelated testnet wallet dust.
    """
    bot_qty = float(st.get("quantity") or 0)
    if bot_qty <= 0:
        return 0.0
    if account_qty <= 0:
        return 0.0
    return min(bot_qty, account_qty)


def estimate_realized_pnl(st: dict, sell_qty: float, exit_price: float) -> float:
    """Realized PnL for sell_qty using cost_usdt when available."""
    if sell_qty <= 0 or exit_price <= 0:
        return 0.0
    cost = float(st.get("cost_usdt") or 0)
    bot_qty = float(st.get("quantity") or 0)
    if cost > 0 and bot_qty > 0:
        cost_slice = cost * (sell_qty / bot_qty)
        return sell_qty * exit_price - cost_slice
    buy_price = float(st.get("buy_price") or 0)
    if buy_price > 0:
        return (exit_price - buy_price) * sell_qty
    return 0.0


def normalize_all_open_positions() -> None:
    """Run on startup and each cycle before dashboard build."""
    try:
        balances = exch.get_open_positions_from_account()
    except Exception:
        return
    for st in sm.open_positions():
        sym = st.get("symbol")
        if not sym:
            continue
        asset = sym[:-4] if sym.endswith("USDT") else sym
        account_qty = float(balances.get(asset, 0.0) or 0.0)
        normalize_position_state(sym, account_qty)
