"""Tests for trade_history persistence."""

import json

import trade_history as th


def test_record_and_summarize(tmp_path, monkeypatch):
    hist = tmp_path / "trade_history.json"
    monkeypatch.setattr(th, "HISTORY_FILE", hist)

    th.record_close(
        symbol="NEARUSDT",
        st={
            "buy_price": 5.0,
            "cost_usdt": 500.0,
            "quantity": 100.0,
            "entered_at": 1_700_000_000.0,
        },
        sell_qty=100.0,
        exit_price=5.2,
        pnl_usdt=20.0,
        reason="oco_tp",
        exit_kind="oco",
    )
    th.record_close(
        symbol="IOUSDT",
        st={"buy_price": 2.0, "cost_usdt": 300.0, "quantity": 150.0},
        sell_qty=150.0,
        exit_price=1.9,
        pnl_usdt=-15.0,
        reason="time_flat",
        exit_kind="market",
    )

    trades = th.list_trades()
    assert len(trades) == 2
    assert trades[0]["symbol"] == "IOUSDT"
    assert trades[0]["exit_label"] == "Flat timeout (no BE)"
    assert trades[1]["invested_usdt"] == 500.0
    assert trades[1]["returned_usdt"] == 520.0
    assert trades[1]["pnl_pct"] == 4.0

    summary = th.summarize_trades(trades)
    assert summary["count"] == 2
    assert summary["wins"] == 1
    assert summary["losses"] == 1
    assert summary["pnl_usdt"] == 5.0


def test_infer_oco_exit_reason():
    st = {"buy_price": 100.0}
    assert th.infer_oco_exit_reason(
        {"orders": [{"status": "FILLED", "type": "STOP_LOSS_LIMIT"}]},
        st,
        99.0,
    ) == "oco_sl"
    assert th.infer_oco_exit_reason(
        {"orders": [{"status": "FILLED", "type": "LIMIT_MAKER"}]},
        st,
        102.0,
    ) == "oco_tp"
