import sys
sys.path.insert(0, "/opt/cursorbinance/bot")
import exchange_interface as e
import json

c = e.get_client()
print("TON balance:", c.get_asset_balance(asset="TON"))
print("Free USDT:", e.get_free_balance("USDT"))
print("Open OCO:", e.get_open_oco_orders("TONUSDT"))
st = json.load(open("/opt/cursorbinance/bot/state/TONUSDT.json"))
print("State status:", st.get("status"), "qty:", st.get("quantity"), "oco:", st.get("order_list_id"))
