"""Which days a fire also goes to the free channels (free Telegram, free Discord, X).

Mon-Thu GMT: every fire goes out free. Friday to Sunday the free channels stay
quiet; the main channel gets every fire every day.
"""

from __future__ import annotations

from datetime import UTC, datetime

WEEKEND_GMT = {4, 5, 6}  # Friday, Saturday, Sunday


def free_day(now: datetime) -> bool:
    """True on Monday to Thursday, GMT."""
    clock = now.replace(tzinfo=UTC) if now.tzinfo is None else now.astimezone(UTC)
    return clock.weekday() not in WEEKEND_GMT
