# Oracle deployment — handhold guide

Deploy **testnet first** (recommended). Your laptop can sleep; the bot keeps running on Oracle.

---

## Part 1 — Create Oracle account (you, ~10 min)

1. Open **[https://www.oracle.com/cloud/free/](https://www.oracle.com/cloud/free/)**
2. Click **Start for free** → sign up (email + password).
3. Choose **Home Region** carefully (cannot change later).
   - Pakistan: pick **UAE East (Dubai)** or **India West (Mumbai)** for lower latency.
4. Complete verification (card may be required; Always Free stays $0 if you only use free resources).

---

## Part 2 — Create the VM (you, ~15 min)

### Step 2.1 — Open Compute

1. Log in to **[Oracle Cloud Console](https://cloud.oracle.com/)**
2. Top-left **☰** menu → **Compute** → **Instances**
3. Make sure the correct **Compartment** is selected (root is fine).

### Step 2.2 — Create instance

Click **Create instance** and set:

| Field | What to choose |
|-------|----------------|
| **Name** | `cursorbinance-bot` |
| **Placement** | Default is fine |
| **Image** | **Ubuntu 22.04** or **24.04** (Canonical, aarch64 if using ARM) |
| **Shape** | Click **Change shape** → **Ampere** → **VM.Standard.A1.Flex** → **1 OCPU, 6 GB RAM** (Always Free) |
| **Networking** | Leave default VCN |
| **Public IP** | **Assign a public IPv4 address** ✓ (important) |
| **SSH keys** | **Generate a key pair for me** → **Save private key** → save as `oracle-bot.key` on your PC |

Click **Create**.

Wait until **State = Running** (green). Copy the **Public IP address** (e.g. `132.145.x.x`).

### Step 2.3 — Open port 22 (SSH)

1. On the instance page, click the **Subnet** link (under Instance details → Networking).
2. Click the **Security List** for that subnet.
3. **Add Ingress Rules**:
   - Source: `0.0.0.0/0` (or your home IP only, more secure)
   - IP Protocol: **TCP**
   - Destination port: **22**
4. Save.

(Optional, for dashboard later) Add another rule: TCP port **3000** from your IP only.

---

## Part 3 — Test SSH from your laptop (you, ~2 min)

Open **PowerShell**:

```powershell
# Go to folder where you saved oracle-bot.key
cd $env:USERPROFILE\Downloads

# Fix permissions (first time only — ignore errors on Windows)
icacls oracle-bot.key /inheritance:r
icacls oracle-bot.key /grant:r "$($env:USERNAME):(R)"

# Connect (replace IP)
ssh -i oracle-bot.key ubuntu@YOUR_PUBLIC_IP
```

First time it asks `Are you sure you want to continue connecting?` → type **yes**.

You should see a Ubuntu prompt like `ubuntu@cursorbinance-bot:~$`.

Type `exit` to disconnect.

**Reply in chat with only:** `SSH works` and your **public IP** (IP is not secret).

---

## Part 4 — Copy project to Oracle (you, ~5 min)

From PowerShell on your PC:

```powershell
cd d:\CursorBinance

# Create folder on VM
ssh -i $env:USERPROFILE\Downloads\oracle-bot.key ubuntu@YOUR_PUBLIC_IP "sudo mkdir -p /opt/cursorbinance && sudo chown ubuntu:ubuntu /opt/cursorbinance"

# Copy bot + dashboard (excludes node_modules, .venv, logs)
scp -i $env:USERPROFILE\Downloads\oracle-bot.key -r bot dashboard PROJECT_SPEC.md ubuntu@YOUR_PUBLIC_IP:/opt/cursorbinance/
```

Adjust the path to `oracle-bot.key` if you saved it elsewhere.

---

## Part 5 — Install on VM (you, ~10 min)

SSH in:

```powershell
ssh -i $env:USERPROFILE\Downloads\oracle-bot.key ubuntu@YOUR_PUBLIC_IP
```

On the VM:

```bash
cd /opt/cursorbinance
chmod +x bot/deploy/install_on_vm.sh
./bot/deploy/install_on_vm.sh
```

The script will ask for:

- Binance **testnet** API key + secret
- Discord webhook URL (paste or Enter to skip)
- `USE_TESTNET=true` (press Enter for default)

Then it installs Python deps, enables the **systemd** service, and starts the bot.

Check:

```bash
sudo systemctl status cursorbinance
tail -f /opt/cursorbinance/bot/logs/bot.log
```

Press `Ctrl+C` to stop watching logs. Type `exit` to close SSH.

**Your laptop can now shut down.** The bot runs on Oracle.

---

## Part 6 — Useful commands (on VM via SSH)

| Command | Purpose |
|---------|---------|
| `sudo systemctl status cursorbinance` | Is bot running? |
| `sudo systemctl restart cursorbinance` | Restart bot |
| `sudo systemctl stop cursorbinance` | Stop bot |
| `tail -50 /opt/cursorbinance/bot/logs/bot.log` | Recent logs |
| `cat /opt/cursorbinance/bot/status.json` | Dashboard data |

---

## Part 7 — Dashboard on Oracle (optional)

After bot runs, on VM:

```bash
cd /opt/cursorbinance/dashboard
npm install
npm run build
# optional: run with systemd dashboard service (see install script output)
```

Or view logs/Discord only and skip dashboard on server for now.

---

## When things go wrong

| Problem | Fix |
|---------|-----|
| SSH timeout | Check security list port 22; check VM is Running |
| `Permission denied (publickey)` | Wrong key file or wrong user (`ubuntu`) |
| Bot not starting | `journalctl -u cursorbinance -n 50` on VM |
| No trades | Testnet + BTC below 50d EMA is normal; check logs |

---

## After testnet is stable (later)

1. Change `.env` on VM: `USE_TESTNET=false` + **live** API keys (trade on, withdraw off).
2. `sudo systemctl restart cursorbinance`
3. Start with small live amount per PROJECT_SPEC.md.

Do **not** skip testnet unless you accept real loss risk.
