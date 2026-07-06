"""
Discord webhook notifier with console fallback.
Never raises — always best-effort.
"""
from __future__ import annotations

import json
import logging
from typing import Optional

import requests

from config import DISCORD_WEBHOOK_URL as _CONFIG_WEBHOOK

logger = logging.getLogger(__name__)

DISCORD_WEBHOOK_URL = _CONFIG_WEBHOOK


def _send(content: str, *, level: str = "info") -> bool:
    msg = f"[{level.upper()}] {content}"
    logger.info("NOTIFY %s", msg)
    if not DISCORD_WEBHOOK_URL:
        return False
    try:
        resp = requests.post(
            DISCORD_WEBHOOK_URL,
            data=json.dumps({"content": msg[:1900]}),
            headers={"Content-Type": "application/json"},
            timeout=5,
        )  # noqa
        if resp.status_code >= 300:
            logger.warning("Discord webhook returned %s: %s", resp.status_code, resp.text[:200])
            return False
        return True
    except Exception as exc:
        logger.warning("Discord webhook failed: %s", exc)
        return False


def notify_info(message: str) -> bool:
    return _send(message, level="info")


def notify_warning(message: str) -> bool:
    return _send(message, level="warn")


def notify_error(message: str) -> bool:
    return _send(message, level="error")


def notify_trade(action: str, symbol: str, price: Optional[float], qty: Optional[float], note: str = "") -> bool:
    parts = [f"{action} {symbol}"]
    if price is not None:
        parts.append(f"@ {price:.6f}")
    if qty is not None:
        parts.append(f"qty {qty}")
    if note:
        parts.append(f"— {note}")
    return _send(" ".join(parts), level="trade")
