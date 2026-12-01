"""The Telegram Bot HTTP API base and token, for the api app's direct calls.

No dependency on `python-telegram-bot` here -- the contact form's admin ping
is one plain HTTP call, and the bot's full framework would be a heavier
dependency than that needs. Same bot token the `bot` app already uses.
"""

from __future__ import annotations

import os
from collections.abc import Mapping

TELEGRAM_API = "https://api.telegram.org"


def telegram_token(env: Mapping[str, str] | None = None) -> str | None:
    source = env if env is not None else os.environ
    for key in ("TELEGRAM_TOKEN", "TELEGRAM_BOT_TOKEN"):
        value = (source.get(key) or "").strip()
        if value:
            return value
    return None
