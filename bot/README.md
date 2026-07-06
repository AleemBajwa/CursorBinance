# CursorBinance Rotation Bot

Spot trading bot per **`../PROJECT_SPEC.md`**. Top 20 USDT pairs, RSI + RS + Velocity + OBS + anti-falling-knife filters, OCO exits, tiered position sizing.

---

## Quick start (testnet)

```powershell
cd bot
python -m pip install -r requirements.txt

# Create your env from the template
Copy-Item .env.example .env
# Edit .env with testnet keys from https://testnet.binance.vision/
notepad .env

# Verify connection
python bot.py --ping

# Single scan, no live loop (sanity check)
python bot.py --once

# Start full 24/7 loop
python bot.py
```

The bot:

- Calls Binance every cycle (no cached balance)
- Scans top 20 USDT pairs by 24h volume
- Buys only if **all** 23 gates pass (see `evaluate_buy` in `bot.py`)
- Places **OCO** (TP `~1.55–1.6%` gross / SL `-10%`) immediately after fill
- Enforces **60-min cooldown** per symbol after a sell
- **Halts for the day** if realized PnL ≤ `-DAILY_LOSS_CAP_USDT` (default 10)
- Writes `status.json` for the Next.js dashboard
- Sends Discord alerts if `DISCORD_WEBHOOK_URL` is set

---

## Test loop

```powershell
python -m pytest tests/ -v
```

71 tests cover config, indicators, risk tiers, state manager, universe filter, exchange helpers, and the buy gate / OCO flow with fake exchange.

---

## File map

| File | Role |
|------|------|
| `config.py` | All constants + tier table |
| `indicators.py` | RSI, EMA, ROC (velocity), RS vs BTC, OBS |
| `universe.py` | Top 20 USDT pairs, blacklist, daily refresh |
| `state_manager.py` | Per-symbol JSON state, locks, cooldowns |
| `risk.py` | Tier lookup, slot counting, daily PnL stop |
| `exchange_interface.py` | python-binance wrapper, balance, OCO, filters |
| `notifications.py` | Discord webhook + console fallback |
| `status_export.py` | `status.json` snapshot for dashboard |
| `bot.py` | Main loop, buy gate, executor |
| `tests/` | pytest suite (71 tests, no network) |
| `deploy/systemd/` | Oracle service unit template |

`state/`, `logs/`, `status.json` are created at runtime and git-ignored.

---

## What this bot will NOT do

- Trade futures or with leverage
- Send withdrawals (API key must be `trade-only`)
- Compute its own balance from memory (always live `get_asset_balance`)
- Re-buy a symbol within 60 minutes of selling it
- Trade if BTC is below its 50-day EMA
- Open more positions than the tier table allows
- Open a 2nd position in the same symbol

If a market buy succeeds but OCO placement fails, the bot puts that symbol into **`CRITICAL_ERROR`** and stops touching it — you must close that position manually and reset the state.

---

## Oracle deployment (later)

1. Provision Always Free Ubuntu VM.
2. `git clone` (or `scp`) the `bot/` folder to `/opt/cursorbinance/bot`.
3. `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`
4. Create `.env` with **live** keys (`USE_TESTNET=false`) and `DISCORD_WEBHOOK_URL`.
5. Install the systemd unit from `deploy/systemd/cursorbinance.service`.
6. `systemctl enable --now cursorbinance`.

See `deploy/systemd/cursorbinance.service` for the unit template.
