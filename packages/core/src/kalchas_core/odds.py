"""Kickoff favourite detection from decimal odds.

Ported from the pure decision in ``utils/odds_analyzer`` /
``utils/odds_formatter._determine_favourite``. Threshold 1.78 matches 2.2.
Storage / API fetching stays in adapters.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

FAVOURITE_ODDS_THRESHOLD = 1.78
# Display-only: board glow / Telegram bold. Not the 1.78 formula favourite.
SHORT_PRICE_THRESHOLD = 1.68


def detect_favourite_side(
    home_odds: float | None,
    away_odds: float | None,
    *,
    threshold: float = FAVOURITE_ODDS_THRESHOLD,
) -> str | None:
    """Return ``'home'``, ``'away'``, or ``None`` from decimal kickoff odds."""
    if home_odds is not None and home_odds < threshold:
        return "home"
    if away_odds is not None and away_odds < threshold:
        return "away"
    return None


def extract_1x2_odds(payload: Any) -> dict[str, float | None] | None:
    """Pull home/draw/away decimals from common API-Football odds shapes.

    Accepts either a list of bookmaker blocks or a list of wrapped responses
    containing ``bookmakers``. First complete home+away pair wins.
    """
    if not payload:
        return None
    blocks = payload if isinstance(payload, list) else [payload]
    for block in blocks:
        if not isinstance(block, dict):
            continue
        bookmakers = block.get("bookmakers")
        if isinstance(bookmakers, list):
            for book in bookmakers:
                odds = _from_bookmaker(book)
                if odds and odds.get("home") is not None and odds.get("away") is not None:
                    return odds
        odds = _from_bookmaker(block)
        if odds and odds.get("home") is not None and odds.get("away") is not None:
            return odds
    return None


def is_short_price(
    odd: float | None,
    *,
    threshold: float = SHORT_PRICE_THRESHOLD,
) -> bool:
    """True when a decimal 1X2 price is strictly under the short-price line."""
    price = _safe_float(odd)
    return price is not None and 1.0 < price < threshold


def kickoff_home_away(odds: Any) -> tuple[float | None, float | None]:
    """Kickoff home/away decimals. Nested ``kickoff`` wins; sides are independent."""
    if not isinstance(odds, dict):
        return None, None
    nested = odds.get("kickoff")
    source = nested if isinstance(nested, dict) else odds
    return _safe_float(source.get("home")), _safe_float(source.get("away"))


LIVE_ODDS_MAX_AGE_SEC = 180
"""A live 1X2 line older than this (about three match minutes) is not used.

