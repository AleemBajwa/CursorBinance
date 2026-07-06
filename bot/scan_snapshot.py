"""
Build rich dashboard payload (portfolio table, candidate radar, regime).
Called once per bot scan cycle.
"""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any, Optional

import pandas as pd

import indicators
import position_accounting as pa
import risk
import state_manager as sm
import exchange_interface as exch
import trade_history as th
from config import (
    BASE_DIR,
    BTC_SYMBOL,
    USE_TESTNET,
)


def _base_asset(symbol: str) -> str:
    return symbol[:-4] if symbol.endswith("USDT") else symbol


logger = logging.getLogger(__name__)

LIFETIME_FILE = BASE_DIR / "state" / "_lifetime.json"


def _load_lifetime() -> dict[str, Any]:
    if not LIFETIME_FILE.exists():
        return {"returned_usdt": 0.0, "returned_pct": 0.0, "starting_equity": None}
    try:
        with LIFETIME_FILE.open("r", encoding="utf-8") as f:
            return json.load(f) or {}
    except (json.JSONDecodeError, OSError):
        return {"returned_usdt": 0.0, "returned_pct": 0.0, "starting_equity": None}


def record_lifetime_return(delta_usdt: float, current_equity: float) -> None:
    data = _load_lifetime()
    data["returned_usdt"] = float(data.get("returned_usdt", 0.0)) + float(delta_usdt)
    if data.get("starting_equity") is None and current_equity > 0:
        data["starting_equity"] = current_equity
    start = float(data.get("starting_equity") or current_equity or 1.0)
    if start > 0:
        data["returned_pct"] = (float(data["returned_usdt"]) / start) * 100.0
    LIFETIME_FILE.parent.mkdir(exist_ok=True)
    with LIFETIME_FILE.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def reason_to_label(reason: str) -> str:
    if not reason:
        return "READY"
    mapping = {
        "velocity_low": "LOW_VELOCITY",
        "rsi_low": "LOW_RSI",
        "rsi_not_rising": "RSI_FLAT",
        "below_daily_50ema": "BELOW_EMA",
        "below_1h_20ema": "BELOW_TREND",
        "rs_low": "LOW_RS",
        "24h_drop": "DUMP_24H",
        "spread_wide": "LOW_LIQUIDITY",
        "obs_depth_low": "LOW_DEPTH",
        "last_bar_red": "BEARISH",
        "insufficient": "NO_DATA",
    }
    for key, label in mapping.items():
        if key in reason:
            return label
    if "rsi" in reason.lower() and ">" in reason or "over" in reason.lower():
        return "RSI_OVERBOUGHT"
    return reason.split("(")[0].upper().replace(" ", "_")[:20]


def sparkline_15m(symbol: str) -> list[float]:
    df = exch.fetch_candles(symbol, interval="15m", limit=16)
    if df.empty or len(df) < 2:
        return []
    return [float(x) for x in df["close"].tail(15).tolist()]


def pump_4h_pct(df_1h: pd.DataFrame) -> Optional[float]:
    if len(df_1h) < 5:
        return None
    start = float(df_1h["close"].iloc[-5])
    end = float(df_1h["close"].iloc[-1])
    if start <= 0:
        return None
    return (end - start) / start * 100.0


def symbol_metrics(
    symbol: str,
    df_btc_1h: pd.DataFrame,
    df_btc_daily: pd.DataFrame,
) -> dict[str, Any]:
    df_1h = exch.fetch_signal_candles(symbol)
    df_daily = exch.fetch_macro_candles(symbol)
    last_price = exch.fetch_last_price(symbol)
    change_24h = exch.fetch_24h_change_pct(symbol)
    order_book = exch.fetch_order_book(symbol, limit=10)

    rsi_val = indicators.calc_rsi(df_1h) if not df_1h.empty else None
    velocity = indicators.calc_velocity(df_1h) if not df_1h.empty else None
    rs_val = (
        indicators.calc_rs_vs_btc(df_1h, df_btc_1h)
        if not df_1h.empty and not df_btc_1h.empty
        else None
    )
    pump4h = pump_4h_pct(df_1h) if not df_1h.empty else None
    trend = sparkline_15m(symbol)

    from bot import evaluate_buy

    ok, reason = evaluate_buy(
        symbol=symbol,
        df_1h=df_1h,
        df_daily=df_daily,
        df_btc_1h=df_btc_1h,
        change_24h=change_24h,
        order_book=order_book,
        last_price=last_price,
    )

    return {
        "symbol": symbol,
        "token": _base_asset(symbol),
        "price": last_price,
        "rsi": rsi_val,
        "velocity": velocity,
        "rs": rs_val,
        "pump_4h_pct": pump4h,
        "change_24h_pct": change_24h,
        "trend_15m": trend,
        "buy_ok": ok,
        "reject_reason": reason,
        "status_label": "READY" if ok else reason_to_label(reason),
    }


