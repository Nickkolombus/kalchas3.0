"""PI1 (Strategy 6) -- square-rooted attacking pressure over the last 10 minutes.

    PI1 = √ΔSOT·sot_points + √ΔSOFFT·sofft_points
        + √ΔCorners·corner_points + √ΔDA·da_points
    PI1 × game_state, clamped to 0-100

This was the Pressure Index (Δ10′, Strategy 2) until 2026-12-07, when the two
swapped formulas: Δ10′ now reads InPlayScanner's PI 1 (shots × 10 +
possession / 5) and this slot keeps the old square-rooted index alive under
the PI1 name. On 3,989 replayed matches (20 Nov-6 Dec) the two picked goals
equally well at equal alert counts. Comeback's BFbot terms ("PI1 >= 68") read
Δ10′, not this value, because Δ10′ is now IPT's PI 1.

Counting events over a window and square-rooting them gives diminishing
returns, so a team that takes eight shots in ten minutes reads as busier than
one taking four, but not twice as dangerous. Trailing teams' pressure counts a
little more, leading teams' a little less (`game_state_modifier`). There is no
time-of-match multiplier (removed 2026-11-20).

Its alerts are a slot like any other; its value is there for any strategy's
extra conditions (metric "pi1"). Not shown on the public board.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from kalchas_core.match import MatchTimeline, Side, TeamDeltas, WindowClamp, resolve_window
from kalchas_core.weights import WeightSet

STRATEGY_KEY = "pi1"

WINDOW_MINUTES = 10

# A polling gap degrades the reading rather than dropping it.
FALLBACK_LOOKBACK_MINUTES = 15

# Too little play before this minute for a ten-minute reading.
MINIMUM_MINUTE = 5

MIN_VALUE = 0.0
MAX_VALUE = 100.0


@dataclass(frozen=True, slots=True)
class TeamPI1:
    """One team's PI1 and what it is made of."""

    value: float
    shots: int
    possession: float
    raw: float = 0.0
    """Before the score modifier."""
    game_state_modifier: float = 1.0


@dataclass(frozen=True, slots=True)
class PI1Result:
    home: TeamPI1
    away: TeamPI1
    window_start_minute: int
    window_end_minute: int

    def team(self, side: Side) -> TeamPI1:
        return self.home if side is Side.HOME else self.away


def game_state_modifier(team_goals: int, opponent_goals: int) -> float:
    """Pressure while chasing converts more often than pressure while ahead."""
    difference = team_goals - opponent_goals
    if difference == 0:
        return 1.0
    if difference == 1:
        return 0.90
    if difference >= 2:
        return 0.75
    if difference == -1:
        return 1.15
    return 1.10


def raw_pressure(deltas: TeamDeltas, weights: WeightSet) -> float:
    """Square-root-scaled event count, clamped to 0-100.

    Square-rooting is what stops a burst of dangerous attacks -- the noisiest
    input the feed provides -- from dominating the score.
    """
    total = (
        math.sqrt(max(0, deltas.shots_on_target)) * weights.get(STRATEGY_KEY, "sot_points")
        + math.sqrt(max(0, deltas.shots - deltas.shots_on_target))
        * weights.get(STRATEGY_KEY, "sofft_points")
        + math.sqrt(max(0, deltas.corners)) * weights.get(STRATEGY_KEY, "corner_points")
        + math.sqrt(max(0, deltas.dangerous_attacks)) * weights.get(STRATEGY_KEY, "da_points")
    )
    return min(MAX_VALUE, max(MIN_VALUE, total))


def evaluate(
    timeline: MatchTimeline,
    *,
    home_goals: int = 0,
    away_goals: int = 0,
    weights: WeightSet | None = None,
) -> PI1Result | None:
    """Both teams' PI1 over the last ten minutes of the current period.

    None when the match is too young or no window can be resolved, which is
    "no reading" rather than a reading of 0.
    """
    if timeline.current_minute < MINIMUM_MINUTE:
        return None
    window = resolve_window(
        timeline,
        WINDOW_MINUTES,
        clamp=WindowClamp.PERIOD_START,
        fallback_lookback=FALLBACK_LOOKBACK_MINUTES,
        require_full_span=False,
    )
    if window is None:
        return None
    w = weights or WeightSet.defaults()

    def team(side: Side, goals: int, opponent_goals: int) -> TeamPI1:
        deltas = window.deltas(side)
        raw = raw_pressure(deltas, w)
        state = game_state_modifier(goals, opponent_goals)
        # Clamped twice, as before: a maxed-out raw score times a chasing
        # team's 1.15 still lands at 100.
        return TeamPI1(
            value=min(MAX_VALUE, max(MIN_VALUE, raw * state)),
            shots=max(0, int(deltas.shots)),
            possession=float(window.end.team(side).possession),
            raw=raw,
            game_state_modifier=state,
        )

    return PI1Result(
        home=team(Side.HOME, home_goals, away_goals),
        away=team(Side.AWAY, away_goals, home_goals),
        window_start_minute=window.start_minute,
        window_end_minute=window.end_minute,
    )
