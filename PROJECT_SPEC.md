# CursorBinance Rotation Bot — Project Specification

**Version:** 1.4  
**Last updated:** 2026-05-29  
**Status:** **Live on Oracle (testnet)** — **testnet drive mode** (BTC macro gate off; relaxed per-coin gates so paper bot actually trades)  
**Purpose:** Single source of truth for strategy, operating rules, and how the repo is built and deployed. Refer to this document before any implementation or change.

**Related docs:** [`bot/README.md`](bot/README.md) (run/test), [`ORACLE_DEPLOY.md`](ORACLE_DEPLOY.md) (VM handhold guide).

---

## 0. Implementation status (as of 2026-05-24)

| Area | Status |
|------|--------|
| Python bot (`bot/`) | **Done + hardened** — scan loop, entry gates, OCO, 3-step profit ladder, 5 account brakes, BTC dump-and-run, startup reconcile, mainnet-data-on-testnet, Discord |
| Unit tests | **102 passed** (`bot/tests/`) |
| Dashboard (`dashboard/`) | **Done** — Next.js read-only UI, polls `status.json` |
| Local testnet | **Verified** — `verify_setup.py`, `bot.py --once`, full loop |
| Oracle deploy | **Live** — running under `systemd` on Ubuntu 22.04 ARM VM |
| Phase 1 (testnet on VM) | **Running** — 45-min Discord summaries active |
| Phase 2 (live ~60 USDT) | **Not started** — pending sustained-positive expected value over ≥ 1 week of testnet |

### Repo layout (actual)

```
CursorBinance/
├── PROJECT_SPEC.md              # this document
├── ORACLE_DEPLOY.md             # Oracle VM step-by-step
├── fix-ssh-key.ps1              # Windows SSH key ACL helper
├── bot/
│   ├── bot.py                   # main loop
│   ├── config.py                # constants (mirrors §5–7)
│   ├── indicators.py            # RSI, EMA, ROC, RS, OBS (no pandas_ta)
│   ├── universe.py
│   ├── state_manager.py
│   ├── risk.py
│   ├── exchange_interface.py    # client singleton, OCO, clock sync (-1021),
│   │                            # public-mainnet data client, cancel_oco, market sell
│   ├── notifications.py
│   ├── status_export.py         # atomic status.json write
│   ├── scan_snapshot.py         # rich dashboard payload (version 2)
│   ├── scan_journal.py          # rolling near-miss journal + Discord summary
│   ├── verify_setup.py
│   ├── requirements.txt
│   ├── .env.example
│   ├── tests/                   # 102 tests (includes test_brakes.py)
│   └── deploy/
│       ├── copy-to-oracle.ps1   # Windows → VM copy
│       ├── install_on_vm.sh     # venv + systemd on Ubuntu
│       └── systemd/
│           ├── cursorbinance.service
│           └── (optional) cursorbinance-dashboard.service via install script
└── dashboard/                   # Next.js App Router
    ├── app/
    ├── components/
    └── lib/types.ts             # BotStatus schema (v2)
```

Runtime paths on VM: `/opt/cursorbinance/` (bot, dashboard, spec).

---

## 1. Vision & Philosophy

### What we are building

A **fully autonomous spot trading bot** for Binance that:

- Rotates capital across qualified coins (constant rotation).
- Buys only when a **strict checklist** passes (not blind trading).
- Sells at **take profit** or **stop loss** via exchange OCO orders.
- Runs **24/7** on a persistent host (target: Oracle Cloud Always Free VM).
- Uses **live API balance** every cycle (stateless — no hardcoded USDT/BTC amounts).
- **Requires no manual trades** to operate — user does not approve each buy/sell.

A **Next.js dashboard** (mobile + laptop) provides **read-only** live stats and updates. The bot does **not** depend on the dashboard to trade; if the dashboard is down, the bot keeps running.

### What “risk-managed” means (not “risk-free”)

