"""Chance of a goal before half-time, from history: the two teams' recent
first halves, their league's, and their past meetings.

    team   = mean of the two sides' share of recent games with a goal before
             half-time, each pulled `TEAM_PRIOR_GAMES` games towards the league
    league = the league's share of games with a goal before half-time
    h2h    = (meetings with one + 1) / (meetings + 2), from `H2H_MIN` meetings
    chance = 1 / (1 + exp(-(B0 + B_TEAM x logit(team) + B_LEAGUE x logit(league)
                            + B_H2H x logit(h2h) + B_HAS_H2H)))   (h2h terms only
                                                                with meetings)

Fitted on 10,112 finished watchlist matches (2 Nov-7 Dec 2026), each frozen
at kick-off. Fitted on 2-23 Nov and tested on 24 Nov-7 Dec, the figure held:
80-85% landed 85.6% (139 matches), 75-80% 75.1% (687), 70-75% 72.2%. Over the
whole set: 80% and up is about 10 matches a day and landed 82%; 75% and up
about 61 a day, landed 77%. The league's rate carries the most weight, the
meetings next, the two teams' own records least.

Until 2026-12-07 the chance came from the kick-off Over 2.5 price, which ranks
matches a little better (AUC 0.59 against 0.57); the owner chose history.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any, Final

B0: Final = 0.1871
B_TEAM: Final = 0.1404
B_LEAGUE: Final = 0.6424
B_H2H: Final = 0.2556
B_HAS_H2H: Final = -0.1725

TEAM_PRIOR_GAMES: Final = 5
H2H_MIN: Final = 3
"""Fewer meetings with a known half-time score and they are left out."""

DEFAULT_BOARD_MIN: Final = 0.80
"""The live board marks matches at or above this when Strategy 9's "show on
the board from" setting is blank."""

Record = tuple[int, int]
"""(games with a goal before half-time, games with a known half-time score)."""


def _logit(p: float) -> float:
    p = min(max(p, 1e-4), 1 - 1e-4)
    return math.log(p / (1 - p))


def _record(value: Any) -> Record | None:
    try:
        count, n = int(value[0]), int(value[1])
    except (TypeError, ValueError, IndexError, KeyError):
        return None
    return (count, n) if n > 0 and 0 <= count <= n else None


def history_chance(home: Record, away: Record, league: float, h2h: Record | None) -> float | None:
    """0-1 chance of a goal before half-time, or None without both teams' records."""
    if not 0 < league < 1 or home[1] <= 0 or away[1] <= 0:
        return None
    k = TEAM_PRIOR_GAMES
    team = ((home[0] + k * league) / (home[1] + k) + (away[0] + k * league) / (away[1] + k)) / 2
    z = B0 + B_TEAM * _logit(team) + B_LEAGUE * _logit(league)
    if h2h is not None and h2h[1] >= H2H_MIN:
        z += B_H2H * _logit((h2h[0] + 1) / (h2h[1] + 2)) + B_HAS_H2H
    return 1.0 / (1.0 + math.exp(-z))


def meetings_record(flags: Sequence[bool | None]) -> Record | None:
    """Past meetings' first halves (True: a goal before half-time; None: not
    known) as a record, or None below `H2H_MIN` known ones."""
    known = [bool(f) for f in flags if f is not None]
    return (sum(known), len(known)) if len(known) >= H2H_MIN else None


def first_half_mark(
    home: Record, away: Record, league: float, h2h: Record | None
) -> dict[str, Any] | None:
    """What the board, the match page and Strategy 9 read: the chance and the
    records it came from."""
    h2h = h2h if h2h is not None and h2h[1] >= H2H_MIN else None
    chance = history_chance(home, away, league, h2h)
    if chance is None:
        return None
    return {
        "chance": round(chance, 3),
        "home": list(home),
        "away": list(away),
        "league_pct": round(league * 100),
        "h2h": list(h2h) if h2h else None,
    }


def mark_from_research(research: Mapping[str, Any]) -> dict[str, Any] | None:
    """The page's stored mark; pages built before it existed get one from
    their pattern table (the teams' and league's records, no meetings)."""
    stored = research.get("first_half")
    if isinstance(stored, Mapping) and "home" in stored:
        return dict(stored)
    row = next(
        (r for r in research.get("pattern_table") or [] if r.get("key") == "first_half_goal"),
        None,
    )
    if not row:
        return None
    home = _record(((row.get("home") or {}).get("count"), (row.get("home") or {}).get("n")))
    away = _record(((row.get("away") or {}).get("count"), (row.get("away") or {}).get("n")))
    league = float(row.get("league_pct") or 0) / 100
    if home is None or away is None:
        return None
    return first_half_mark(home, away, league, None)
