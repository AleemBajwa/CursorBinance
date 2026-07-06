"""
Central configuration for CursorBinance rotation bot.

All numbers come from PROJECT_SPEC.md. Change values here only.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")


# ----- Paths ---------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
STATE_DIR = BASE_DIR / "state"
LOG_DIR = BASE_DIR / "logs"
STATUS_FILE = BASE_DIR / "status.json"
TRADES_LOG = BASE_DIR / "trades.log"

STATE_DIR.mkdir(exist_ok=True)
LOG_DIR.mkdir(exist_ok=True)


# ----- Exchange ------------------------------------------------------------
USE_TESTNET: bool = os.getenv("USE_TESTNET", "true").lower() == "true"
BINANCE_API_KEY: str = os.getenv("BINANCE_API_KEY", "")
BINANCE_SECRET_KEY: str = os.getenv("BINANCE_SECRET_KEY", "")

# When on testnet, market-data reads (klines, tickers, order book) use a
# public mainnet client because Binance testnet only has ~18 days of history,
# which is too short for the 50-day macro EMA. Orders still hit testnet.
# Set USE_MAINNET_DATA=false to force testnet data for everything.
USE_MAINNET_DATA: bool = (
    os.getenv("USE_MAINNET_DATA", "true" if USE_TESTNET else "false").lower() == "true"
)


# ----- Universe ------------------------------------------------------------
TOP_N: int = 20
QUOTE_ASSET: str = "USDT"

# Bases we will NEVER buy as the asset (we hold USDT against alts).
BLACKLISTED_BASES: tuple[str, ...] = (
    "USDC", "FDUSD", "TUSD", "USDP", "DAI", "BUSD",
    "USD1", "RLUSD",  # dollar-pegged stables
    "EUR", "GBP", "TRY", "BRL", "RUB", "UAH", "ARS",
    "AEUR", "EURI", "USTC", "PAXG",  # PAXG is gold, not a target
)

# BTC reference symbol for RS calculation and BTC regime filter.
BTC_SYMBOL: str = "BTCUSDT"


# ----- Timeframes ----------------------------------------------------------
INTERVAL_SIGNAL: str = "1h"      # RSI / RS / Velocity / 1h EMA
INTERVAL_MACRO: str = "1d"       # 50-day EMA for macro filter
CANDLES_SIGNAL: int = 200        # how many 1h candles to fetch
CANDLES_MACRO: int = 100         # how many 1d candles to fetch


# ----- Entry policy (testnet must actually trade) ---------------------------
def _env_bool(name: str, default: str) -> bool:
    return os.getenv(name, default).lower() in ("1", "true", "yes")


# When False, alts are scanned even if BTC is below its 50d EMA (was blocking all buys).
REQUIRE_BTC_ABOVE_50D_EMA: bool = _env_bool(
    "REQUIRE_BTC_ABOVE_50D_EMA",
    "false" if USE_TESTNET else "true",
)
REQUIRE_BTC_REGIME_STABLE: bool = _env_bool(
    "REQUIRE_BTC_REGIME_STABLE",
    "false" if USE_TESTNET else "true",
)
REQUIRE_ALT_ABOVE_50D_EMA: bool = _env_bool(
    "REQUIRE_ALT_ABOVE_50D_EMA",
    "false" if USE_TESTNET else "true",
)
REQUIRE_RSI_RISING: bool = _env_bool(
    "REQUIRE_RSI_RISING",
    "false" if USE_TESTNET else "true",
)


# ----- Indicator parameters ------------------------------------------------
RSI_PERIOD: int = 14
# Mainnet defaults; testnet overrides below (paper trading needs real fills).
_RSI_MIN = 45.0
_RSI_MAX = 60.0
_RSI_RISING_LOOKBACK = 3
_VELOCITY_MIN = 0.65
_VELOCITY_MAX = 3.0
_MAX_PCT_ABOVE_1H_EMA = 4.0
_RS_MIN = 1.05
_MAX_24H_GAIN_PCT = 12.0
_MAX_UPPER_WICK_FRACTION = 0.50
_BTC_REGIME_STABLE_CYCLES = 3
_POST_LOSS_COOLDOWN_MINUTES = 30

if USE_TESTNET:
    RSI_MIN: float = 40.0
    RSI_MAX: float = 65.0
    RSI_RISING_LOOKBACK: int = 2
    VELOCITY_MIN: float = 0.25
    VELOCITY_MAX: float = 5.0
    MAX_PCT_ABOVE_1H_EMA: float = 8.0
    RS_MIN: float = 0.98
    MAX_24H_GAIN_PCT: float = 25.0
    MAX_UPPER_WICK_FRACTION: float = 0.70
    BTC_REGIME_STABLE_CYCLES: int = 1
    POST_LOSS_COOLDOWN_MINUTES: int = 5
else:
    RSI_MIN: float = _RSI_MIN
    RSI_MAX: float = _RSI_MAX
    RSI_RISING_LOOKBACK: int = _RSI_RISING_LOOKBACK
    VELOCITY_MIN: float = _VELOCITY_MIN
    VELOCITY_MAX: float = _VELOCITY_MAX
    MAX_PCT_ABOVE_1H_EMA: float = _MAX_PCT_ABOVE_1H_EMA
    RS_MIN: float = _RS_MIN
    MAX_24H_GAIN_PCT: float = _MAX_24H_GAIN_PCT
    MAX_UPPER_WICK_FRACTION: float = _MAX_UPPER_WICK_FRACTION
    BTC_REGIME_STABLE_CYCLES: int = _BTC_REGIME_STABLE_CYCLES
    POST_LOSS_COOLDOWN_MINUTES: int = _POST_LOSS_COOLDOWN_MINUTES

VELOCITY_PERIOD: int = 3         # ROC over last N closes (1h bars)

EMA_1H_PERIOD: int = 20          # 1h trend
EMA_DAILY_PERIOD: int = 50       # daily macro
RS_LOOKBACK_HOURS: int = 24      # 24h window on 1h candles

# Anti falling knife / anti chasing-pump
MAX_24H_DROP_PCT: float = -5.0   # coin 24h change must be greater than this


# ----- Order Book Strength (OBS) ------------------------------------------
MAX_SPREAD_PCT: float = 0.20 / 100   # 0.20%
OBS_DEPTH_LEVELS: int = 5
OBS_BID_ASK_RATIO_MIN: float = 1.0   # bid vol >= ask vol


# ----- Trade economics ----------------------------------------------------
TAKE_PROFIT_NET_PCT: float = 2.2 / 100   # 2.2% NET — bigger swing target, justified
                                         # by the 3-step profit ladder below
ROUND_TRIP_FEE_PCT: float = 0.20 / 100   # ~0.1% each way on spot
# Gross TP needed to net the target after fees:
TAKE_PROFIT_GROSS_PCT: float = TAKE_PROFIT_NET_PCT + ROUND_TRIP_FEE_PCT

STOP_LOSS_PCT: float = 10.0 / 100        # 10% wide initial stop (rarely hit due to ladder below)

# In-trade management (3-step escalating profit ladder)
#   +0.7% gross -> SL to entry+0.3%  (break-even with tiny buffer)
#   +1.0% gross -> SL to entry+0.6%  (first profit lock)
#   +1.7% gross -> SL to entry+1.1%  (trail step — lets winners run further)
#   +2.4% gross -> TP fills          (net ≈ +2.2% after fees)
BE_TRIGGER_PCT: float = 0.7 / 100
BE_STOP_PCT: float = 0.3 / 100
LOCK_TRIGGER_PCT: float = 1.0 / 100
LOCK_STOP_PCT: float = 0.6 / 100
TRAIL_TRIGGER_PCT: float = 1.7 / 100     # at +1.7% gross, ratchet SL up to +1.1%
TRAIL_STOP_PCT: float = 1.1 / 100        # locks ≈ +0.9% NET if the trade reverses
MAX_HOLD_FLAT_MINUTES: int = 300         # 5h before time-flat exit (was 4h — 2.2% needs room)
MAX_HOLD_HARD_MINUTES: int = 480         # 8h absolute max hold (was 6h)
BTC_DUMP_EXIT_PCT: float = 2.5           # if BTC drops > 2.5% in 1h, exit all alts


# ----- Risk / position sizing ---------------------------------------------
SAFE_BALANCE_FACTOR: float = 0.99
MIN_TRADE_USDT: float = 10.0             # Binance minimum (verify per symbol)
DAILY_LOSS_CAP_USDT: float = float(os.getenv("DAILY_LOSS_CAP_USDT", "10.0"))
MAX_SLIPPAGE_PCT: float = 1.5 / 100      # abort/log on >1.5% slippage
COOLDOWN_MINUTES: int = 60               # symbol re-buy lockout after sell

# Account-level brakes
MAX_LOSSES_PER_DAY: int = 4              # halt after 4 LOSING trades in the same day
                                         # (wins do not count — winning streaks are not punished)


# ----- Position-tier table (safe_usdt -> max coins) -----------------------
# Boundaries are strict: > 50 means 50.01+, etc.
POSITION_TIERS: tuple[tuple[float, float, int], ...] = (
    (0.0,     12.0,    0),
    (12.0,    50.0,    1),
    (50.0,    150.0,   2),
    (150.0,   300.0,   3),
    (300.0,   600.0,   4),
    (600.0,   1000.0,  5),
    (1000.0,  2000.0,  6),
    (2000.0,  3000.0,  7),
    (3000.0,  4500.0,  8),
    (4500.0,  6000.0,  9),
)
MAX_SLOTS_HARD_CAP: int = 10   # > 6000 USDT


# ----- Loop timing --------------------------------------------------------
SCAN_INTERVAL_SECONDS: int = 60
UNIVERSE_REFRESH_HOURS: int = 24


# ----- Notifications ------------------------------------------------------
DISCORD_WEBHOOK_URL: str = os.getenv("DISCORD_WEBHOOK_URL", "")
SUMMARY_INTERVAL_MINUTES: int = int(os.getenv("SUMMARY_INTERVAL_MINUTES", "45"))


@dataclass(frozen=True)
class Settings:
    """Snapshot for logging / dashboard."""
    use_testnet: bool = USE_TESTNET
    top_n: int = TOP_N
    interval_signal: str = INTERVAL_SIGNAL
    interval_macro: str = INTERVAL_MACRO
    rsi_min: float = RSI_MIN
    rsi_max: float = RSI_MAX
    velocity_min: float = VELOCITY_MIN
    velocity_max: float = VELOCITY_MAX
    rs_min: float = RS_MIN
    max_24h_gain_pct: float = MAX_24H_GAIN_PCT
    take_profit_net_pct: float = TAKE_PROFIT_NET_PCT
    stop_loss_pct: float = STOP_LOSS_PCT
    daily_loss_cap_usdt: float = DAILY_LOSS_CAP_USDT
    cooldown_minutes: int = COOLDOWN_MINUTES
    max_losses_per_day: int = MAX_LOSSES_PER_DAY


SETTINGS = Settings()