The user’s goal is **best seat belts** (rules, caps, filters, testnet, monitoring), not guaranteed profit. Losses can still happen. The bot must **stop** when daily loss limits hit, not revenge-trade.

### Autonomy vs dashboard (important)

| Component | Role |
|-----------|------|
| **Bot (Oracle VM)** | Executes all trades, OCO, rotation, risk stops — **always on** |
| **Discord** | Push alerts for key events |
| **Next.js dashboard** | **View only** — balance, open positions, PnL, candidate radar, bot status |
| **User** | Optional: emergency stop via Binance (disable API key) or future dashboard kill switch — **not** required for daily operation |

### What we are NOT building (v1)

- Futures / leverage
- LLM discretionary “AI picks the coin”
- Withdraw-enabled API keys
- Guaranteed daily or monthly returns
- Manual “approve each trade” workflow (dashboard is not a trading terminal in v1)

### Lessons from prior work (`Super_Momentum_Bot`)

A previous strategy lost ~**20 USDT** with: RSI ≤ 52 + high velocity + RS ≥ 1.1 on 15m — often **buying falling knives** (crash velocity mistaken for momentum).

**Mitigations in this spec:** RSI ≥ 45 (momentum bias), velocity must be **up**, macro EMA filters, anti–falling-knife rules, OBS liquidity checks.

---

## 2. Capital & Phases

| Phase | Capital | Duration | Goal | Status |
|-------|---------|----------|------|--------|
| **1 — Paper** | Binance **testnet** | **48 hours** | Prove bot runs: rules, OCO, rotation, cooldown, logs. **PnL not pass/fail.** | **Active target** (Oracle) |
| **2 — Live (small)** | **~60 USDT** active in bot | After Phase 1 OK | Real execution with same rules. | Not started |
| **Reserve** | **~120 USDT** | Not touched by bot initially | Safety buffer. | — |
| **Full scale** | Up to **180 USDT** | Only after live logs look sane | User decision; not automatic after 48h. | — |

**Starting live reference balance:** ~180 USDT total account context; tier table applies to **free USDT** on spot.

---

## 3. Markets & Universe

| Item | Rule |
|------|------|
| Market | **Spot only** (USDT pairs) |
| Universe | **Top 20** symbols by **24h quote volume** on Binance Spot USDT |
| Refresh | Rebuild top-20 list **once per day** (`universe.py`) |
| Blacklist | Stable/fiat-pegged bases in `config.BLACKLISTED_BASES` |
| Scan | Evaluate all top 20 each cycle; open buys only for symbols passing **all** buy rules |
| Max concurrent | From **position tier table** (§5) — at ~180 USDT → **3 coins** |

---

## 4. Rotation Model

1. Capital is always eligible to be **in USDT or in positions** (constant rotation).
2. When a position hits **take profit** → sell → USDT returns to pool → scan for next qualified coin.
3. When a position hits **stop loss** → sell → same rotation; symbol enters **cooldown**.
4. **Cooldown:** After any sell, that symbol cannot be bought again for **60 minutes**.
5. Do not open duplicate positions in the same symbol.
6. **ALERT / scanning states** do not consume a position slot — only **filled holds with OCO** count.

---

## 5. Position Sizing (Balance → Max Coins)

Use **`safe_usdt = free_USDT × 0.99`** for tier lookup.  
**Per-trade size:** `trade_usdt = safe_usdt / max_coins`  
**Minimum order:** ≥ **10 USDT** (Binance typical minimum; confirmed per symbol at runtime via lot filters).

### Tier table (locked — implemented in `config.POSITION_TIERS`)

| safe_usdt | Max coins |
|-----------|-----------|
| < 12 | 0 |
| 12 – 50 | 1 |
| > 50 – 150 | 2 |
| > 150 – 300 | 3 |
| > 300 – 600 | 4 |
| > 600 – 1,000 | 5 |
| > 1,000 – 2,000 | 6 |
| > 2,000 – 3,000 | 7 |
| > 3,000 – 4,500 | 8 |
| > 4,500 – 6,000 | 9 |
| > 6,000 | **10** (hard cap) |

