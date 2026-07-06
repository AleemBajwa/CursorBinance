"""
Smoke test: place a small SELL OCO bracket on testnet and immediately cancel it.

Run this against the live testnet account to verify the OCO schema.
Uses the existing orphan NEAR balance — places a wide bracket far from market
so it definitely doesn't fill, then cancels.

Usage:
    /opt/cursorbinance/bot/.venv/bin/python /opt/cursorbinance/bot/smoke_oco.py
"""
from __future__ import annotations

import sys
import time

sys.path.insert(0, "/opt/cursorbinance/bot")

import exchange_interface as e


SYMBOL = "NEARUSDT"
TEST_QTY = 5.0  # small slice of the 659 NEAR sitting orphan


def main() -> int:
    last = e.fetch_last_price(SYMBOL)
    if not last:
        print("FAIL: could not fetch last price")
        return 2
    print(f"Last {SYMBOL} = {last}")

    # Realistic bracket (similar to live: TP +2.2%, SL -1.3%) so it passes
    # symbol PERCENT_PRICE_BY_SIDE filter but is far enough from market that
    # it almost certainly does not fill in the ~1s before we cancel.
    tp = round(last * 1.022, 4)
    sp = round(last * 0.987, 4)
    slp = round(last * 0.985, 4)
    print(f"Attempting OCO: qty={TEST_QTY} TP={tp} stopTrigger={sp} stopLimit={slp}")

    res = e.place_oco_sell(SYMBOL, TEST_QTY, tp, sp, slp)
    if not res:
        print("FAIL: place_oco_sell returned None (see log for API error)")
        return 3

    list_id = res.get("orderListId")
    print(f"OK: OCO placed. orderListId={list_id}")
    print(f"  orders: {[o.get('orderId') for o in res.get('orders', [])]}")

    time.sleep(1.0)

    print("Cancelling OCO...")
    cancel_res = e.cancel_oco(SYMBOL, list_id)
    if not cancel_res:
        print(f"WARN: cancel returned None (orderListId={list_id} may still be open)")
        return 4
    print(f"OK: cancelled. status={cancel_res.get('listOrderStatus')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
