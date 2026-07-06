"""Unit tests for scan_journal.ScanJournal."""
from __future__ import annotations

import time

import scan_journal as sj


def test_gate_score_for_pass_and_blockers():
    assert sj.gate_score("") == sj.MAX_SCORE
    assert sj.gate_score("insufficient_daily_candles") == 1
    assert sj.gate_score("below_daily_50ema") == 2
    assert sj.gate_score("rsi_low(43.2)") == 3
    assert sj.gate_score("rsi_high(72.0)") == 3
    assert sj.gate_score("velocity_high(5.1)") == 5
    assert sj.gate_score("upper_wick_big(0.55)") == 7
    assert sj.gate_score("too_far_above_ema(6.3%)") == 9
    assert sj.gate_score("24h_pump(15.0)") == 10
    assert sj.gate_score("rs_low(0.98)") == 11
    assert sj.gate_score("spread_wide(0.0035)") == 12
    assert sj.gate_score("obs_depth_low(0.7)") == 13
    assert sj.gate_score("totally_unknown") == 0


def test_journal_records_and_emits():
    j = sj.ScanJournal(window_seconds=60)
    j.last_summary_ts = time.time() - 120   # force due

    j.start_cycle(btc_ok=True)
    j.record_eval("ETHUSDT", ok=False, reason="rs_low(0.95)")            # 11
    j.record_eval("SOLUSDT", ok=False, reason="obs_depth_low(0.6)")      # 13
    j.record_eval("BTCUSDT", ok=False, reason="below_daily_50ema")        # 2
    j.record_eval("READYUSDT", ok=True, reason="")
    j.record_buy()

    text = j.build_summary(free_usdt=100.0, open_count=1, max_slots=3, use_testnet=True)
    assert "[SUMMARY" in text
    assert "TESTNET" in text
    assert "Buys=1" in text
    assert "READYUSDT" in text
    assert "Closest to BUY" in text
    # Highest gate score first.
    sol_idx = text.find("SOLUSDT")
    eth_idx = text.find("ETHUSDT")
    btc_idx = text.find("BTCUSDT")
    assert 0 < sol_idx < eth_idx < btc_idx


def test_maybe_emit_only_after_window():
    j = sj.ScanJournal(window_seconds=300)
    sent: list[str] = []

    def fake_notify(msg: str) -> None:
        sent.append(msg)

    j.start_cycle(btc_ok=False)
    j.record_eval("XUSDT", ok=False, reason="rsi_low(40)")
    # Window not elapsed yet
    assert j.maybe_emit(fake_notify, free_usdt=10, open_count=0, max_slots=1, use_testnet=True) is False
    assert sent == []

    # Force window elapsed
    j.last_summary_ts = time.time() - 301
    assert j.maybe_emit(fake_notify, free_usdt=10, open_count=0, max_slots=1, use_testnet=True) is True
    assert len(sent) == 1
    # After emit, counters reset
    assert j.scans == 0
    assert j.cycle_results == {}


def test_record_eval_keeps_highest_score_per_symbol():
    j = sj.ScanJournal(window_seconds=60)
    j.record_eval("ABCUSDT", ok=False, reason="below_daily_50ema")  # score 2
    j.record_eval("ABCUSDT", ok=False, reason="rs_low(1.0)")        # score 11
    j.record_eval("ABCUSDT", ok=False, reason="rsi_low(30)")        # score 3
    assert j.cycle_results["ABCUSDT"]["score"] == 11
    assert j.cycle_results["ABCUSDT"]["reason"].startswith("rs_low")
