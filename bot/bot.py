"""
CursorBinance rotation bot — main loop.

Spec source of truth: PROJECT_SPEC.md
"""
from __future__ import annotations

import argparse
import logging
import sys
import time
from logging.handlers import RotatingFileHandler
from typing import Optional

import pandas as pd

import indicators
import notifications
import risk
import state_manager
import status_export
from config import (
    BE_STOP_PCT,
    BE_TRIGGER_PCT,
    BTC_DUMP_EXIT_PCT,
    BTC_REGIME_STABLE_CYCLES,
    BTC_SYMBOL,
    COOLDOWN_MINUTES,
    REQUIRE_ALT_ABOVE_50D_EMA,
    REQUIRE_BTC_ABOVE_50D_EMA,
    REQUIRE_BTC_REGIME_STABLE,
    REQUIRE_RSI_RISING,
    EMA_1H_PERIOD,
    EMA_DAILY_PERIOD,
    LOCK_STOP_PCT,
    LOCK_TRIGGER_PCT,
    LOG_DIR,
    MAX_HOLD_FLAT_MINUTES,
    MAX_HOLD_HARD_MINUTES,
    MIN_TRADE_USDT,
    SCAN_INTERVAL_SECONDS,
    SETTINGS,
    STOP_LOSS_PCT,
    SUMMARY_INTERVAL_MINUTES,
    TAKE_PROFIT_GROSS_PCT,
    TRAIL_STOP_PCT,
    TRAIL_TRIGGER_PCT,
    USE_TESTNET,
    UNIVERSE_REFRESH_HOURS,
)
import exchange_interface as exch
from scan_journal import ScanJournal
from universe import UniverseManager


JOURNAL = ScanJournal(window_seconds=SUMMARY_INTERVAL_MINUTES * 60)


class BtcRegimeTracker:
    """
    Tracks consecutive cycles where BTC > 50d EMA.
    Used to require regime stability before opening new alt positions.
    """

    def __init__(self, required_cycles: int) -> None:
        self.required = max(1, int(required_cycles))
        self.streak = 0

    def update(self, ok: bool) -> bool:
        if ok:
            self.streak += 1
        else:
            self.streak = 0
        return self.is_stable()

    def is_stable(self) -> bool:
        return self.streak >= self.required


REGIME = BtcRegimeTracker(BTC_REGIME_STABLE_CYCLES)


# ----- Logging ------------------------------------------------------------
def configure_logging() -> None:
    fmt = "%(asctime)s %(levelname)-7s %(name)s :: %(message)s"
    formatter = logging.Formatter(fmt)
    root = logging.getLogger()
    root.setLevel(logging.INFO)

    # Avoid duplicate handlers if reloaded
    for h in list(root.handlers):
        root.removeHandler(h)

    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(formatter)
    root.addHandler(sh)

    fh = RotatingFileHandler(LOG_DIR / "bot.log", maxBytes=5_000_000, backupCount=5, encoding="utf-8")
    fh.setFormatter(formatter)
    root.addHandler(fh)


logger = logging.getLogger("bot")


# ----- Helpers ------------------------------------------------------------
def base_asset(symbol: str) -> str:
    if symbol.endswith("USDT"):
        return symbol[:-4]
    return symbol


def btc_above_macro(df_btc_daily: pd.DataFrame, current_btc_price: float) -> bool:
    ema_val = indicators.calc_ema_daily(df_btc_daily, EMA_DAILY_PERIOD)
    if ema_val is None:
        return False
    return current_btc_price > ema_val