**Boundary rule:** `> 50` means strictly greater than 50 (50.01+). Same for 150, 300, etc.

**Example at 180 USDT:** safe ≈ 178.2 → **3 slots** → ~**59 USDT** per new buy.

**Balance source:** `exchange_interface.get_free_usdt()` every scan — no local balance persistence.

---

## 6. Timeframes & Indicators

| Use | Timeframe |
|-----|-----------|
| RSI, RS, Velocity, 1h EMA | **1h** candles |
| Macro trend (50 EMA) | **1d** candles |
| BTC regime (50 EMA) | **1d** candles |

### Indicator definitions (implemented in `indicators.py`)

| Indicator | Definition |
|-----------|------------|
| **RSI(14)** | Wilder RSI on 1h closes; must be **45 ≤ RSI ≤ 60** (band — see §7a) |
| **RS vs BTC** | Alt 24h % return / BTC 24h % return on 1h window (`RS_LOOKBACK_HOURS=24`); ratio ≥ **1.05** (testnet; **1.1** mainnet) |
| **Velocity** | **ROC:** `(close - close[-3]) / close[-3] × 100` on 1h; must be **> 0.65 and ≤ 3.0** (testnet; **0.8** mainnet) |
| **Velocity direction** | Last 1h candle **close > open** |
| **RSI rising** | RSI(now) > RSI(3 bars ago) |
| **1h 20 EMA** | Price above 20-period EMA on 1h **AND** ≤ **4%** above it (stretch guard) |
| **Daily 50 EMA** | Price above 50-period EMA on 1d |
| **24h change** | Binance 24h ticker % change; must be **> −5% AND < +12%** (testnet; **+10%** mainnet) |
| **Upper wick** | Last 1h candle upper-wick fraction (`(high − max(open,close)) / range`) must be **< 0.50** |
| **OBS — spread** | (ask − bid) / ask ≤ **0.20%** |
| **OBS — depth** | Sum top-5 bid qty ≥ sum top-5 ask qty |
| **BTC dump (1h)** | Last 1h BTC candle close-vs-open drop ≥ **2.5%** — triggers exit-all-alts |

No `pandas_ta` dependency — pure pandas/numpy for Python 3.11+ compatibility.

### Market data source (testnet vs live)

When `USE_TESTNET=true` and `USE_MAINNET_DATA=true` (default), all market-data reads (klines, ticker, depth) use a **public mainnet client**; only **orders** route through the testnet client. This compensates for testnet's thin history (~18 days, frequent gaps) and means indicators reflect real market conditions even on the paper account.

---

## 7. Master Parameter Table (Buy & Sell)

