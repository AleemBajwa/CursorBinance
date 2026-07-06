import config


def test_tiers_monotonic_increasing():
    """Each tier's high boundary > previous; slot count strictly increasing."""
    prev_high = -1.0
    prev_slots = -1
    for low, high, slots in config.POSITION_TIERS:
        assert high > low
        assert high > prev_high
        assert slots > prev_slots
        prev_high = high
        prev_slots = slots


def test_constants_basic_sanity():
    assert config.TOP_N == 20
    assert config.QUOTE_ASSET == "USDT"
    assert config.RSI_PERIOD == 14
    if config.USE_TESTNET:
        assert config.RSI_MIN == 40.0
        assert config.VELOCITY_MIN == 0.25
        assert config.RS_MIN == 0.98
        assert not config.REQUIRE_BTC_ABOVE_50D_EMA
        assert not config.REQUIRE_ALT_ABOVE_50D_EMA
    else:
        assert config.RSI_MIN == 45.0
        assert config.VELOCITY_MIN == 0.65
        assert config.RS_MIN == 1.05
    assert config.STOP_LOSS_PCT == 0.10
    assert abs(config.TAKE_PROFIT_NET_PCT - 0.022) < 1e-9
    assert config.TAKE_PROFIT_GROSS_PCT > config.TAKE_PROFIT_NET_PCT
    assert config.COOLDOWN_MINUTES == 60
    assert config.DAILY_LOSS_CAP_USDT > 0


def test_blacklist_contains_stables():
    for sym in ("USDC", "FDUSD", "TUSD", "DAI", "USD1", "RLUSD"):
        assert sym in config.BLACKLISTED_BASES


def test_settings_snapshot():
    s = config.SETTINGS
    assert s.rsi_min == config.RSI_MIN
    assert s.cooldown_minutes == config.COOLDOWN_MINUTES
    assert s.daily_loss_cap_usdt == config.DAILY_LOSS_CAP_USDT
