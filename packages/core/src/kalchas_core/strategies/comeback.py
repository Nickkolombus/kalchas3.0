"""Comeback ↺ (Strategy 8) -- the kickoff favourite is one goal down.

The lay-the-leader idea from the user's BFbot strategy: a short-priced
favourite trailing by a single goal, dominating, with the leader still priced
low enough to lay. It settles on the result, not on a goal: it lands when the
favourite avoids defeat (a draw or better at full time), which is when a lay
of the leader wins.

The user runs two BFbot rules, "Home comeback (LAY AWAY)" for a home favourite
and "Away to comeback (LAY HOME)" for an away favourite, with different
filters. Comeback holds both as its own settings, one set per side
(`home_*` and `away_*` in the weights registry): the favourite's kickoff price
cap, the leader's live price, shots on target, dangerous attacks, possession
and PI1, each against a fixed value or the leader's figure plus a margin. Every
term but the kickoff cap has an on/off switch. Only the trailing favourite's
side is checked, and it fires when all of that side's switched-on terms pass.

The value is the favourite's chance to avoid defeat from here, in %, from the
kickoff prices, the clock and the score (`kalchas_core.chance`). The fire
threshold is a minimum on it; 0 fires on the terms alone.

Backtest before it was built (19-26 Nov 2026, 2,388 finished matches): the
dominance filters did not beat the price, and the full BFbot rule fired 6 times
(1 won); Borac Banja Luka 2-3 Atalanta on 26 Nov was a 7th, and won. It is
kept to collect real results, with its alerts off the channels.
"""

from __future__ import annotations

import operator
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from kalchas_core.chance import avoid_defeat_chance
from kalchas_core.match import Side
from kalchas_core.weights import WeightSet

STRATEGY_KEY = "comeback"

DEFICIT = 1
"""Goals behind. Exactly one: 1-0, 2-1, 3-2 and so on."""

Figures = Mapping[str, float | None]
"""One team's figures: kickoff_odds, live_odds, shots_on_target,
dangerous_attacks, possession, pi1. A missing or None figure fails its term."""


@dataclass(frozen=True, slots=True)
class _Term:
    key: str
    """Setting suffix: `home_<key>` / `away_<key>`."""
    stat: str
    op: str
    whose: str
    """'own' (the favourite's figure against a value), 'leader' (the leader's
    figure against a value), or 'margin' (the favourite's figure against the
    leader's plus the setting)."""


TERMS: tuple[_Term, ...] = (
    _Term("max_kickoff", "kickoff_odds", "<=", "own"),
    _Term("max_leader_live", "live_odds", "<=", "leader"),
    _Term("min_sot", "shots_on_target", ">=", "own"),
    _Term("sot_margin", "shots_on_target", ">=", "margin"),
    _Term("da_margin", "dangerous_attacks", ">", "margin"),
    _Term("min_possession", "possession", ">=", "own"),
    _Term("possession_margin", "possession", ">", "margin"),
    _Term("min_pi1", "pi1", ">=", "own"),
    _Term("pi1_margin", "pi1", ">", "margin"),
)

_OPS: dict[str, Callable[[float, float], bool]] = {
    "<=": operator.le,
    ">=": operator.ge,
    ">": operator.gt,
}

LABELS: dict[str, str] = {
    "max_kickoff": "Kickoff price",
    "max_leader_live": "Leader's live price",
    "min_sot": "Shots on target",
    "sot_margin": "Shots on target vs leader",
    "da_margin": "Dangerous attacks vs leader",
    "min_possession": "Possession",
    "possession_margin": "Possession vs leader",
    "min_pi1": "PI1",
    "pi1_margin": "PI1 vs leader",
}