| # | When | Parameter | Rule |
|---|------|-----------|------|
| 1 | Buy | Market | Spot only |
| 2 | Buy | Universe | Top 20 USDT pairs by 24h volume |
| 3 | Buy | Blacklist | No stable/fiat-pegged coins |
| 4 | Buy | Timeframe | 1h signals + 1d macro |
| 5 | Buy | Macro filter | Price > 50-day EMA (daily) |
| 6 | Buy | RSI(14) band | **45 ≤ RSI ≤ 60** (lower band: momentum; upper band: anti top-buy) |
| 7 | Buy | RSI rising | RSI(now) > RSI(3 bars ago) |
| 8 | Buy | RS vs BTC | ≥ **1.05** (testnet; 1.1 mainnet) |
| 9 | Buy | Velocity band | **0.65 < ROC(3h) ≤ 3.0%** (testnet; 0.8 mainnet) |
| 10 | Buy | Velocity direction | Last 1h bar up |
| 11 | Buy | Upper wick | Last 1h wick < **50%** of range (rejects supply-zone hits) |
| 12 | Buy | 1h trend | Price > 20 EMA (1h) |
| 13 | Buy | 1h EMA distance | Price ≤ **4%** above 1h 20 EMA (anti-stretched entries) |
| 14 | Buy | BTC regime — level | BTC > 50-day EMA (daily) |
| 15 | Buy | BTC regime — stability | BTC has been above 50d EMA for **≥ 3 consecutive cycles** (testnet; **6** mainnet) |
| 16 | Buy | BTC dump (1h) | No alt buys when BTC dropped ≥ **2.5%** in the last 1h candle |
| 17 | Buy | 24h dump filter | Coin 24h change > **−5%** |
| 18 | Buy | 24h pump filter | Coin 24h change < **+12%** (testnet; **+10%** mainnet) |
| 19 | Buy | OBS spread | ≤ 0.20% |
| 20 | Buy | OBS depth | Top-5 bid vol ≥ top-5 ask vol |
| 21 | Buy | Cooldown — symbol | Not sold in last 60 minutes |
| 22 | Buy | Cooldown — post-loss | No new buys for **30 min** after ANY losing exit (`POST_LOSS_COOLDOWN_MINUTES`) |
| 23 | Buy | Duplicate | Not already holding symbol |
| 24 | Buy | Max positions | From tier table (§5) |
| 25 | Buy | Size | safe_usdt / max_coins |
| 26 | Buy | Min order | ≥ ~10 USDT |
| 27 | Buy | Free balance | Sufficient USDT |
| 28 | Buy | Daily loss cap | Bot **halted** if day loss ≥ **~10 USDT** (`DAILY_LOSS_CAP_USDT`) |
| 29 | Buy | Max losses per day | Bot **halted** after **4** losing trades in one UTC day, even non-consecutive (`MAX_LOSSES_PER_DAY`) |
| 31 | Buy | Execution | Market buy + OCO immediately after fill |
| 32 | Sell | Take profit | **+2.2% net** after fees (OCO limit at +2.4% gross) |
| 33 | Sell | Stop loss (initial) | **−10%** below entry (rarely hit thanks to §7a ladder) |
| 34 | Sell | Profit ladder | BE → Lock → Trail — see **§7a** |
| 35 | Sell | Time-flat exit | Market-close if **5h** passes without reaching BE trigger (`MAX_HOLD_FLAT_MINUTES`) |
| 36 | Sell | Time-hard exit | Market-close at **8h** held no matter what (`MAX_HOLD_HARD_MINUTES`) |
| 37 | Sell | BTC dump exit | Market-close ALL open alts when BTC drops ≥ 2.5% in 1h |
| 38 | Sell | Exit method (default) | OCO on exchange (in-trade brakes re-bracket as they trigger) |
| 39 | Sell | After TP | Rotate USDT to next qualified coin |
| 40 | Sell | After any sell | 60 min symbol cooldown |
| 41 | Both | Rotation | Freed USDT re-enters buy pool |
| 42 | Both | Phase 1 | Testnet on Oracle (open-ended; advance when EV positive) |
| 43 | Both | Phase 2 | ~60 USDT live / ~120 reserve |

**Code entry point:** `bot.evaluate_buy()` in `bot.py` (all gates must pass).

---

## 7a. Brake Layer (in-trade management)

After a fill, **`bot.manage_open_position()`** runs every cycle. It evaluates from
most-protective downwards and re-brackets (cancel old OCO + place new) when a tier
fires. Once a flag is set in state, that tier won't re-fire.

### Profit ladder (3 steps)

| Trigger (gross gain from entry) | Action | Stop loss moves to | Outcome on reversal (net of fees) |
|---|---|---|---|
| **+0.7%** | BE move | entry × **1.003** | ≈ **+0.1% net** (scratch trade) |
| **+1.0%** | Profit lock | entry × **1.006** | ≈ **+0.4% net** |
| **+1.7%** | Trail step | entry × **1.011** | ≈ **+0.9% net** |
| **+2.4%** | TP fills | — | ≈ **+2.2% net** (full win) |

### Time + macro exits

