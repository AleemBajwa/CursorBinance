"""Pure helpers in exchange_interface.py (no network)."""
import pytest

import exchange_interface as exch


def test_resample_1h_to_daily_builds_enough_bars_for_ema():
    # 60 days of 1h candles (24 per day) -> 60 daily bars
    rows = []
    ts = 1_700_000_000_000
    for day in range(60):
        for hour in range(24):
            price = 100 + day * 0.5 + hour * 0.01
            rows.append([ts, price, price + 1, price - 1, price + 0.5, 10, ts + 3_600_000, 0, 0, 0, 0, 0])
            ts += 3_600_000
    df_1h = exch._klines_to_df(rows)
    daily = exch.resample_1h_to_daily(df_1h)
    assert len(daily) >= 51
    assert list(daily.columns) == ["open", "high", "low", "close", "volume"]


def test_format_qty_step_size():
    assert exch.format_qty(1.23456789, 0.0001) == "1.2345"
    assert exch.format_qty(0.99999, 0.01) == "0.99"
    assert exch.format_qty(10.0, 0.1) == "10.0"


def test_format_price_tick_size():
    assert exch.format_price(1.23456, 0.01) == "1.23"
    assert exch.format_price(1.239, 0.05) == "1.20"
    assert exch.format_price(0.000123, 0.00001) == "0.00012"


def test_average_fill_price():
    order = {"cummulativeQuoteQty": "100", "executedQty": "2"}
    assert exch.average_fill_price(order) == 50.0
    assert exch.average_fill_price({"cummulativeQuoteQty": "1", "executedQty": "0"}) is None


def test_net_filled_quantity_base_commission_subtracted():
    order = {
        "executedQty": "1.0",
        "fills": [
            {"qty": "0.6", "commission": "0.001", "commissionAsset": "BTC"},
            {"qty": "0.4", "commission": "0.0",   "commissionAsset": "BNB"},
        ],
    }
    qty = exch.net_filled_quantity(order, "BTC")
    assert qty == pytest.approx(0.6 - 0.001 + 0.4)


def test_net_filled_quantity_no_fills_uses_executed():
    order = {"executedQty": "0.5", "fills": []}
    assert exch.net_filled_quantity(order, "BTC") == 0.5


# ---------------------------------------------------------------------------
# Regression test for the new Binance OCO endpoint schema.
#
# Binance migrated `create_oco_order` -> POST /api/v3/orderList/oco and the
# new endpoint REQUIRES `aboveType` and `belowType`. Sending the legacy
# `price` / `stopPrice` / `stopLimitPrice` shape now returns:
#       APIError(code=-1102): Mandatory parameter 'aboveType' was not sent
# We caught this in production once. Lock the schema down forever.
# ---------------------------------------------------------------------------
class _FakeClient:
    def __init__(self):
        self.last_kwargs: dict = {}

    def create_oco_order(self, **kwargs):
        self.last_kwargs = kwargs
        return {"orderListId": 123, "orders": [{"orderId": 1}, {"orderId": 2}]}


def test_place_oco_sell_uses_new_above_below_schema(monkeypatch):
    fake = _FakeClient()
    monkeypatch.setattr(exch, "get_client", lambda: fake)
    monkeypatch.setattr(
        exch,
        "get_symbol_filters",
        lambda _sym: {"step_size": 0.001, "tick_size": 0.01},
    )
    monkeypatch.setattr(exch, "fetch_last_price", lambda _sym: 2.40)

    res = exch.place_oco_sell(
        symbol="NEARUSDT",
        quantity=10.0,
        take_profit_price=2.50,
        stop_price=2.37,
        stop_limit_price=2.36,
    )
    assert res is not None
    kw = fake.last_kwargs

    assert kw["symbol"] == "NEARUSDT"
    assert kw["side"] == "SELL"

    assert kw["aboveType"] == "LIMIT_MAKER"
    assert kw["abovePrice"] == "2.50"
    assert kw["belowType"] == "STOP_LOSS"
    assert kw["belowStopPrice"] == "2.37"
    assert "belowPrice" not in kw
    assert "belowTimeInForce" not in kw

    for legacy in ("price", "stopPrice", "stopLimitPrice", "stopLimitTimeInForce", "belowPrice", "belowTimeInForce"):
        assert legacy not in kw, f"legacy OCO field '{legacy}' must not be sent"


def test_get_oco_status_uses_order_list_get(monkeypatch):
    calls: list[dict] = []

    class _FakeClient:
        def _get(self, path, signed, data=None):
            calls.append(data or {})
            return {"listOrderStatus": "ALL_DONE"}

    monkeypatch.setattr(exch, "get_client", lambda: _FakeClient())
    res = exch.get_oco_status("NEARUSDT", 12345)
    assert res is not None
    assert calls[0] == {"symbol": "NEARUSDT", "orderListId": 12345}


def test_adjust_oco_sell_prices_clamps_stop_below_last():
    tp, stop = exch.adjust_oco_sell_prices("BTCUSDT", 100.0, 110.0, 101.0)
    assert tp is not None
    assert stop < 100.0
    assert tp > 100.0
    assert tp > stop


def test_adjust_oco_sell_prices_clamps_stop_above_last():
    tp, stop = exch.adjust_oco_sell_prices("BTCUSDT", 100.0, 110.0, 105.0)
    assert tp is not None
    assert stop < 100.0
