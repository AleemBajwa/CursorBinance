"""
One-shot setup verification. Run after filling .env:
  python verify_setup.py
"""
from __future__ import annotations

import sys

import config
import exchange_interface as exch
import notifications


def main() -> int:
    errors = []

    if not config.BINANCE_API_KEY or config.BINANCE_API_KEY == "your_api_key_here":
        errors.append("BINANCE_API_KEY missing in .env")
    if not config.BINANCE_SECRET_KEY or config.BINANCE_SECRET_KEY == "your_secret_key_here":
        errors.append("BINANCE_SECRET_KEY missing in .env")

    if errors:
        print("FAIL — fix .env first:")
        for e in errors:
            print(f"  - {e}")
        print("\nRun: .\\setup_env.ps1   OR edit .env manually (do not paste keys in chat).")
        return 1

    print(f"USE_TESTNET={config.USE_TESTNET}")
    print(f"DISCORD={'configured' if config.DISCORD_WEBHOOK_URL else 'not set'}")

    if not exch.test_connection():
        print("FAIL — Binance ping failed. Check keys and testnet flag.")
        return 1
    print("OK — Binance ping")

    bal = exch.get_free_balance("USDT")
    print(f"OK — free USDT balance: {bal:.4f}")

    tickers = exch.fetch_24h_tickers()
    if not tickers:
        print("WARN — no tickers returned")
    else:
        print(f"OK — {len(tickers)} tickers fetched")

    if config.DISCORD_WEBHOOK_URL:
        ok = notifications.notify_info("CursorBinance setup test — Discord webhook works.")
        print("OK — Discord test message sent" if ok else "WARN — Discord webhook failed")
    else:
        print("SKIP — Discord not configured")

    print("\nAll checks passed. Start bot: python bot.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