| Brake | Rule |
|---|---|
| Time-flat | 5h elapsed without reaching BE trigger → market close |
| Time-hard | 8h elapsed regardless of state → market close |
| BTC dump | BTC last 1h candle ≥ 2.5% drop → market-close ALL open alts |

### Account-level kill switches (any halts the day)

| Brake | Rule | Reason code |
|---|---|---|
| Daily loss cap | Realised P&L ≤ −10 USDT for the day | `daily_loss_cap` |
| Max losses/day | 4 losing exits (interleaved with wins OK) | `max_losses_per_day` |
| Post-loss cooldown | 30 min global pause after ANY loss (does not halt the day, just pauses new buys) | `post_loss` |

### Take profit & fees (config)

- `TAKE_PROFIT_NET_PCT = 2.2%`
- `ROUND_TRIP_FEE_PCT = 0.2%` assumed → `TAKE_PROFIT_GROSS_PCT ≈ 2.4%` for OCO limit price
- OCO prices computed from **average fill price**, not last ticker

### Risk/reward (post-ladder)

Worst case (price never reaches +0.7%) loses ~10%. **Best case wins +2.2% net.** With
the ladder, "failed" trades that touched +0.7%/+1.0%/+1.7% exit as small wins or
scratch trades instead of full 10% losses — so the effective break-even win rate is
far lower than the raw TP-to-SL ratio suggests. Real distribution must be measured
from live logs.

### Crash-survival: `startup_reconcile()`

On boot, only re-syncs symbols that **our own state file** already marks
`POSITION_OPEN`. Random non-zero account balances (common on testnet faucets,
or manually-held coins on live) are left alone — the bot does not own them.

### Failure mode: CRITICAL_ERROR

If market buy succeeds but OCO/setup fails → symbol state **`CRITICAL_ERROR`**,
no retry buy. Same applies if a `_market_close` (time/BTC-dump exit) fails after
the OCO was cancelled. User must close position manually and reset state file.

---

## 8. State Machine (per symbol)

```
SCANNING ──(all §7 gates pass)──> MARKET BUY ──> POSITION_OPEN (OCO live)
                                                       │
                                                       │  every cycle, manage_open_position():
                                                       │    +0.7% → set be_moved=true, re-bracket
                                                       │    +1.0% → set lock_moved=true, re-bracket
                                                       │    +1.7% → set trail_moved=true, re-bracket
                                                       │    time/btc dump → market close
                                                       ▼
                          OCO filled (TP or SL)  OR  market close
                                       │
                                       ▼
                       SCANNING + last_exit_time + symbol cooldown
                                       │
                                       │  if losing: also start post-loss cooldown,
                                       │             bump consec_losses + losses counters
                                       ▼
                  (account-level halt fires if thresholds hit — §7a)

CRITICAL_ERROR → manual intervention (buy filled but OCO failed,
                  cancel-OCO-then-sell race, orphan tracked balance, etc.)
```

**Per-symbol state fields (`bot/state/{SYMBOL}.json`):**

| Field | Meaning |
|---|---|
| `status` | `SCANNING` / `POSITION_OPEN` / `CRITICAL_ERROR` |
| `buy_price`, `quantity`, `order_list_id`, `entered_at` | Position metadata |
| `be_moved`, `lock_moved`, `trail_moved` | Profit-ladder flags (one-way `True`) |
| `peak_price` | Reserved for future trailing-stop refinements |
| `last_exit_time` | Used by 60-min symbol cooldown |
| `last_error` | Last exit reason or fault tag |

**Storage:** `bot/state/{SYMBOL}.json` with `threading.RLock` in `state_manager.py`.

**Daily ledger:** `bot/state/_daily_pnl.json` (separate file, `threading.RLock`),
tracks `{pnl, trades, wins, losses, consec_losses, halted, halt_reason, last_loss_ts}`
per UTC day.

**Do not count ALERT/SCANNING as an open slot** — only `POSITION_OPEN` with live OCO.

---

## 9. Infrastructure & Security

### Hosting