# ----- Buy gate check ----------------------------------------------------
def evaluate_buy(
    *,
    symbol: str,
    df_1h: pd.DataFrame,
    df_daily: pd.DataFrame,
    df_btc_1h: pd.DataFrame,
    change_24h: Optional[float],
    order_book: Optional[dict],
    last_price: Optional[float],
) -> tuple[bool, str]:
    """Returns (passes, reason). reason is empty if pass, else first failing gate."""
    if last_price is None or last_price <= 0:
        return False, "no_price"
    if df_1h is None or len(df_1h) < 50:
        return False, "insufficient_1h_candles"
    if df_daily is None or len(df_daily) < EMA_DAILY_PERIOD + 1:
        return False, "insufficient_daily_candles"

    # Macro filter (price > daily 50 EMA)
    ema_daily = indicators.calc_ema_daily(df_daily, EMA_DAILY_PERIOD)
    if ema_daily is None:
        return False, "ema_daily_unavailable"
    if REQUIRE_ALT_ABOVE_50D_EMA and last_price <= ema_daily:
        return False, "below_daily_50ema"

    # RSI band: must be in [RSI_MIN, RSI_MAX] (no oversold-bouncing, no overbought)
    rsi_val = indicators.calc_rsi(df_1h)
    if rsi_val is None:
        return False, "rsi_unavailable"
    if rsi_val < indicators.RSI_MIN:
        return False, f"rsi_low({rsi_val:.1f})"
    if rsi_val > indicators.RSI_MAX:
        return False, f"rsi_high({rsi_val:.1f})"

    # RSI rising (optional on testnet)
    if REQUIRE_RSI_RISING and not indicators.rsi_rising(df_1h):
        return False, "rsi_not_rising"

    # Velocity band: > MIN but <= MAX (no parabolic blow-offs)
    velocity = indicators.calc_velocity(df_1h)
    if velocity is None:
        return False, "velocity_unavailable"
    if velocity <= indicators.VELOCITY_MIN:
        return False, f"velocity_low({velocity:.2f})"
    if velocity > indicators.VELOCITY_MAX:
        return False, f"velocity_high({velocity:.2f})"

    # Last 1h bar up
    if not indicators.last_bar_up(df_1h):
        return False, "last_bar_red"

    # Upper wick filter (rejects supply-zone hits / shooting stars)
    if not indicators.passes_upper_wick(df_1h):
        wick = indicators.upper_wick_fraction(df_1h)
        return False, f"upper_wick_big({wick:.2f})" if wick is not None else "upper_wick_big"

    # 1h trend: price > 20 EMA(1h)
    ema_1h = indicators.calc_ema_1h(df_1h, EMA_1H_PERIOD)
    if ema_1h is None or last_price <= ema_1h:
        return False, "below_1h_20ema"

    # EMA distance: don't buy if stretched too far above 1h 20 EMA
    if not indicators.passes_ema_distance(last_price, ema_1h):
        dist = indicators.pct_above_ema(last_price, ema_1h)
        return False, f"too_far_above_ema({dist:.1f}%)" if dist is not None else "too_far_above_ema"

    # 24h dump filter
    if not indicators.passes_24h_dump_filter(change_24h):
        return False, f"24h_drop({change_24h})"

    # 24h pump filter (don't chase parabolic 24h movers)
    if not indicators.passes_24h_pump_filter(change_24h):
        return False, f"24h_pump({change_24h})"

    # RS vs BTC
    rs = indicators.calc_rs_vs_btc(df_1h, df_btc_1h)
    if not indicators.passes_rs(rs):
        return False, f"rs_low({rs})"

    # OBS
    if not order_book or not order_book.get("bids") or not order_book.get("asks"):
        return False, "no_order_book"
    try:
        best_bid = float(order_book["bids"][0][0])
        best_ask = float(order_book["asks"][0][0])
    except (KeyError, IndexError, ValueError):
        return False, "bad_order_book"
    spread = indicators.obs_spread_pct(best_bid, best_ask)
    if not indicators.passes_spread(spread):
        return False, f"spread_wide({spread})"
    depth_ratio = indicators.obs_depth_ratio(order_book["bids"], order_book["asks"])
    if not indicators.passes_obs_depth(depth_ratio):
        return False, f"obs_depth_low({depth_ratio})"

    return True, ""


