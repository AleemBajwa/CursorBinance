"""Make `bot/` importable when running pytest from the bot folder or project root."""
import os
import sys
from pathlib import Path

os.environ["DISCORD_WEBHOOK_URL"] = ""
os.environ.setdefault("USE_TESTNET", "true")

BOT_DIR = Path(__file__).resolve().parent.parent
if str(BOT_DIR) not in sys.path:
    sys.path.insert(0, str(BOT_DIR))

import notifications  # noqa: E402

notifications.DISCORD_WEBHOOK_URL = ""