@dataclass(frozen=True, slots=True)
class TermCheck:
    """One switched-on term, as read for the favourite's side."""

    key: str
    label: str
    passed: bool
    value: float | None
    """The figure tested: the favourite's, or the leader's for its live price."""
    need: str
    """What it had to meet, e.g. '<= 1.78' or '> 41 + 8'."""

    def as_dict(self) -> dict[str, object]:
        return {
            "key": self.key,
            "label": self.label,
            "passed": self.passed,
            "value": self.value,
            "need": self.need,
        }


@dataclass(frozen=True, slots=True)
class ComebackResult:
    favourite: Side | None
    """The side priced shorter at kickoff, or None (no prices, or level)."""
    triggering_team: Side | None
    """The favourite when it is exactly one goal down and every term passes."""
    chance: float | None
    """The favourite's chance to avoid defeat, 0-100. None without prices."""
    behind: bool = False
    """The favourite is exactly one goal down."""
    checks: tuple[TermCheck, ...] = ()
    """The favourite's side's switched-on terms, in order."""

    @property
    def trigger_value(self) -> float:
        return float(self.chance or 0.0)

    @property
    def passes(self) -> bool:
        return bool(self.checks) and all(check.passed for check in self.checks)

    def team_value(self, side: Side) -> float:
        """Board cell: the chance on the favourite's side, 0 on the other."""
        if side is not self.favourite or self.chance is None:
            return 0.0
        return float(self.chance)


def kickoff_favourite(home_odds: float | None, away_odds: float | None) -> Side | None:
    """The side priced lower at kickoff; None without both prices or when level."""
    if home_odds is None or away_odds is None or home_odds == away_odds:
        return None
    return Side.HOME if home_odds < away_odds else Side.AWAY


def _num(value: float | None) -> str:
    if value is None:
        return "–"
    return f"{value:g}"


def check_terms(
    side: Side,
    *,
    own: Figures,
    leader: Figures,
    weights: WeightSet | None = None,
) -> tuple[TermCheck, ...]:
    """Every switched-on term of `side`'s rule, the favourite being on `side`."""
    w = weights or WeightSet.defaults()
    prefix = side.value
    out: list[TermCheck] = []
    for term in TERMS:
        key = f"{prefix}_{term.key}"
        if term.key != "max_kickoff" and w.get(STRATEGY_KEY, f"{key}_on") < 0.5:
            continue
        setting = float(w.get(STRATEGY_KEY, key))
        compare = _OPS[term.op]
        if term.whose == "margin":
            value = own.get(term.stat)
            other = leader.get(term.stat)
            right = None if other is None else float(other) + setting
            sign = "+" if setting >= 0 else "−"
            need = f"{term.op} {_num(other)} {sign} {_num(abs(setting))}"
        else:
            value = (own if term.whose == "own" else leader).get(term.stat)
            right = setting
            need = f"{term.op} {_num(setting)}"
        passed = value is not None and right is not None and compare(float(value), right)
        out.append(
            TermCheck(
                key=term.key,
                label=LABELS[term.key],
                passed=bool(passed),
                value=None if value is None else float(value),
                need=need,
            )
        )
    return tuple(out)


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
    figures: Mapping[Side, Figures] | None = None,
) -> ComebackResult:
    """`figures` holds each team's live figures; without them every term but
    the kickoff price fails, so nothing fires."""
    w = weights or WeightSet.defaults()
    favourite = kickoff_favourite(home_odds, away_odds)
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
    own_goals, other_goals = (
        (home_goals, away_goals) if favourite is Side.HOME else (away_goals, home_goals)
    )
    behind = int(other_goals) - int(own_goals) == DEFICIT
    teams = dict(figures or {})
    own = dict(teams.get(favourite) or {})
    own["kickoff_odds"] = home_odds if favourite is Side.HOME else away_odds
    leader = dict(teams.get(favourite.opponent) or {})
    checks = check_terms(favourite, own=own, leader=leader, weights=w)
    fires = behind and chance is not None and all(check.passed for check in checks)
    return ComebackResult(
        favourite=favourite,
        triggering_team=favourite if fires else None,
        chance=chance,
        behind=behind,
        checks=checks,
    )