# ----- Execution ----------------------------------------------------------
def execute_buy_and_oco(symbol: str, trade_usdt: float) -> bool:
    """
    Market buy + immediate OCO. Returns True on success.
    On any failure after the buy succeeds, symbol goes to CRITICAL_ERROR.
    """
    base = base_asset(symbol)
    buy_order = exch.place_market_buy(symbol, trade_usdt)
    if not buy_order:
        logger.error("[%s] Market buy failed; leaving in SCANNING.", symbol)
        return False

    try:
        fill_price = exch.average_fill_price(buy_order)
        qty = exch.net_filled_quantity(buy_order, base)
        if fill_price is None or qty <= 0:
            raise RuntimeError(f"Bad fill data: price={fill_price}, qty={qty}")
        try:
            cost_usdt = float(buy_order.get("cummulativeQuoteQty", 0) or 0)
        except (TypeError, ValueError):
            cost_usdt = 0.0
        if cost_usdt <= 0:
            cost_usdt = fill_price * qty

        tp_price = fill_price * (1.0 + TAKE_PROFIT_GROSS_PCT)
        sl_price = fill_price * (1.0 - STOP_LOSS_PCT)
        sl_limit_price = sl_price * 0.999

        oco = exch.place_oco_sell(
            symbol=symbol,
            quantity=qty,
            take_profit_price=tp_price,
            stop_price=sl_price,
            stop_limit_price=sl_limit_price,
        )
        if not oco:
            raise RuntimeError("OCO placement returned None")

        state_manager.set_state(
            symbol,
            "POSITION_OPEN",
            buy_price=fill_price,
            cost_usdt=cost_usdt,
            quantity=qty,
            order_list_id=oco.get("orderListId"),
            entered_at=time.time(),
            peak_price=fill_price,
            be_moved=False,
            lock_moved=False,
            trail_moved=False,
            last_error=None,
        )
        notifications.notify_trade("BUY+OCO", symbol, fill_price, qty,
                                   f"TP={tp_price:.6f} SL={sl_price:.6f}")
        logger.info("[%s] Filled %.8f @ %.6f, OCO %s placed.",
                    symbol, qty, fill_price, oco.get("orderListId"))
        JOURNAL.record_buy()
        return True

    except Exception as exc:
        # Double-buy trap: BUY succeeded but bracket failed.
        state_manager.set_state(symbol, "CRITICAL_ERROR", last_error=str(exc))
        notifications.notify_error(
            f"CRITICAL [{symbol}]: BUY filled but OCO/setup failed: {exc}. Manual exit required."
        )
        logger.critical("[%s] Post-buy failure: %s", symbol, exc)
        JOURNAL.record_error()
        return False


def _bot_sell_qty(st: dict, account_qty: float | None = None) -> float:
    from position_accounting import bot_sell_quantity

    acct = account_qty if account_qty is not None else _account_base_qty(st.get("symbol", ""))
    return bot_sell_quantity(st, acct)


def _close_bot_position(
    symbol: str,
    st: dict,
    *,
    reason: str,
    notify_kind: str = "EXIT-MKT",
) -> bool:
    """Market-sell only the bot-tracked quantity and clear state."""
    sell_qty = _bot_sell_qty(st)
    if sell_qty <= 0:
        return False
    oco_id = st.get("order_list_id")
    if oco_id is not None:
        exch.cancel_oco(symbol, int(oco_id))
    sell = exch.place_market_sell(symbol, sell_qty)
    if not sell:
        state_manager.set_state(
            symbol, "CRITICAL_ERROR",
            last_error=f"close_failed:{reason}",
        )
        notifications.notify_error(
            f"CRITICAL [{symbol}]: {reason} exit failed for bot qty {sell_qty}."
        )
        return False
    from position_accounting import estimate_realized_pnl

    last = exch.fetch_last_price(symbol) or float(st.get("buy_price") or 0)
    realized = estimate_realized_pnl(st, sell_qty, last)
    kind = "recover" if "orphan" in reason or "rebracket" in reason else "market"
    _record_closed_trade(
        symbol, st,
        sell_qty=sell_qty, exit_price=last, pnl_usdt=realized,
        reason=reason, exit_kind=kind,
    )
    notifications.notify_trade(
        notify_kind, symbol, last, sell_qty, f"reason={reason} PnL≈{realized:+.4f} USDT",
    )
    JOURNAL.record_exit()
    if realized != 0.0:
        risk.record_realized_pnl(realized)
        try:
            from scan_snapshot import record_lifetime_return

            record_lifetime_return(realized, exch.get_free_balance("USDT"))
        except Exception:
            pass
    _clear_position_after_exit(symbol, reason=reason)
    return True


def _rebracket_with_new_stop(symbol: str, st: dict, new_sl_price: float) -> bool:
    """
    Cancel existing OCO and place a new OCO with the same TP but a tighter SL.
    Validates prices against the market BEFORE cancel (avoids -2010 orphan state).
    """
    oco_id = st.get("order_list_id")
    qty = float(st.get("quantity") or 0)
    buy_price = float(st.get("buy_price") or 0)
    if oco_id is None or qty <= 0 or buy_price <= 0:
        return False

    last = exch.fetch_last_price(symbol)
    if last is None or last <= 0:
        logger.warning("[%s] skip re-bracket: no last price.", symbol)
        return False

    tp_price = buy_price * (1.0 + TAKE_PROFIT_GROSS_PCT)
    adjusted = exch.adjust_oco_sell_prices(symbol, last, tp_price, new_sl_price)
    if adjusted is None:
        logger.warning(
            "[%s] skip re-bracket: OCO prices invalid vs last=%.6f (wanted SL=%.6f).",
            symbol, last, new_sl_price,
        )
        return False

    tp_price, stop_price = adjusted
    sl_limit_price = stop_price * 0.999

    if exch.cancel_oco(symbol, int(oco_id)) is None:
        logger.warning("[%s] cancel_oco failed; cannot tighten stop.", symbol)
        return False

    new_oco = exch.place_oco_sell(
        symbol=symbol,
        quantity=qty,
        take_profit_price=tp_price,
        stop_price=stop_price,
        stop_limit_price=sl_limit_price,
    )
    if not new_oco:
        logger.error("[%s] re-bracket failed after cancel; closing bot qty only.", symbol)
        _close_bot_position(
            symbol, st, reason="rebracket_failed_after_cancel", notify_kind="EXIT-RECOVER",
        )
        return False

    state_manager.update_fields(
        symbol,
        order_list_id=new_oco.get("orderListId"),
        last_error=None,
    )
    return True