| Item | Choice |
|------|--------|
| Production host | **Oracle Cloud** Always Free VM (Ubuntu 22.04+ ARM, e.g. `VM.Standard.A1.Flex` 1 OCPU / 6 GB) |
| Install path | `/opt/cursorbinance/` |
| Process | `systemd` — `cursorbinance.service` (auto-restart) |
| Optional | `cursorbinance-dashboard.service` on port **3000** (open in security list if used) |
| Not suitable | Vercel serverless (no 24/7 worker) |

### Deploy from Windows

```powershell
cd D:\CursorBinance\bot\deploy
.\copy-to-oracle.ps1 -Ip "YOUR_VM_IP" -KeyPath "D:\path\to\private.key"
```

Then on VM: `./bot/deploy/install_on_vm.sh` (creates `.env`, venv, starts systemd).

Full steps: **[ORACLE_DEPLOY.md](ORACLE_DEPLOY.md)**. SSH key ACL issues: **`fix-ssh-key.ps1`** at repo root.

### API keys

- Permissions: **Spot trade ON**, **Withdraw OFF**
- IP whitelist to VM public IP when possible
- Secrets in `bot/.env` only — never commit (`.gitignore` covers `.env`, `state/`, `logs/`)

### Environment variables (`bot/.env`)

| Variable | Purpose |
|----------|---------|
| `BINANCE_API_KEY` | API key |
| `BINANCE_SECRET_KEY` | Secret |
| `USE_TESTNET` | `true` for Phase 1, `false` for live |
| `USE_MAINNET_DATA` | `true` (default) routes market-data reads to public mainnet even on testnet |
| `DISCORD_WEBHOOK_URL` | Optional alerts (also drives 45-min summary) |
| `DAILY_LOSS_CAP_USDT` | Optional override (default 10) |

### Required safety code (implemented)

- **Thread-safe** Binance client singleton (`threading.Lock` in `exchange_interface.py`)
- **Clock sync:** `timestamp_offset` on client init to fix Binance **-1021** when host clock drifts (common on Windows)
- **Double-buy trap:** buy OK + OCO fail → `CRITICAL_ERROR`
- **Exception handling:** `BinanceAPIException` + generic around execution
- Rate limit backoff on 429/418

### Monitoring & notifications

- `bot/logs/bot.log` + systemd logs
- **Discord:** buy, sell, daily stop, `CRITICAL_ERROR`, start/stop (if webhook set)
- `bot/status.json` — rewritten each scan for dashboard

---

## 10. Dashboard (Next.js)

### Purpose

Live visibility on phone or laptop — **not** required for the bot to trade.

### Stack (built)

| Layer | Choice |
|-------|--------|
| Frontend | **Next.js** App Router, mobile-friendly layout |
| Data | Bot writes `bot/status.json`; dashboard `GET /api/status` reads `STATUS_FILE` env |
| Auth | None in v1 (do not expose Binance keys to browser) |
| Hosting | Same Oracle VM optional (`install_on_vm.sh` can enable dashboard service) |

### UI (v1 — matches strategist-style layout)

- **Portfolio table:** cash row + open positions (entry, price, PnL %, RSI, velocity, RS)
- **Net bar:** net equity, peak, portfolio PnL %
- **Strategy bar:** BULL/BEAR regime, BTC gate, liquidity, slots, per-trade USDT, heartbeat
- **Candidate radar:** top 5 non-held symbols by velocity with status labels

### `status.json` schema (version 2)

Written by `scan_snapshot.collect_dashboard_data()` each cycle. Key fields:

- `version`: **2**
- `halted`, `use_testnet`, `link_active`
- `header`: `net_equity_usdt`, `returned_history_usdt`, `active_portfolio_count`
- `portfolio_rows[]`, `net_portfolio`, `strategy_bar`, `candidate_radar[]`
- `daily.pnl_usdt`, `daily.loss_cap_hit`
- `universe[]`

Legacy `status_export.build_snapshot()` (version 1) exists but **bot loop uses v2** via `scan_snapshot`.

