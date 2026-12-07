"""1H goal (Strategy 9) -- a goal before half-time, from the first-half records.

The board's "1H goal 80%" tag as a strategy, so its matches can go to BFbot's
tips feed and be graded like any alert. The chance is the watchlist's
(`kalchas_core.watchlist.first_half`): both teams' recent first halves, the
league's and their past meetings, weighted by how well each predicted past
results. Matches at 80% or more (about 10 a day) had one 82% of the time. The
board's pill has its own threshold (`strategy_rules.board_min_pct`).

It fires once, early in the first half while it is still 0-0, when the chance
reaches the fire threshold (in %). The scanner reads matches from 5', so that
is the earliest. The threshold is on the board's figure (the whole half, as at
kickoff); the alert also records `chance_left`, the chance of a goal in the
minutes still to play at the same rate, which is what a price taken then is
up against (82% at kickoff is about 78% at 5'). The latest minute is the
rule's "1st half: don't fire after". It is a match bet, not a team's: the alert
has no team, and any goal before half-time lands it. In the tips feed a first-half alert at 0-0
is FIRST_HALF_GOALS_05, Over 0.5 Goals, BACK.

There is no live input: the records are fixed at kick-off.
Whether it pays depends on the first-half Over 0.5 price BFbot gets, which the
alert payload records when it fires.
"""

from __future__ import annotations

from dataclasses import dataclass

STRATEGY_KEY = "fh_goal"

HALF_TIME_MINUTE = 45


@dataclass(frozen=True, slots=True)
class FirstHalfGoalResult:
    chance: float | None
    """Chance of a goal before half-time, 0-100. None without the price."""
    open: bool
    """First half and still 0-0: the bet is still there to make."""
    chance_left: float | None = None
    """Chance of a goal in the rest of the half, 0-100, at the same rate."""

    @property
    def value(self) -> float:
        return float(self.chance or 0.0)


def evaluate(
    *,
    minute: int,
    home_goals: int,
    away_goals: int,
    chance: float | None,
    first_half: bool | None = None,
) -> FirstHalfGoalResult:
    """`chance` is 0-1, as the watchlist stores it."""
    in_first_half = minute <= HALF_TIME_MINUTE if first_half is None else bool(first_half)
    goalless = int(home_goals) == 0 and int(away_goals) == 0
    if chance is None:
        return FirstHalfGoalResult(chance=None, open=in_first_half and goalless)
    p = min(max(float(chance), 0.0), 0.999999)
    share = (HALF_TIME_MINUTE - min(max(int(minute), 0), HALF_TIME_MINUTE)) / HALF_TIME_MINUTE
    left = 1.0 - (1.0 - p) ** share
    return FirstHalfGoalResult(
        chance=round(p * 100.0, 1),
        open=in_first_half and goalless,
        chance_left=round(left * 100.0, 1),
    )