def _account_base_qty(symbol: str) -> float:
    """Live base-asset balance on the account (free + locked)."""
    asset = base_asset(symbol)
    balances = exch.get_open_positions_from_account()
    return float(balances.get(asset, 0.0) or 0.0)


def _record_closed_trade(
    symbol: str,
    st: dict,
    *,
    sell_qty: float,
    exit_price: float,
    pnl_usdt: float,
    reason: str,
    exit_kind: str = "market",
) -> None:
    try:
        import trade_history as th

        th.record_close(
            symbol=symbol,
            st=st,
            sell_qty=sell_qty,
            exit_price=exit_price,
            pnl_usdt=pnl_usdt,
            reason=reason,
            exit_kind=exit_kind,
        )
    except Exception as exc:
        logger.warning("[%s] trade_history record failed: %s", symbol, exc)


def _clear_position_after_exit(symbol: str, *, reason: str = "") -> None:
    state_manager.set_state(
        symbol,
        "SCANNING",
        last_exit_time=time.time(),
        buy_price=None,
        cost_usdt=None,
        quantity=None,
        order_list_id=None,
        entered_at=None,
        be_moved=False,
        lock_moved=False,
        trail_moved=False,
        last_error=reason or None,
    )


def _recover_orphan_position(symbol: str, st: dict, account_qty: float) -> None:
    """
    Market-sell bot-tracked qty only (not full testnet wallet) when OCO is missing.
    """
    sell_qty = _bot_sell_qty(st, account_qty)
    if sell_qty <= 0:
        _clear_position_after_exit(symbol, reason="orphan_no_bot_qty")
        logger.info("[%s] orphan skip: no bot-tracked qty (wallet %.8f).", symbol, account_qty)
        return

    if account_qty > sell_qty * 1.01:
        logger.warning(
            "[%s] orphan recovery sells bot qty %.8f only (wallet has %.8f).",
            symbol, sell_qty, account_qty,
        )

    oco_id = st.get("order_list_id")
    if oco_id is not None:
        exch.cancel_oco(symbol, int(oco_id))

    if not _close_bot_position(symbol, st, reason="orphan_auto", notify_kind="EXIT-RECOVER"):
        JOURNAL.record_error()
        return
    logger.info("[%s] Orphan recovered: sold bot qty %.8f.", symbol, sell_qty)


def reconcile_account_positions() -> None:
    """
    Sync tracked positions with the exchange account.

    For POSITION_OPEN / CRITICAL_ERROR:
      - no balance           -> clear to SCANNING
      - balance + OCO        -> sync qty / order_list_id (restore OPEN if needed)
      - balance + no OCO     -> auto market-sell remainder (orphan recovery)
    """
    try:
        balances = exch.get_open_positions_from_account()
        open_brackets = {o["symbol"]: o for o in exch.get_open_oco_orders()}
    except Exception as exc:
        logger.error("reconcile_account_positions: cannot query account: %s", exc)
        return

    tracked = [
        s for s in state_manager.all_states()
        if s.get("status") in ("POSITION_OPEN", "CRITICAL_ERROR")
    ]
    if not tracked:
        return

    for st in tracked:
        sym = st.get("symbol")
        if not sym:
            continue
        asset = base_asset(sym)
        qty = float(balances.get(asset, 0.0) or 0.0)
        bracket = open_brackets.get(sym)
        status = st.get("status")

        if qty <= 0:
            if status in ("POSITION_OPEN", "CRITICAL_ERROR"):
                _clear_position_after_exit(sym, reason="stale_position_cleared")
                logger.info("[%s] cleared tracked position (no balance).", sym)
            continue

        if bracket:
            from position_accounting import normalize_position_state

            cur_id = int(bracket["orderListId"])
            normalize_position_state(sym, qty)
            st = state_manager.get_state(sym)
            fields: dict = {"order_list_id": cur_id}
            if status == "CRITICAL_ERROR":
                state_manager.set_state(
                    sym,
                    "POSITION_OPEN",
                    last_error=None,
                    **fields,
                )
                logger.info("[%s] restored POSITION_OPEN from CRITICAL (OCO %s).", sym, cur_id)
            else:
                if st.get("order_list_id") != cur_id:
                    fields["last_error"] = "restored_from_bracket"
                state_manager.update_fields(sym, **fields)
            continue

        # Balance on account but no OCO bracket — auto-recover.
        logger.warning("[%s] orphan %.8f %s without OCO — auto-recovering.", sym, qty, asset)
        _recover_orphan_position(sym, st, qty)


