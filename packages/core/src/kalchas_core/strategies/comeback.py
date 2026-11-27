"""Comeback ↺ (Strategy 8) -- the kickoff favourite is one goal down.

The lay-the-leader idea from the user's BFbot strategy: a short-priced
favourite trailing by a single goal, dominating, with the leader still priced
low enough to lay. It settles on the result, not on a goal: it lands when the
favourite avoids defeat (a draw or better at full time), which is when a lay
of the leader wins.

The native gate is only the situation: the kickoff favourite, priced at or
under `max_favourite_odds`, exactly one goal behind. Everything about how the
favourite is playing (shots, dangerous attacks, possession, PI1), its own price
cap and the leader's live price are extra conditions, editable in the admin
like any strategy's. The user runs two BFbot rules, one for a home favourite
and one for an away favourite, with different filters; each condition row is
marked for the side it belongs to (`applies_to`), so one strategy mirrors both.

The value is the favourite's chance to avoid defeat from here, in %, from the
kickoff prices, the clock and the score (`kalchas_core.chance`). The fire
threshold is a minimum on it; 0 fires on the situation alone.

Backtest before it was built (19-26 Nov 2026, 2,388 finished matches): the
dominance filters did not beat the price, and the full BFbot rule fired 6 times
(1 won); Borac Banja Luka 2-3 Atalanta on 26 Nov was a 7th, and won. It is
kept to collect real results, with its alerts off the channels.
"""

from __future__ import annotations

from dataclasses import dataclass

from kalchas_core.chance import avoid_defeat_chance
from kalchas_core.match import Side
from kalchas_core.weights import WeightSet

STRATEGY_KEY = "comeback"

DEFICIT = 1
"""Goals behind. Exactly one: 1-0, 2-1, 3-2 and so on."""


@dataclass(frozen=True, slots=True)
class ComebackResult:
    favourite: Side | None
    """The kickoff favourite under the price cap, or None."""
    triggering_team: Side | None
    """The favourite when it is exactly one goal down, else None."""
    chance: float | None
    """The favourite's chance to avoid defeat, 0-100. None without prices."""

    @property
    def trigger_value(self) -> float:
        return float(self.chance or 0.0)

    def team_value(self, side: Side) -> float:
        """Board cell: the chance on the favourite's side, 0 on the other."""
        if side is not self.favourite or self.chance is None:
            return 0.0
        return float(self.chance)


def favourite_under(
    home_odds: float | None, away_odds: float | None, max_odds: float
) -> Side | None:
    """The side priced lower at kickoff, if its price is at most `max_odds`."""
    if home_odds is None or away_odds is None or home_odds == away_odds:
        return None
    side, price = (Side.HOME, home_odds) if home_odds < away_odds else (Side.AWAY, away_odds)
    return side if price <= max_odds else None


def evaluate(
    *,
    minute: int,
    home_goals: int,
    away_goals: int,
    home_odds: float | None,
    draw_odds: float | None,
    away_odds: float | None,
    first_half: bool | None = None,
    weights: WeightSet | None = None,
) -> ComebackResult:
    w = weights or WeightSet.defaults()
    favourite = favourite_under(home_odds, away_odds, w.get(STRATEGY_KEY, "max_favourite_odds"))
    if favourite is None:
        return ComebackResult(favourite=None, triggering_team=None, chance=None)
    raw = avoid_defeat_chance(
        favourite,
        minute=minute,
        home_goals=home_goals,
        away_goals=away_goals,
        home_odds=home_odds,
        draw_odds=draw_odds,
        away_odds=away_odds,
        first_half=first_half,
    )
    chance = None if raw is None else round(raw * 100.0, 1)
    own, other = (home_goals, away_goals) if favourite is Side.HOME else (away_goals, home_goals)
    behind = int(other) - int(own) == DEFICIT
    return ComebackResult(
        favourite=favourite,
        triggering_team=favourite if behind and chance is not None else None,
        chance=chance,
    )