### Data flow

```
bot.py (every SCAN_INTERVAL_SECONDS=60)
  → collect_dashboard_data() → status_export.write_status() → bot/status.json
  → Discord on trade events
dashboard (Next.js) → polls /api/status every ~10–30s
```

Local dev: run bot + `cd dashboard && npm run dev` (set `STATUS_FILE` to bot’s `status.json`).

---

## 11. How to Build & Operate

### Tech stack (as built)

| Component | Choice |
|-----------|--------|
| Language | Python 3.11+ (tested 3.13) |
| Exchange lib | `python-binance` |
| Data / indicators | `pandas`, `numpy` (custom RSI/EMA/ROC) |
| Config | `config.py` + `bot/.env` |
| State | `state_manager.py` — per-symbol JSON + lock |
| Dashboard | Next.js 15 + TypeScript |
| Alerts | Discord webhooks |

### Build order (historical — all core steps done)

1. ~~exchange_interface.py~~  
2. ~~indicators.py + universe.py~~  
3. ~~state_manager.py~~  
4. ~~risk.py~~  
5. ~~bot.py~~  
6. ~~status_export.py + notifications.py + scan_snapshot.py~~  
7. **48h testnet on Oracle** ← current  
8. ~~Oracle deploy scripts~~  
9. Small live (~60 USDT) — after Phase 1  
10. ~~dashboard/~~ — built; optional on VM  

### Main loop (implemented)

```
on boot: startup_reconcile() — restore/clean only our tracked POSITION_OPEN states

every 60 seconds (config.SCAN_INTERVAL_SECONDS):
  if daily_loss_hit:                       # any kill switch from §7a
    write halted snapshot + skip
  refresh top 20 if new day
  safe_usdt, max_coins from live balance + risk.py

  # BTC macro reads
  btc_macro_ok      = BTC > 50d EMA
  regime_stable     = BTC_REGIME_STABLE_CYCLES of consecutive btc_macro_ok
  btc_dump          = last 1h BTC candle dropped ≥ 2.5%
  post_loss_cd      = within 30 min of last losing exit

  # 1a) manage every open position (BE, lock, trail, time exits, dump exit)
  for symbol in top20: manage_open_position(symbol, btc_1h, btc_dump)

  # 1b) reconcile OCO fills → realised PnL → record into risk ledger
  for symbol in top20: reconcile_open_position(symbol)

  # 2) only scan new buys when all macro gates green
  if btc_macro_ok and regime_stable and not btc_dump and not post_loss_cd:
    for symbol in top20:
      if slot free and not in cooldown and not duplicate:
        if evaluate_buy() passes: market buy + OCO

  collect_dashboard_data() → write status.json
  scan_journal.maybe_emit() → push 45-min summary to Discord if window elapsed
```

### Local commands

```powershell
cd bot
python -m pip install -r requirements.txt
Copy-Item .env.example .env   # edit with testnet keys
python verify_setup.py
python bot.py --ping
python bot.py --once
python bot.py                  # 24/7 loop
python -m pytest tests/ -v
```

### Reuse note (`Super_Momentum_Bot`)