def _market_close(symbol: str, st: dict, reason: str) -> bool:
    """Cancel OCO and market-sell bot-tracked quantity only."""
    return _close_bot_position(symbol, st, reason=reason, notify_kind="EXIT-MKT")


def manage_open_position(symbol: str, df_btc_1h, btc_dump: bool) -> None:
    """
    Per-cycle management of an open position. Implements:
      - BE move at +0.7%
      - profit lock at +1.0%
      - time-exit at MAX_HOLD_FLAT_MINUTES if no BE move yet
      - hard time-exit at MAX_HOLD_HARD_MINUTES regardless
      - BTC-dump exit when BTC drops > BTC_DUMP_EXIT_PCT in last 1h
    """
    st = state_manager.get_state(symbol)
    if st.get("status") != "POSITION_OPEN":
        return
    buy_price = float(st.get("buy_price") or 0)
    entered_at = float(st.get("entered_at") or 0)
    if buy_price <= 0 or entered_at <= 0:
        return

    last = exch.fetch_last_price(symbol)
    if last is None or last <= 0:
        return

    gross_pct = (last - buy_price) / buy_price
    held_min = (time.time() - entered_at) / 60.0
    be_moved = bool(st.get("be_moved"))
    lock_moved = bool(st.get("lock_moved"))
    trail_moved = bool(st.get("trail_moved"))

    # 1) BTC macro safety: dump-and-run (always wins over any other action)
    if btc_dump:
        _market_close(symbol, st, "btc_dump")
        return

    # 2) Trail step at +TRAIL_TRIGGER_PCT (most protective — try this first)
    if not trail_moved and gross_pct >= TRAIL_TRIGGER_PCT:
        new_sl = buy_price * (1.0 + TRAIL_STOP_PCT)
        if _rebracket_with_new_stop(symbol, st, new_sl):
            state_manager.update_fields(symbol, be_moved=True, lock_moved=True, trail_moved=True)
            notifications.notify_info(f"[{symbol}] trail: SL→{new_sl:.6f} (+{TRAIL_STOP_PCT*100:.2f}%)")
            return

    # 3) Profit lock at +LOCK_TRIGGER_PCT
    if not lock_moved and gross_pct >= LOCK_TRIGGER_PCT:
        new_sl = buy_price * (1.0 + LOCK_STOP_PCT)
        if _rebracket_with_new_stop(symbol, st, new_sl):
            state_manager.update_fields(symbol, be_moved=True, lock_moved=True)
            notifications.notify_info(f"[{symbol}] profit-lock: SL→{new_sl:.6f} (+{LOCK_STOP_PCT*100:.2f}%)")
            return

    # 4) BE move at +BE_TRIGGER_PCT
    if not be_moved and gross_pct >= BE_TRIGGER_PCT:
        new_sl = buy_price * (1.0 + BE_STOP_PCT)
        if _rebracket_with_new_stop(symbol, st, new_sl):
            state_manager.update_fields(symbol, be_moved=True)
            notifications.notify_info(f"[{symbol}] BE move: SL→{new_sl:.6f} (+{BE_STOP_PCT*100:.2f}%)")
            return

    # 5) Time exits
    if held_min >= MAX_HOLD_HARD_MINUTES:
        _market_close(symbol, st, "time_hard")
        return

    if not be_moved and held_min >= MAX_HOLD_FLAT_MINUTES:
        _market_close(symbol, st, "time_flat")
        return


