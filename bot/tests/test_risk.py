import time

import pytest

import config
import risk


def test_safe_balance_factor():
    assert risk.safe_balance(100.0) == pytest.approx(99.0)
    assert risk.safe_balance(0.0) == 0.0
    assert risk.safe_balance(-5.0) == 0.0


@pytest.mark.parametrize(
    "balance, expected",
    [
        (0, 0),
        (11.99, 0),
        (12.0, 0),       # boundary: > 12 required for 1 slot
        (12.01, 1),
        (50.0, 1),
        (50.01, 2),
        (149.0, 2),
        (150.0, 2),
        (150.01, 3),
        (178.2, 3),       # 180 USDT * 0.99
        (300.0, 3),
        (300.01, 4),
        (600.0, 4),
        (601.0, 5),
        (1500.0, 6),
        (2500.0, 7),
        (3500.0, 8),
        (5000.0, 9),
        (6000.0, 9),
        (6500.0, 10),
        (50_000.0, 10),
    ],
)
def test_max_coins_tiers(balance, expected):
    assert risk.max_coins_for(balance) == expected


def test_per_trade_size_at_180():
    amount, slots = risk.per_trade_size(180.0)
    assert slots == 3
    # safe = 178.2 → 178.2 / 3 = 59.4
    assert amount == pytest.approx(59.4, abs=0.01)


def test_per_trade_size_too_small_for_min_order():
    amount, slots = risk.per_trade_size(11.0)
    assert slots == 0
    assert amount == 0.0


def test_per_trade_when_below_min_trade_usdt():
    # 12.01 USDT free -> safe 11.89 -> slots=1 -> trade 11.89 USDT (above 10) -> OK
    a, s = risk.per_trade_size(12.5)
    assert s == 1
    assert a >= config.MIN_TRADE_USDT


def test_daily_pnl_records_and_halts(monkeypatch):
    risk.reset_today()
    assert risk.today_pnl() == 0.0
    assert not risk.daily_loss_hit()

    risk.record_realized_pnl(-3.0)
    assert risk.today_pnl() == pytest.approx(-3.0)
    assert not risk.daily_loss_hit()
    risk.reset_today()

    # Push past the cap directly
    risk.record_realized_pnl(-(config.DAILY_LOSS_CAP_USDT + 1.0))
    assert risk.daily_loss_hit()
    assert risk.halt_reason() == "daily_loss_cap"
    risk.reset_today()


def test_consecutive_losses_do_not_halt():
    """Consecutive losses are tracked but no longer halt trading for the day."""
    risk.reset_today()
    risk.record_realized_pnl(-1.0)
    assert risk.today_consec_losses() == 1
    assert not risk.daily_loss_hit()
    risk.record_realized_pnl(-1.0)
    assert risk.today_consec_losses() == 2
    assert not risk.daily_loss_hit()
    assert risk.halt_reason() is None
    risk.reset_today()


def test_consec_loss_reset_after_win():
    risk.reset_today()
    risk.record_realized_pnl(-1.0)
    assert risk.today_consec_losses() == 1
    risk.record_realized_pnl(+0.5)
    assert risk.today_consec_losses() == 0
    risk.reset_today()


def test_winning_streak_does_NOT_halt():
    """Wins should never trigger the daily cap — only losses do."""
    risk.reset_today()
    for _ in range(config.MAX_LOSSES_PER_DAY + 3):
        risk.record_realized_pnl(+0.1)
    assert not risk.daily_loss_hit()
    assert risk.halt_reason() is None
    risk.reset_today()


def test_halts_after_max_losses_per_day():
    """4 losing trades in one day (even with wins in between) -> halt."""
    risk.reset_today()
    # Interleave wins so loss count still increments but cooldown resets between losses.
    for _ in range(config.MAX_LOSSES_PER_DAY):
        risk.record_realized_pnl(-0.5)
        risk.record_realized_pnl(+0.2)  # resets consec_losses
    assert risk.today_loss_count() >= config.MAX_LOSSES_PER_DAY
    assert risk.daily_loss_hit()
    assert risk.halt_reason() == "max_losses_per_day"
    risk.reset_today()


def test_post_loss_cooldown(monkeypatch):
    risk.reset_today()
    assert risk.in_post_loss_cooldown() is False
    risk.record_realized_pnl(-1.0)
    assert risk.in_post_loss_cooldown() is True
    # Simulate elapsed cooldown by passing a future "now"
    future = time.time() + config.POST_LOSS_COOLDOWN_MINUTES * 60 + 10
    assert risk.in_post_loss_cooldown(now=future) is False
    risk.reset_today()


def test_slot_available():
    assert risk.slot_available(0, 3) is True
    assert risk.slot_available(2, 3) is True
    assert risk.slot_available(3, 3) is False
    assert risk.slot_available(5, 0) is False
