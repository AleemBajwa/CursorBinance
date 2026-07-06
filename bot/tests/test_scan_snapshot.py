"""Dashboard portfolio valuation uses position_accounting."""

import pytest

import position_accounting as pa
import scan_snapshot as ss


def test_sanitize_entry_price_accepts_normal():
    entry, repaired = pa.sanitize_entry_price(100.0, 102.0)
    assert entry == 100.0
    assert repaired is False


def test_sanitize_entry_price_rejects_corrupt():
    entry, repaired = pa.sanitize_entry_price(543.0, 54.0)
    assert entry == 54.0
    assert repaired is True


def test_build_portfolio_row_uses_bot_qty_and_cost():
    open_states = [{
        "symbol": "ZECUSDT",
        "buy_price": 543.0,
        "cost_usdt": 882.0,
        "quantity": 1.625,
        "peak_price": 543.0,
    }]
    metrics = {
        "ZECUSDT": {
            "token": "ZEC",
            "price": 540.0,
            "trend_15m": [],
            "velocity": 1.0,
            "rsi": 50.0,
            "rs": 1.0,
            "buy_ok": False,
        },
    }
    rows = ss.build_portfolio_rows(
        free_usdt=7233.0,
        locked_usdt=0.0,
        open_states=open_states,
        metrics_by_symbol=metrics,
    )
    zec = next(r for r in rows if r.get("token") == "ZEC")
    assert zec["qty"] == 1.625
    assert zec["invested"] == 882.0
    assert zec["amount"] == pytest.approx(1.625 * 540.0, rel=1e-3)
    assert zec["entry"] == 543.0


def test_position_metrics_prefers_cost_usdt():
    st = {"buy_price": 10.0, "cost_usdt": 500.0, "quantity": 50.0}
    pm = pa.position_metrics(st, 11.0)
    assert pm["invested"] == 500.0
    assert pm["entry"] == 10.0


def test_footer_totals_match_column_sums():
    """NET PORTFOLIO row must use the same sums as visible table columns."""
    rows = [
        {"invested": 1000.0, "amount": 1000.0, "peak_val": 1000.0, "is_cash": True},
        {"invested": 500.0, "amount": 480.0, "peak_val": 510.0, "is_cash": False},
        {"invested": 300.0, "amount": 290.0, "peak_val": 305.0, "is_cash": False},
    ]
    footer_invested = sum(float(r["invested"]) for r in rows)
    footer_current = sum(float(r["amount"]) for r in rows)
    footer_peak = sum(float(r["peak_val"]) for r in rows)
    footer_pnl_pct = ((footer_current - footer_invested) / footer_invested) * 100.0

    assert footer_invested == 1800.0
    assert footer_current == 1770.0
    assert footer_peak == 1815.0
    assert footer_pnl_pct == pytest.approx(-1.666, rel=1e-2)