def build_portfolio_rows(
    *,
    free_usdt: float,
    locked_usdt: float,
    open_states: list[dict],
    metrics_by_symbol: dict[str, dict],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []

    cash_total = free_usdt + locked_usdt
    rows.append({
        "index": 0,
        "token": "USDT",
        "label": "LIQUID CASH" if locked_usdt <= 0 else "USDT (FREE + LOCKED IN ORDERS)",
        "trend_15m": [],
        "entry": 1.0,
        "price": 1.0,
        "peak": 1.0,
        "invested": cash_total,
        "amount": cash_total,
        "peak_val": cash_total,
        "pnl_pct": 0.0,
        "velocity": None,
        "rsi": None,
        "rs": None,
        "sentiment": "CASH",
        "is_cash": True,
        "free_usdt": free_usdt,
        "locked_usdt": locked_usdt,
    })

    idx = 1
    for st in open_states:
        sym = st.get("symbol", "")
        if not sym:
            continue
        m = metrics_by_symbol.get(sym, {})
        live_price = m.get("price")
        if live_price is not None:
            live_price = float(live_price)
        else:
            live_price = exch.fetch_last_price(sym)

        pm = pa.position_metrics(st, live_price)
        if pm["qty"] <= 0:
            continue

        pnl_pct = pm["pnl_pct"]
        sentiment = "BULLISH" if pnl_pct >= 0 and m.get("buy_ok") else "BEARISH"

        if (
            live_price
            and live_price > 0
            and pm["peak"] < live_price
            and pa.price_sane(pm["peak"], live_price)
        ):
            sm.update_fields(sym, peak_price=live_price)
            pm["peak"] = live_price
            pm["peak_val"] = live_price * pm["qty"]

        rows.append({
            "index": idx,
            "token": m.get("token") or _base_asset(sym),
            "symbol": sym,
            "label": None,
            "trend_15m": m.get("trend_15m") or [],
            "entry": pm["entry"],
            "price": pm["price"],
            "peak": pm["peak"],
            "invested": pm["invested"],
            "amount": pm["amount"],
            "qty": pm["qty"],
            "peak_val": pm["peak_val"],
            "pnl_pct": pnl_pct,
            "velocity": m.get("velocity"),
            "rsi": m.get("rsi"),
            "rs": m.get("rs"),
            "sentiment": sentiment,
            "is_cash": False,
            "entry_repaired": pm["entry_repaired"],
            "cost_usdt": float(st.get("cost_usdt") or pm["invested"]),
        })
        idx += 1

    return rows


def collect_dashboard_data(
    *,
    universe: list[str],
    free_usdt: float,
    safe_usdt: float,
    max_slots: int,
    trade_amount: float,
    btc_ok: bool,
    halted: bool,
    link_active: bool = True,
    journal: Optional[Any] = None,
) -> dict[str, Any]:
    pa.normalize_all_open_positions()
    open_states = sm.open_positions()

    usdt = exch.get_asset_balance("USDT")
    free_usdt = float(usdt["free"])
    locked_usdt = float(usdt["locked"])

    df_btc_daily = exch.fetch_macro_candles(BTC_SYMBOL)
    df_btc_1h = exch.fetch_signal_candles(BTC_SYMBOL)

    metrics_by_symbol: dict[str, dict] = {}
    prices_by_symbol: dict[str, float] = {}
    scan_symbols = list(dict.fromkeys(universe + [s.get("symbol") for s in open_states]))
    for sym in scan_symbols:
        if not sym:
            continue
        try:
            m = symbol_metrics(sym, df_btc_1h, df_btc_daily)
            metrics_by_symbol[sym] = m
            px = m.get("price")
            if px is not None:
                prices_by_symbol[sym] = float(px)
            if journal is not None:
                try:
                    journal.record_eval(sym, bool(m.get("buy_ok")), m.get("reject_reason") or "")
                except Exception:
                    pass
        except Exception as exc:
            logger.debug("metrics %s: %s", sym, exc)

    net_equity = pa.compute_tracked_equity_usdt(open_states, prices_by_symbol)

    portfolio_rows = build_portfolio_rows(
        free_usdt=free_usdt,
        locked_usdt=locked_usdt,
        open_states=open_states,
        metrics_by_symbol=metrics_by_symbol,
    )

    positions_value = sum(
        float(r.get("amount", 0))
        for r in portfolio_rows
        if not r.get("is_cash")
    )
    positions_invested = sum(
        float(r.get("invested", 0)) for r in portfolio_rows if not r.get("is_cash")
    )
    positions_peak = sum(
        float(r.get("peak_val", 0)) for r in portfolio_rows if not r.get("is_cash")
    )
    liquid_cash = free_usdt

    # Footer totals must match summing the table columns (cash + positions).
    footer_invested = sum(float(r.get("invested", 0)) for r in portfolio_rows)
    footer_current = sum(float(r.get("amount", 0)) for r in portfolio_rows)
    footer_peak = sum(float(r.get("peak_val", 0)) for r in portfolio_rows)

    positions_pnl_pct = 0.0
    if positions_invested > 0:
        positions_pnl_pct = (
            (positions_value - positions_invested) / positions_invested
        ) * 100.0

    footer_pnl_pct = 0.0
    if footer_invested > 0:
        footer_pnl_pct = ((footer_current - footer_invested) / footer_invested) * 100.0

    lifetime = _load_lifetime()

    candidates = []
    open_syms = {s.get("symbol") for s in open_states}
    for sym, m in metrics_by_symbol.items():
        if sym in open_syms or sym == BTC_SYMBOL:
            continue
        if m.get("velocity") is None:
            continue
        candidates.append(m)
    candidates.sort(key=lambda x: float(x.get("velocity") or 0), reverse=True)
    radar = candidates[:5]

    open_count = len(open_states)
    closed_trades = th.list_trades()
    closed_summary = th.summarize_trades(closed_trades)

    return {
        "version": 2,
        "generated_at": time.time(),
        "use_testnet": USE_TESTNET,
        "halted": halted,
        "link_active": link_active,
        "header": {
            "active_portfolio_count": open_count,
            "net_equity_usdt": net_equity,
            "returned_history_usdt": float(lifetime.get("returned_usdt", 0.0)),
            "returned_history_pct": float(lifetime.get("returned_pct", 0.0)),
        },
        "portfolio_rows": portfolio_rows,
        "closed_trades": closed_trades,
        "closed_trades_summary": closed_summary,
        "net_portfolio": {
            "invested_usdt": footer_invested,
            "current_usdt": footer_current,
            "peak_val_usdt": footer_peak,
            "pnl_pct": footer_pnl_pct,
            "net_equity": net_equity,
            "positions_invested_usdt": positions_invested,
            "positions_current_usdt": positions_value,
            "positions_pnl_pct": positions_pnl_pct,
            "pnl_usdt": footer_current - footer_invested,
        },
        "strategy_bar": {
            "market_regime": "BULL" if btc_ok else "BEAR",
            "btc_ok": btc_ok,
            "liquidity_usdt": liquid_cash,
            "open_slots": open_count,
            "max_slots": max_slots,
            "per_trade_usdt": trade_amount,
            "heartbeat_time": time.time(),
            "scanning_assets": len(universe),
        },
        "candidate_radar": radar,
        "universe": universe,
        "daily": {
            "pnl_usdt": risk.today_pnl(),
            "loss_cap_hit": risk.daily_loss_hit(),
        },
        "account": {
            "free_usdt": free_usdt,
            "locked_usdt": locked_usdt,
            "total_equity_usdt": net_equity,
        },
    }
