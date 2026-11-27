"""PI1 (Strategy 6) -- InPlayScanner-style pressure, per team.

    PI1 = shots in the last 10 minutes × shot_points
        + possession in whole 5% steps × possession_points

With the defaults (10 per shot, 0.2 per possession point) this is the PI 1
that InPlayScanner shows and BFbot rules read. IPT's own definition (its
tooltip, 2026-11-28): "Uses data from the last 10 minutes. Each SOT 10 points,
each SOFFT 10 points, each 5% possession 1 point." So 59% possession is 11
points, not 11.8. Shots are on plus off target; the feed's "Off Target"
already includes blocked shots, so they are not added again. Possession is the
match figure so far.

IPT reads its own feed, which at two BFbot bets counted about one shot more in
the window than ours (Groningen v Willem II 74': ours 62, IPT >= 68), so a
condition copied from BFbot may need a little slack here.

Unlike the Pressure Index (Δ10′) each shot adds the same amount: six shots in
ten minutes read twice as high as three. There is no score or clock modifier.

Its alerts start switched off. Its value is there for any strategy's extra
conditions (metric "PI1"), which is what Comeback uses it for.
"""

from __future__ import annotations

from dataclasses import dataclass

from kalchas_core.match import MatchTimeline, Side, WindowClamp, resolve_window
from kalchas_core.weights import WeightSet

STRATEGY_KEY = "pi1"

WINDOW_MINUTES = 10

# Same reach-back as the Pressure Index: a polling gap degrades the reading
# rather than dropping it.
FALLBACK_LOOKBACK_MINUTES = 15

# Too little play before this minute for a ten-minute reading.
MINIMUM_MINUTE = 5

# IPT counts possession in whole steps of this many percent.
POSSESSION_STEP = 5


@dataclass(frozen=True, slots=True)
class TeamPI1:
    """One team's PI1 and what it is made of."""

    value: float
    shots: int
    possession: float


@dataclass(frozen=True, slots=True)
class PI1Result:
    home: TeamPI1
    away: TeamPI1
    window_start_minute: int
    window_end_minute: int

    def team(self, side: Side) -> TeamPI1:
        return self.home if side is Side.HOME else self.away


def evaluate(timeline: MatchTimeline, *, weights: WeightSet | None = None) -> PI1Result | None:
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
    shot_points = w.get(STRATEGY_KEY, "shot_points")
    possession_points = w.get(STRATEGY_KEY, "possession_points")

    def team(side: Side) -> TeamPI1:
        shots = max(0, int(window.deltas(side).shots))
        possession = float(window.end.team(side).possession)
        steps = int(possession // POSSESSION_STEP)
        return TeamPI1(
            value=shots * shot_points + steps * POSSESSION_STEP * possession_points,
            shots=shots,
            possession=possession,
        )

    return PI1Result(
        home=team(Side.HOME),
        away=team(Side.AWAY),
        window_start_minute=window.start_minute,
        window_end_minute=window.end_minute,
    )