The scanner pulls live odds every ~45 s and runs a cycle every ~60 s, so a
healthy line is under two minutes old wherever it is read (alert, board,
preview). Older or unstamped lines are what put 20th-minute prices on
90th-minute alerts.
"""


def live_line_fetched_at(block: Any) -> datetime | None:
    """UTC fetch time stamped on a live 1X2 line, or None when it has none."""
    if not isinstance(block, dict):
        return None
    raw = block.get("fetched_at")
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        stamp = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=UTC)
    return stamp


def fresh_live_line(
    odds: Any,
    *,
    now: datetime | None = None,
    max_age_sec: float = LIVE_ODDS_MAX_AGE_SEC,
) -> dict[str, Any] | None:
    """The record's ``live`` 1X2 block when it is stamped and recent, else None.

    Unstamped lines (written before stamps existed) count as stale: there is
    no way to tell a 20th-minute price from a current one.
    """
    if not isinstance(odds, dict):
        return None
    block = odds.get("live")
    stamp = live_line_fetched_at(block)
    if stamp is None:
        return None
    current = now or datetime.now(UTC)
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    age = (current - stamp).total_seconds()
    # Small negative ages are clock skew between scanner and API hosts.
    if age > max_age_sec or age < -60:
        return None
    return block


def detect_favourite_from_payload(
    payload: Any,
    *,
    threshold: float = FAVOURITE_ODDS_THRESHOLD,
) -> str | None:
    """Extract 1X2 odds then classify the favourite."""
    odds = extract_1x2_odds(payload)
    if not odds:
        return None
    return detect_favourite_side(odds.get("home"), odds.get("away"), threshold=threshold)


def _from_bookmaker(book: Any) -> dict[str, float | None] | None:
    if not isinstance(book, dict):
        return None
    bets = book.get("bets")
    if not isinstance(bets, list):
        return None
    home = draw = away = None
    for bet in bets:
        if not isinstance(bet, dict):
            continue
        name = str(bet.get("name") or "").lower()
        if name not in ("match winner", "1x2", "full time result", "match result"):
            # Still try values that look like Home/Draw/Away
            pass
        values = bet.get("values")
        if not isinstance(values, list):
            continue
        for entry in values:
            if not isinstance(entry, dict):
                continue
            label = str(entry.get("value") or "").strip().lower()
            odd = _safe_float(entry.get("odd"))
            if odd is None:
                continue
            if label in ("home", "1"):
                home = odd
            elif label in ("draw", "x"):
                draw = odd
            elif label in ("away", "2"):
                away = odd
        if home is not None and away is not None:
            return {"home": home, "draw": draw, "away": away}
    if home is not None and away is not None:
        return {"home": home, "draw": draw, "away": away}
    return None


def _safe_float(v: Any) -> float | None:
    try:
        if v is None or v == "":
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def _pair(entry: Any, legs: tuple[str, ...]) -> list[float] | None:
    if not isinstance(entry, dict):
        return None
    values = [_safe_float(entry.get(leg)) for leg in legs]
    if any(value is None or value <= 1.0 for value in values):
        return None
    return [float(value) for value in values]  # type: ignore[arg-type]


def _open_lines(book: Any, goals: int) -> dict[str, list[float]]:
    """x.5 lines still to be decided (line above the goals so far) as [over, under]."""
    out: dict[str, list[float]] = {}
    if not isinstance(book, dict):
        return out
    for key, entry in book.items():
        line = _safe_float(key)
        if line is None or line < goals:
            continue
        prices = _pair(entry, ("over", "under"))
        if prices:
            out[f"{line:.1f}"] = prices
    return out


def minute_prices(
    live_1x2: Any,
    goal_markets: Any,
    *,
    goals: int,
    first_half: bool,
) -> dict[str, Any] | None:
    """Compact live prices for one stored match minute, or None with none fresh.

    Kept beside each minute's stats so in-play stats can be tested against the
    live market for every match, not only at alert moments. Callers pass only
    fresh blocks (see `fresh_live_line`). Shape:
    ``{"t": fetched_at, "x": [home, draw, away], "ft": {"2.5": [over, under]},
    "h1": {...}, "ng": [home, none, away], "bt": [yes, no]}``; ``ng`` is the
    next goal (goal number goals + 1), ``h1`` only during the first half.
    """
    out: dict[str, Any] = {}
    stamp = None
    if isinstance(live_1x2, dict):
        x = _pair(live_1x2, ("home", "draw", "away"))
        if x:
            out["x"] = x
        stamp = live_1x2.get("fetched_at")
    if isinstance(goal_markets, dict):
        stamp = stamp or goal_markets.get("fetched_at")
        ft = _open_lines(goal_markets.get("ft"), goals)
        if ft:
            out["ft"] = ft
        if first_half:
            h1 = _open_lines(goal_markets.get("h1"), goals)
            if h1:
                out["h1"] = h1
        ng = _pair(
            (goal_markets.get("next_goal") or {}).get(str(int(goals) + 1)),
            ("home", "none", "away"),
        )
        if ng:
            out["ng"] = ng
        bt = _pair(goal_markets.get("btts"), ("yes", "no"))
        if bt:
            out["bt"] = bt
    if not out:
        return None
    if stamp:
        out["t"] = str(stamp)
    return out