def reconcile_open_position(symbol: str) -> None:
    """Check OCO status; if filled, mark exit and record PnL."""
    st = state_manager.get_state(symbol)
    if st.get("status") != "POSITION_OPEN":
        return
    oco_id = st.get("order_list_id")
    if not oco_id:
        state_manager.set_state(symbol, "SCANNING", last_error="missing_oco_id")
        return
    status = exch.get_oco_status(symbol, int(oco_id))
    if not status:
        return
    list_status = status.get("listStatusType")
    order_status = status.get("listOrderStatus")
    if list_status == "ALL_DONE" or order_status in ("ALL_DONE", "FILLED"):
        from position_accounting import estimate_realized_pnl
        import trade_history as th

        sell_qty = float(st.get("quantity") or 0)
        last = exch.fetch_last_price(symbol) or float(st.get("buy_price") or 0)
        realized = estimate_realized_pnl(st, sell_qty, last)
        oco_reason = th.infer_oco_exit_reason(status, st, last)
        _record_closed_trade(
            symbol, st,
            sell_qty=sell_qty, exit_price=last, pnl_usdt=realized,
            reason=oco_reason, exit_kind="oco",
        )
        notifications.notify_trade("EXIT", symbol, None, st.get("quantity"),
                                   f"PnL≈{realized:+.4f} USDT reason={oco_reason}")
        JOURNAL.record_exit()
        if realized != 0.0:
            risk.record_realized_pnl(realized)
            try:
                from scan_snapshot import record_lifetime_return
                free = exch.get_free_balance("USDT")
                record_lifetime_return(realized, free)
            except Exception:
                pass
        state_manager.set_state(
            symbol,
            "SCANNING",
            last_exit_time=time.time(),
            buy_price=None,
            quantity=None,
            order_list_id=None,
            entered_at=None,
            be_moved=False,
            lock_moved=False,
            trail_moved=False,
        )
        logger.info("[%s] OCO completed. Realized≈%.4f USDT.", symbol, realized)
    elif order_status == "CANCELED":
        # Only treat as external cancel if we didn't just re-bracket the position.
        # _rebracket_with_new_stop replaces order_list_id under POSITION_OPEN,
        # so a CANCELED list with no current bracket id is the real signal.
        cur_id = state_manager.get_state(symbol).get("order_list_id")
        if cur_id and int(cur_id) == int(oco_id):
            notifications.notify_warning(f"[{symbol}] OCO canceled externally; returning to SCANNING.")
            state_manager.set_state(
                symbol,
                "SCANNING",
                last_exit_time=time.time(),
                buy_price=None,
                quantity=None,
                order_list_id=None,
                entered_at=None,
                be_moved=False,
                lock_moved=False,
                trail_moved=False,
                last_error="oco_canceled",
            )


def _estimate_realized_pnl(symbol: str, oco_status: dict, prev_state: dict) -> float:
    """
    Rough realized PnL using last price - buy price * qty (no fees granularity here).
    For testnet we report a coarse number; live can be improved later.
    """
    try:
        buy_price = float(prev_state.get("buy_price") or 0)
        qty = float(prev_state.get("quantity") or 0)
        if buy_price <= 0 or qty <= 0:
            return 0.0
        last = exch.fetch_last_price(symbol) or buy_price
        return (last - buy_price) * qty
    except Exception:
        return 0.0


# ----- Startup reconcile -------------------------------------------------
def startup_reconcile() -> None:
    """On boot, sync tracked positions with the exchange account."""
    tracked = [
        s for s in state_manager.all_states()
        if s.get("status") in ("POSITION_OPEN", "CRITICAL_ERROR")
    ]
    if not tracked:
        logger.info("startup_reconcile: no tracked positions; skipping.")
        return
    reconcile_account_positions()
    try:
        from position_accounting import normalize_all_open_positions

        normalize_all_open_positions()
    except Exception as exc:
        logger.error("startup normalize positions failed: %s", exc)


