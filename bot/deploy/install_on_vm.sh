#!/usr/bin/env bash
# Run on Oracle Ubuntu VM as user ubuntu (after code is in /opt/cursorbinance).
set -euo pipefail

ROOT="/opt/cursorbinance"
BOT="$ROOT/bot"
DASH="$ROOT/dashboard"

echo "=== CursorBinance VM install ==="

if [[ ! -f "$BOT/bot.py" ]]; then
  echo "ERROR: $BOT/bot.py not found. Copy project to /opt/cursorbinance first."
  exit 1
fi

sudo apt-get update -qq
sudo apt-get install -y -qq python3 python3-pip python3-venv git curl

# --- .env (interactive, secrets stay on VM) ---
if [[ ! -f "$BOT/.env" ]]; then
  echo ""
  echo "Enter Binance API credentials (testnet recommended first):"
  read -r -p "BINANCE_API_KEY: " API_KEY
  read -r -s -p "BINANCE_SECRET_KEY: " API_SECRET
  echo ""
  read -r -p "DISCORD_WEBHOOK_URL (optional, Enter to skip): " DISCORD
  read -r -p "USE_TESTNET [true]: " TESTNET
  TESTNET="${TESTNET:-true}"

  cat > "$BOT/.env" <<EOF
BINANCE_API_KEY=${API_KEY}
BINANCE_SECRET_KEY=${API_SECRET}
USE_TESTNET=${TESTNET}
DISCORD_WEBHOOK_URL=${DISCORD}
EOF
  chmod 600 "$BOT/.env"
  echo "Wrote $BOT/.env"
else
  echo "Using existing $BOT/.env"
fi

# --- Python venv ---
python3 -m venv "$BOT/.venv"
"$BOT/.venv/bin/pip" install -q --upgrade pip
"$BOT/.venv/bin/pip" install -q -r "$BOT/requirements.txt"

mkdir -p "$BOT/logs" "$BOT/state"

# --- systemd bot service ---
sudo cp "$BOT/deploy/systemd/cursorbinance.service" /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable cursorbinance
sudo systemctl restart cursorbinance

sleep 2
if sudo systemctl is-active --quiet cursorbinance; then
  echo "OK: cursorbinance service is active"
else
  echo "WARN: service not active. Check: sudo journalctl -u cursorbinance -n 40"
fi

# --- Optional: Node for dashboard ---
if [[ -d "$DASH/package.json" ]]; then
  if ! command -v node >/dev/null 2>&1; then
    curl -fsSL https://deb.nodesource.com/setup_20.x | sudo -E bash -
    sudo apt-get install -y -qq nodejs
  fi
  echo ""
  read -r -p "Install dashboard service too? [y/N]: " INSTALL_DASH
  if [[ "${INSTALL_DASH,,}" == "y" ]]; then
  (
    cd "$DASH"
    npm install --silent
    npm run build
  )
  sudo tee /etc/systemd/system/cursorbinance-dashboard.service >/dev/null <<'UNIT'
[Unit]
Description=CursorBinance Dashboard
After=network-online.target cursorbinance.service

[Service]
Type=simple
User=ubuntu
WorkingDirectory=/opt/cursorbinance/dashboard
Environment=STATUS_FILE=/opt/cursorbinance/bot/status.json
Environment=PORT=3000
Environment=HOSTNAME=0.0.0.0
ExecStart=/usr/bin/npm run start -- -p 3000 -H 0.0.0.0
Restart=on-failure
RestartSec=10

[Install]
WantedBy=multi-user.target
UNIT
  sudo systemctl daemon-reload
  sudo systemctl enable cursorbinance-dashboard
  sudo systemctl restart cursorbinance-dashboard
  echo "Dashboard: http://YOUR_VM_IP:3000 (open port 3000 in Oracle security list)"
  fi
fi

echo ""
echo "=== Done ==="
echo "Logs:  tail -f $BOT/logs/bot.log"
echo "Status: sudo systemctl status cursorbinance"
