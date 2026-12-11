"""Sweet spot for the live board filter and the alert flag.

A match is in the sweet spot when the live price for one more goal is at least
``min_next_goal_price``: Over (goals so far + 0.5) by half-time in the first
half, to full time in the second. The price is taken without the bookmaker's
margin (from the Over and Under prices together), so it reads like an exchange
price; with only the Over price it is used as it is. With no fresh price (the
feed misses about a fifth of matches) the clock windows decide.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

DEFAULT_HT1_START = 28
DEFAULT_HT1_END = 44
DEFAULT_HT2_START = 72
DEFAULT_HT2_END = 88
MINUTE_BOUNDS = (0, 130)
DEFAULT_MIN_NEXT_GOAL_PRICE = 1.84
MAX_NEXT_GOAL_PRICE = 20.0


@dataclass(frozen=True, slots=True)
class SweetSpotWindows:
    ht1_start: int = DEFAULT_HT1_START
    ht1_end: int = DEFAULT_HT1_END
    ht2_start: int = DEFAULT_HT2_START
    ht2_end: int = DEFAULT_HT2_END
    include_injury_time: bool = False
    min_next_goal_price: float = DEFAULT_MIN_NEXT_GOAL_PRICE
    """0 turns the price rule off (clock windows only)."""

    @classmethod
    def from_mapping(cls, raw: dict[str, Any] | None = None) -> SweetSpotWindows:
        data = raw or {}
        return normalize_windows(
            ht1_start=data.get("ht1_start", DEFAULT_HT1_START),
            ht1_end=data.get("ht1_end", DEFAULT_HT1_END),
            ht2_start=data.get("ht2_start", DEFAULT_HT2_START),
            ht2_end=data.get("ht2_end", DEFAULT_HT2_END),
            include_injury_time=bool(data.get("include_injury_time", False)),
            min_next_goal_price=data.get("min_next_goal_price", DEFAULT_MIN_NEXT_GOAL_PRICE),
        )

    def as_dict(self) -> dict[str, int | bool | float]:
        return {
            "ht1_start": self.ht1_start,
            "ht1_end": self.ht1_end,
            "ht2_start": self.ht2_start,
            "ht2_end": self.ht2_end,
            "include_injury_time": self.include_injury_time,
            "min_next_goal_price": self.min_next_goal_price,
        }


def _clamp_minute(value: Any, default: int) -> int:
    try:
        minute = int(value)
    except (TypeError, ValueError):
        minute = default
    return max(MINUTE_BOUNDS[0], min(MINUTE_BOUNDS[1], minute))


def clamp_min_price(value: Any) -> float:
    """0 (price rule off) or a decimal price between 1.01 and 20."""
    try:
        price = float(value)
    except (TypeError, ValueError):
        return DEFAULT_MIN_NEXT_GOAL_PRICE
    if price != price or price <= 1.0:  # NaN, or off
        return 0.0
    return round(min(MAX_NEXT_GOAL_PRICE, price), 2)


def normalize_windows(
    *,
    ht1_start: Any,
    ht1_end: Any,
    ht2_start: Any,
    ht2_end: Any,
    include_injury_time: bool,
    min_next_goal_price: Any = DEFAULT_MIN_NEXT_GOAL_PRICE,
) -> SweetSpotWindows:
    first = sorted(
        (
            _clamp_minute(ht1_start, DEFAULT_HT1_START),
            _clamp_minute(ht1_end, DEFAULT_HT1_END),
        )
    )
    second = sorted(
        (
            _clamp_minute(ht2_start, DEFAULT_HT2_START),
            _clamp_minute(ht2_end, DEFAULT_HT2_END),
        )
    )
    return SweetSpotWindows(
        ht1_start=first[0],
        ht1_end=first[1],
        ht2_start=second[0],
        ht2_end=second[1],
        include_injury_time=bool(include_injury_time),
        min_next_goal_price=clamp_min_price(min_next_goal_price),
    )


def _price(raw: Any) -> float | None:
    try:
        price = float(raw)
    except (TypeError, ValueError):
        return None
    return price if price > 1.0 else None


def _line_prices(entry: Any) -> tuple[float | None, float | None]:
    """(over, under) from a line entry: ``{"over": x, "under": y}`` (alert
    payloads) or ``[over, under]`` (stored minute prices)."""
    if isinstance(entry, Mapping):
        return _price(entry.get("over")), _price(entry.get("under"))
    if isinstance(entry, (list, tuple)):
        over = _price(entry[0]) if len(entry) > 0 else None
        under = _price(entry[1]) if len(entry) > 1 else None
        return over, under
    return None, None


def _next_goal_line(
    odds: Any, *, goals: int, first_half: bool
) -> tuple[float | None, float | None]:
    if not isinstance(odds, Mapping):
        return None, None
    book = odds.get("h1" if first_half else "ft")
    if not isinstance(book, Mapping):
        return None, None
    return _line_prices(book.get(f"{int(goals) + 0.5:.1f}"))


def next_goal_price(odds: Any, *, goals: int, first_half: bool) -> float | None:
    """Bookmaker price of one more goal: Over (goals so far + 0.5) by half-time
    in the first half (``h1`` book), to full time otherwise (``ft`` book).

    Reads both an alert's ``live_goal_odds`` and a stored minute's ``prices``.
    This is the price a bet is struck at (tips use it).
    """
    return _next_goal_line(odds, goals=goals, first_half=first_half)[0]


def fair_price(over: float | None, under: float | None) -> float | None:
    """Over price with the bookmaker's margin taken out, from both sides of
    the line; the Over price as it is when the Under is missing."""
    if over is None:
        return None
    if under is None:
        return over
    p_over = 1.0 / over
    return round((p_over + 1.0 / under) / p_over, 3)


def fair_next_goal_price(odds: Any, *, goals: int, first_half: bool) -> float | None:
    """`next_goal_price` without the bookmaker's margin: what the sweet spot
    compares, since it reads like an exchange price (1.83 / 1.83 on the feed
    is 2.00 here, the exchange had 2.12)."""
    over, under = _next_goal_line(odds, goals=goals, first_half=first_half)
    return fair_price(over, under)


def _display_token(minute_display: str | None) -> str:
    return (minute_display or "").replace("′", "'").replace(" ", "").rstrip("'")


def is_first_half_injury(
    minute: int,
    status_short: str | None = None,
    minute_display: str | None = None,
) -> bool:
    token = _display_token(minute_display)
    if token.startswith("45+"):
        return True
    return (status_short or "").upper() == "1H" and minute > 45


def is_second_half_injury(
    minute: int,
    status_short: str | None = None,
    minute_display: str | None = None,
) -> bool:
    token = _display_token(minute_display)
    if token.startswith("90+"):
        return True
    return (status_short or "").upper() == "2H" and minute > 90


def in_sweet_spot(
    minute: int,
    *,
    status_short: str | None = None,
    minute_display: str | None = None,
    windows: SweetSpotWindows | None = None,
    next_goal_price: float | None = None,
) -> bool:
    """True when one more goal pays at least the minimum price, or, with no
    price (or the price rule off), when the clock sits in a half window.

    Injury time (45+x / 90+x) is out unless ``include_injury_time`` is on,
    whatever the price. Extra time is never a sweet-spot minute.
    """
    settings = windows or SweetSpotWindows()
    if (status_short or "").upper() == "ET":
        return False
    first_injury = is_first_half_injury(minute, status_short, minute_display)
    second_injury = is_second_half_injury(minute, status_short, minute_display)
    if (first_injury or second_injury) and not settings.include_injury_time:
        return False
    if settings.min_next_goal_price > 1.0 and next_goal_price is not None:
        return float(next_goal_price) >= settings.min_next_goal_price
    if first_injury or second_injury:
        return True
    return (settings.ht1_start <= minute <= settings.ht1_end) or (
        settings.ht2_start <= minute <= settings.ht2_end
    )