# ----- Main loop ----------------------------------------------------------
def run_once(universe: UniverseManager) -> None:
    if risk.daily_loss_hit():
        reason = risk.halt_reason() or "halted"
        logger.warning("Halted for the day (%s).", reason)
        # Still write a snapshot so the dashboard reflects the halt
        try:
            from scan_snapshot import collect_dashboard_data
            free = exch.get_free_balance("USDT")
            sb = risk.safe_balance(free)
            ta, ms = risk.per_trade_size(free)
            snap = collect_dashboard_data(
                universe=universe.symbols, free_usdt=free, safe_usdt=sb,
                max_slots=ms, trade_amount=ta, btc_ok=False,
                halted=True, link_active=True, journal=JOURNAL,
            )
            snap["halt_reason"] = reason
            status_export.write_status(snap)
        except Exception:
            pass
        return

    universe.refresh()
    symbols = universe.symbols
    if not symbols:
        logger.warning("Empty universe; skipping cycle.")
        return

    # Account / sizing
    free_usdt = exch.get_free_balance("USDT")
    trade_amount, max_slots = risk.per_trade_size(free_usdt)
    safe_usdt = risk.safe_balance(free_usdt)

    # BTC macro filter + 1h dump detection + regime stability streak
    df_btc_daily = exch.fetch_macro_candles(BTC_SYMBOL)
    df_btc_1h = exch.fetch_signal_candles(BTC_SYMBOL)
    btc_last = exch.fetch_last_price(BTC_SYMBOL)
    btc_macro_ok = (
        btc_last is not None
        and len(df_btc_daily) >= EMA_DAILY_PERIOD + 1
        and btc_above_macro(df_btc_daily, btc_last)
    )
    regime_stable = REGIME.update(btc_macro_ok)
    btc_dump = indicators.btc_dropped_recently(df_btc_1h, BTC_DUMP_EXIT_PCT)
    post_loss = risk.in_post_loss_cooldown()

    open_count = len(state_manager.open_positions())
    JOURNAL.start_cycle(btc_macro_ok)
    logger.info(
        "Scan start: free=%.2f safe=%.2f slots=%d open=%d btc_macro=%s regime_stable=%s(streak=%d) btc_dump_1h=%s post_loss_cd=%s",
        free_usdt, safe_usdt, max_slots, open_count,
        btc_macro_ok, regime_stable, REGIME.streak, btc_dump, post_loss,
    )

    # 1a) Manage open positions (BE move / profit lock / time exit / BTC-dump exit)
    for sym in symbols:
        try:
            manage_open_position(sym, df_btc_1h, btc_dump)
        except Exception as exc:
            logger.error("manage_open_position error %s: %s", sym, exc)

    # 1b) Reconcile any open positions (catch OCO fills)
    for sym in symbols:
        try:
            reconcile_open_position(sym)
        except Exception as exc:
            logger.error("Reconcile error %s: %s", sym, exc)

    # 1c) Sync account vs state; auto-recover orphans (CRITICAL or missing OCO)
    try:
        reconcile_account_positions()
    except Exception as exc:
        logger.error("reconcile_account_positions error: %s", exc)

    # Recompute after possible exits
    open_count = len(state_manager.open_positions())

    # 2) Look for new buys (BTC macro gates optional on testnet)
    if REQUIRE_BTC_ABOVE_50D_EMA and not btc_macro_ok:
        logger.info("BTC below 50d EMA or no data — no new alt buys this cycle.")
    elif REQUIRE_BTC_REGIME_STABLE and not regime_stable:
        logger.info("BTC regime not yet stable (%d/%d) — no new alt buys this cycle.",
                    REGIME.streak, REGIME.required)
    elif btc_dump:
        logger.info("BTC dumped >%.1f%% in last 1h — no new alt buys this cycle.", BTC_DUMP_EXIT_PCT)
    elif post_loss:
        logger.info("Post-loss cooldown active — no new alt buys this cycle.")
    elif max_slots <= 0 or trade_amount < MIN_TRADE_USDT:
        logger.info("Balance too low for any trade slot.")
    else:
        for sym in symbols:
            if open_count >= max_slots:
                break
            # BTC vs itself has RS = 1.0, which naturally fails RS >= 1.1.
            # No explicit BTC skip needed; the RS gate handles it.
            try:
                st = state_manager.get_state(sym)
                if st.get("status") == "POSITION_OPEN":
                    continue
                if st.get("status") == "CRITICAL_ERROR":
                    continue
                if state_manager.in_cooldown(sym, COOLDOWN_MINUTES * 60):
                    continue

                df_1h = exch.fetch_signal_candles(sym)
                if df_1h.empty:
                    continue
                df_daily = exch.fetch_macro_candles(sym)
                if df_daily.empty:
                    continue
                change_24h = exch.fetch_24h_change_pct(sym)
                last_price = exch.fetch_last_price(sym)
                order_book = exch.fetch_order_book(sym, limit=10)

                ok, reason = evaluate_buy(
                    symbol=sym,
                    df_1h=df_1h,
                    df_daily=df_daily,
                    df_btc_1h=df_btc_1h,
                    change_24h=change_24h,
                    order_book=order_book,
                    last_price=last_price,
                )
                if not ok:
                    logger.debug("[%s] skip: %s", sym, reason)
                    continue

                if execute_buy_and_oco(sym, trade_amount):
                    open_count += 1
            except Exception as exc:
                logger.error("[%s] scan error: %s", sym, exc)

    # 3) Write rich dashboard snapshot
    try:
        from scan_snapshot import collect_dashboard_data

        snapshot = collect_dashboard_data(
            universe=symbols,
            free_usdt=free_usdt,
            safe_usdt=safe_usdt,
            max_slots=max_slots,
            trade_amount=trade_amount,
            btc_ok=(
                (not REQUIRE_BTC_ABOVE_50D_EMA or btc_macro_ok)
                and (not REQUIRE_BTC_REGIME_STABLE or regime_stable)
                and not btc_dump
            ),
            halted=risk.daily_loss_hit(),
            link_active=True,
            journal=JOURNAL,
        )
        snapshot["btc_macro_ok"] = btc_macro_ok
        snapshot["btc_regime_stable"] = regime_stable
        snapshot["btc_regime_streak"] = REGIME.streak
        snapshot["btc_regime_required"] = REGIME.required
        snapshot["btc_dump_1h"] = btc_dump
        snapshot["post_loss_cooldown"] = post_loss
        snapshot["halt_reason"] = risk.halt_reason()
        status_export.write_status(snapshot)
    except Exception as exc:
        logger.error("status dashboard snapshot failed: %s", exc)

    # 4) Periodic Discord summary (default: every 45 min)
    try:
        JOURNAL.maybe_emit(
            notifications.notify_info,
            free_usdt=free_usdt,
            open_count=open_count,
            max_slots=max_slots,
            use_testnet=USE_TESTNET,
        )
    except Exception as exc:
        logger.error("scan journal emit failed: %s", exc)