Patterns ported from `d:\Super_Momentum_Bot\` but **buy rules and timeframes differ** — do not merge old 15m dip logic into this bot.

---

## 12. Open Items / Future (not v1)

- [x] Velocity formula — ROC 3-bar in `indicators.roc()`
- [x] Discord webhook integration + 45-min rolling summaries
- [x] Dashboard v1 UI + status v2 schema
- [x] Oracle systemd + install script + Windows copy script
- [x] **Full risk-management brake layer** (§7a) — ladder, time exits, BTC dump, account kill switches
- [x] `startup_reconcile()` for crash-survival
- [x] Mainnet-data-on-testnet for accurate indicators
- [ ] **≥ 1 week sustained positive expected value on Oracle testnet** before Phase 2
- [ ] True trailing stop (continuous ratchet vs current 3-step ladder)
- [ ] Dashboard auth (password or API key on `/api/status`)
- [ ] Optional v2: dashboard **kill switch**
- [ ] Optional: tighten Oracle SSH to home IP only (security list)
- [ ] Extend tier table if account grows beyond 6000 USDT

---

## 13. Success Criteria

### Phase 1 — testnet pass (open-ended, observe in Discord summaries)

- [x] Bot stays running under `systemd` (auto-restart on crash)
- [x] Buys only when full §7 checklist passes (`evaluate_buy` — 30+ gates)
- [x] OCO placement + in-trade re-bracket path covered by tests
- [x] §7a ladder mechanics covered by unit tests (BE / lock / trail / time / dump)
- [x] 60m symbol cooldown + 30m post-loss cooldown enforced
- [x] Tier sizing matches §5
- [x] All account kill switches halt the bot for the day
- [ ] **Trade-level evidence over multiple days:** TP fills, ladder steps, time-flat exits firing as designed (observe in Discord)
- [ ] **Positive expected value across ≥ ~20 closed trades** before considering Phase 2

### Phase 2 advancement gate

- [ ] Phase 1 above satisfied
- [ ] User reviews Discord summaries and is satisfied with brake behaviour
- [ ] Switch `.env` to live keys (Spot trade ON, Withdraw OFF, IP-whitelisted)
- [ ] Start with **single trade-size cap = ~60 USDT free** (not 180); rest stays untouched

### NOT required at any stage

- Profitable PnL on first day, first week, or first month
- 10% monthly return (user goal, **not** a code-level guarantee)

---

## 14. Change Log

| Date | Change |
|------|--------|
| 2026-05-23 | Initial spec from design conversation |
| 2026-05-23 | Discord webhook for Oracle live deploy |
| 2026-05-23 | Fully autonomous bot + Next.js read-only dashboard |
| 2026-05-23 | **v1.1:** Mark implementation complete; document repo layout, status v2, deploy path, ROC velocity, clock sync, Phase 1 in progress; link ORACLE_DEPLOY.md |
| 2026-05-24 | **v1.2:** Hardened brake layer. Added RSI band (45–60), velocity band (0.8–3%), 1h EMA distance cap (≤4%), upper-wick filter (<50%), 24h pump cap (<10%), BTC regime stability (6 cycles), BTC 1h dump exit (2.5%). New §7a profit ladder: BE 0.7→1.003, lock 1.0→1.006, **trail 1.7→1.011**, **TP bumped 1.4%→2.2% net**. Time exits 5h flat / 8h hard. Account kill switches: 2 consecutive losses, 4 losses/day, 30-min post-loss cooldown. `startup_reconcile()` rewritten to only touch tracked positions. `USE_MAINNET_DATA` flag for testnet data accuracy. `scan_journal.py` + 45-min Discord summaries. Test count 71 → **102**. |
| 2026-05-24 | **v1.3 (testnet tuning):** Slightly relaxed entry gates to allow more paper trades while brakes stay on: `RS_MIN` 1.1→**1.05**, `VELOCITY_MIN` 0.8→**0.65**, `MAX_24H_GAIN_PCT` 10→**12%**, `BTC_REGIME_STABLE_CYCLES` 6→**3**. Revert to v1.2 values before mainnet. |
| 2026-05-29 | **v1.4 (testnet drive mode):** Root cause of zero buys: **BTC below 50d EMA** blocked every cycle. Testnet defaults: `REQUIRE_BTC_ABOVE_50D_EMA=false`, `REQUIRE_BTC_REGIME_STABLE=false`, `REQUIRE_ALT_ABOVE_50D_EMA=false`, `REQUIRE_RSI_RISING=false`. Relaxed RS/RSI/velocity/pump/wick gates. Post-loss cooldown **5 min** on testnet. **Revert all v1.4 flags/thresholds before mainnet.** Removed `consec_losses` daily halt (prior change). |

---

*End of specification. Update this file when strategy, deployment, or phase decisions change.*
