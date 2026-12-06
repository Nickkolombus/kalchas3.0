"""Pressure Index, Δ10′ (Strategy 2) -- InPlayScanner's PI 1, per team.

    Δ10′ = shots in the last 10 minutes × shot_points
         + possession in whole 5% steps × 5 × possession_points

With the defaults (10 per shot, 0.2 per possession point) this is the PI 1
that InPlayScanner shows and BFbot rules read: "Each SOT 10 points, each SOFFT
10 points, each 5% possession 1 point" (IPT's tooltip, 2026-11-28). So 59%
possession is 11 points, not 11.8. Shots are on plus off target; the feed's
"Off Target" already includes blocked shots, so they are not added again.
Possession is the match figure so far. There is no cap, score or clock
modifier: six shots in ten minutes read twice as high as three.

Swapped in 2026-12-07. On 3,989 replayed matches (20 Nov-6 Dec) this formula
and the old square-rooted one (now Strategy 6, `pi1`) picked goals equally
well at equal alert counts, and slightly better at high volume, so Δ10′ took
the simpler, IPT-matching formula. Comeback's BFbot terms ("PI1 >= 68") read
this value, since it is IPT's PI 1.

IPT reads its own feed, which at two BFbot bets counted about one shot more in
the window than ours, so a rule copied from BFbot may need a little slack.

Alongside the main window, `burst` is the same count over the last three
minutes (shots only).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from kalchas_core.match import (
    ActivityWindow,
    MatchTimeline,
    Side,
    TeamDeltas,
    WindowClamp,
    resolve_window,
)
from kalchas_core.weights import WeightSet

STRATEGY_KEY = "pressure_index"

DEFAULT_WINDOW_MINUTES = 10
DEFAULT_BURST_MINUTES = 3

# When no snapshot falls inside the window, reach back at most this far for the
# nearest one rather than reporting nothing.
FALLBACK_LOOKBACK_MINUTES = 15

# A match is not evaluated before this minute; there is too little history.
MINIMUM_MINUTE = 5

# IPT counts possession in whole steps of this many percent.
POSSESSION_STEP = 5


@dataclass(frozen=True, slots=True)
class TeamPressure:
    """One team's reading, with the window behind it.

    `raw_pressure` equals `pressure` and `game_state_modifier` is 1.0: the
    fields stay for readers of the old square-rooted index.
    """

    pressure: float
    raw_pressure: float
    burst: float
    deltas: TeamDeltas
    game_state_modifier: float


@dataclass(frozen=True, slots=True)
class PressureIndexResult:
    """Both teams' pressure over the same window."""

    home: TeamPressure
    away: TeamPressure
    window_start_minute: int
    window_end_minute: int

    def team(self, side: Side) -> TeamPressure:
        return self.home if side is Side.HOME else self.away

    @property
    def window_minutes(self) -> int:
        """Minutes actually covered, which may be less than the span requested."""
        return self.window_end_minute - self.window_start_minute

    @property
    def total(self) -> float:
        """Combined pressure. This is the value the strategy fires on."""
        return self.home.pressure + self.away.pressure

    @property
    def leader(self) -> Side | None:
        """The team applying more pressure, or None if they are level."""
        if self.home.pressure == self.away.pressure:
            return None
        return Side.HOME if self.home.pressure > self.away.pressure else Side.AWAY


def team_value(shots: int, possession: float, weights: WeightSet) -> float:
    """IPT's PI 1 from a window's shot count and the possession so far."""
    steps = int(max(0.0, float(possession)) // POSSESSION_STEP)
    return max(0, int(shots)) * weights.get(STRATEGY_KEY, "shot_points") + (
        steps * POSSESSION_STEP * weights.get(STRATEGY_KEY, "possession_points")
    )


def _team_pressure(
    window: ActivityWindow,
    burst_window: ActivityWindow | None,
    side: Side,
    *,
    weights: WeightSet,
) -> TeamPressure:
    deltas = window.deltas(side)
    possession = float(window.end.team(side).possession)
    value = team_value(deltas.shots, possession, weights)
    burst = (
        max(0, int(burst_window.deltas(side).shots)) * weights.get(STRATEGY_KEY, "shot_points")
        if burst_window
        else 0.0
    )
    return TeamPressure(
        pressure=value,
        raw_pressure=value,
        burst=burst,
        deltas=deltas,
        game_state_modifier=1.0,
    )


def evaluate(
    timeline: MatchTimeline,
    *,
    home_goals: int = 0,
    away_goals: int = 0,
    weights: WeightSet | None = None,
    window_minutes: int = DEFAULT_WINDOW_MINUTES,
    burst_minutes: int = DEFAULT_BURST_MINUTES,
) -> PressureIndexResult | None:
    """Pressure for both teams over the most recent window.

    `home_goals` / `away_goals` are accepted for callers of the old index and
    ignored: the reading has no score modifier.

    Returns None when the match is too young or no window can be resolved.
    2.2 returned `{'home': 0.0, 'away': 0.0, 'total': 0.0}` in that case, which
    is indistinguishable from a genuine reading of no pressure at all.

    The window clamps to the start of the current period, so a ten-minute
    lookback taken shortly after the interval does not count first-half events
    as current pressure.
    """
    if timeline.current_minute < MINIMUM_MINUTE:
        return None

    window = resolve_window(
        timeline,
        window_minutes,
        clamp=WindowClamp.PERIOD_START,
        fallback_lookback=FALLBACK_LOOKBACK_MINUTES,
        require_full_span=False,
    )
    if window is None:
        return None

    burst_window = resolve_window(
        timeline,
        burst_minutes,
        clamp=WindowClamp.PERIOD_START,
        require_full_span=False,
    )
    w = weights or WeightSet.defaults()

    return PressureIndexResult(
        home=_team_pressure(window, burst_window, Side.HOME, weights=w),
        away=_team_pressure(window, burst_window, Side.AWAY, weights=w),
        window_start_minute=window.start_minute,
        window_end_minute=window.end_minute,
    )


def _side_counts(window: ActivityWindow, attr: str) -> dict[str, int]:
    return {
        "home": max(0, int(getattr(window.end.home, attr) - getattr(window.start.home, attr))),
        "away": max(0, int(getattr(window.end.away, attr) - getattr(window.start.away, attr))),
    }


def last_10min_block(timeline: MatchTimeline) -> dict[str, Any] | None:
    """SOT / SOFFT / DA / corners in the same 10-minute window Δ10 uses.

    Possession is the share at the end of the window, not a 10-minute delta.
    """
    if timeline.current_minute < MINIMUM_MINUTE:
        return None

    window = resolve_window(
        timeline,
        DEFAULT_WINDOW_MINUTES,
        clamp=WindowClamp.PERIOD_START,
        fallback_lookback=FALLBACK_LOOKBACK_MINUTES,
        require_full_span=False,
    )
    if window is None:
        return None
    return {
        "start": window.start_minute,
        "end": window.end_minute,
        "sot": _side_counts(window, "shots_on_target"),
        "sofft": _side_counts(window, "shots_off_target"),
        "da": _side_counts(window, "dangerous_attacks"),
        "corners": _side_counts(window, "corners"),
        "possession": {
            "home": int(window.end.home.possession),
            "away": int(window.end.away.possession),
        },
    }