def main_loop() -> None:
    configure_logging()
    logger.info("CursorBinance rotation bot starting. testnet=%s", USE_TESTNET)
    mode = "mainnet gates" if not USE_TESTNET else (
        f"testnet drive mode: btc_macro={REQUIRE_BTC_ABOVE_50D_EMA} "
        f"btc_stable={REQUIRE_BTC_REGIME_STABLE} alt_50d={REQUIRE_ALT_ABOVE_50D_EMA}"
    )
    logger.info("Entry policy: %s", mode)
    notifications.notify_info(
        f"Bot started (testnet={USE_TESTNET}). {mode}. "
        f"TP_net={SETTINGS.take_profit_net_pct*100:.2f}% "
        f"SL={SETTINGS.stop_loss_pct*100:.0f}% slots-by-tier daily_cap={SETTINGS.daily_loss_cap_usdt}"
    )
    universe = UniverseManager(
        get_tickers=exch.fetch_24h_tickers,
        refresh_seconds=UNIVERSE_REFRESH_HOURS * 3600,
    )

    if not exch.test_connection():
        logger.error("Binance connection test failed. Aborting startup.")
        notifications.notify_error("Bot startup aborted: Binance connection failed.")
        return

    try:
        startup_reconcile()
    except Exception as exc:
        logger.exception("startup_reconcile failed: %s", exc)
        notifications.notify_error(f"startup_reconcile error: {exc}")

    while True:
        loop_start = time.time()
        try:
            run_once(universe)
        except Exception as exc:
            logger.exception("Unhandled error in run_once: %s", exc)
            notifications.notify_error(f"Unhandled bot error: {exc}")
        elapsed = time.time() - loop_start
        sleep_for = max(5, SCAN_INTERVAL_SECONDS - int(elapsed))
        time.sleep(sleep_for)


def cli() -> None:
    parser = argparse.ArgumentParser(description="CursorBinance rotation bot")
    parser.add_argument("--once", action="store_true", help="Run a single scan and exit (for tests).")
    parser.add_argument("--ping", action="store_true", help="Test Binance connection and exit.")
    args = parser.parse_args()

    configure_logging()

    if args.ping:
        ok = exch.test_connection()
        print("PING OK" if ok else "PING FAILED")
        sys.exit(0 if ok else 1)

    if args.once:
        universe = UniverseManager(
            get_tickers=exch.fetch_24h_tickers,
            refresh_seconds=UNIVERSE_REFRESH_HOURS * 3600,
        )
        try:
            startup_reconcile()
        except Exception as exc:
            logger.exception("startup_reconcile failed: %s", exc)
        run_once(universe)
        return

    main_loop()


if __name__ == "__main__":
    cli()
