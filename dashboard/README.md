# CursorBinance Dashboard (read-only)

Mobile-friendly Next.js UI. Polls `bot/status.json` via `/api/status`.

## Run locally (while bot runs on same PC)

```powershell
cd d:\CursorBinance\dashboard
npm install
npm run dev
```

Open **http://localhost:3000** on phone (same Wi‑Fi) or laptop.

## Env (optional)

| Variable | Default |
|----------|---------|
| `STATUS_FILE` | `../bot/status.json` |

On Oracle, set `STATUS_FILE=/opt/cursorbinance/bot/status.json`.

## Note

Dashboard is **view only**. Stopping this app does not stop the bot.
