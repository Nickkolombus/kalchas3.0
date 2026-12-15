"""Strategy runner — evaluate active slots against a timeline.

Returns alert candidates; does not check cooldown or deliver messages.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from kalchas_core.chance import scoring_chance
from kalchas_core.conditions import (
    ConditionMatch,
    favourite_from_kickoff,
    passes_extra_conditions,
)
from kalchas_core.form import TeamForm
from kalchas_core.match import MatchTimeline, Side
from kalchas_core.npei import compute_npei
from kalchas_core.odds import fresh_live_line
from kalchas_core.strategies import (
    comeback,
    delta_5min,
    delta_goal,
    fh_goal,
    kscore,
    pi1,
    pressure_index,
    rule_of_three,
)
from kalchas_core.strategies.rule_of_three import TeamShotProfile
from kalchas_core.weights import WeightSet
from kalchas_core.xg import match_xg

# Slot → default fire threshold (2.2 triggers.json values).
DEFAULT_THRESHOLDS: dict[int, float] = {
    1: 1.5,  # Rule of Three unrealised goals
    2: 72.0,  # Δ10′ (InPlayScanner's PI 1 since 2026-12-07)
    3: 1.0,  # Form Bar: goals behind expected pace
    4: 7.0,  # Delta 5min
    6: 70.0,  # PI1 (the square-rooted pressure index Δ10′ used before 2026-12-07)
    7: 60.0,  # K-Score
    8: 0.0,  # Comeback: minimum % chance the favourite avoids defeat
    9: 80.0,  # 1H goal: % chance of a goal before half-time, from the teams', league's and meetings' first halves
}

BOARD_HIDDEN_KEYS: frozenset[str] = frozenset({"pi1", "comeback", "fh_goal"})
"""Strategy cells computed for admin preview and alert payloads but kept off the
public board: they never count towards a match being "hot", and the API drops
them from the board and match panel. Comeback and 1H goal show on the board as tags."""

# 2.2 also gated Rule of Three on a minimum shot count before it could fire at
# all (`strategy_001_rule_of_three/triggers.json`'s `min_shots_on_target`),
# independent of the unrealised-goals threshold above.
RULE_OF_THREE_MIN_SHOTS_ON_TARGET = 3


@dataclass(frozen=True, slots=True)
class AlertCandidate:
    strategy_slot: int
    strategy_key: str
    side: Side | None
    value: float
    detail: dict[str, Any]


def _shot_profile(timeline: MatchTimeline, side: Side) -> TeamShotProfile:
    snap = timeline.current
    if snap is None:
        return TeamShotProfile()
    team = snap.team(side)
    return TeamShotProfile.from_stats(team, goals=int(team.goals or 0))


def _kindex(
    timeline: MatchTimeline,
    *,
    home_goals: int,
    away_goals: int,
    home_odds: float | None,
    draw_odds: float | None,
    away_odds: float | None,
    first_half: bool | None,
    threshold: float,
    weights: WeightSet,
) -> kscore.KScoreResult:
    return kscore.evaluate(
        timeline,
        home_goals=home_goals,
        away_goals=away_goals,
        home_odds=home_odds,
        draw_odds=draw_odds,
        away_odds=away_odds,
        first_half=first_half,
        threshold=threshold,
        weights=weights,
    )


def _clears_fire(value: float, threshold: float) -> bool:
    """Admin fire threshold: alert only when the displayed value meets the bar."""
    return float(value) >= float(threshold)


def _card_pair(raw: Any) -> tuple[int, int]:
    if isinstance(raw, dict):
        return int(raw.get("home") or 0), int(raw.get("away") or 0)
    if isinstance(raw, (tuple, list)) and len(raw) >= 2:
        return int(raw[0] or 0), int(raw[1] or 0)
    return 0, 0


def _slot_rows(conditions: Any, slot: int) -> list:
    if not conditions:
        return []
    rows = conditions.get(slot) if isinstance(conditions, dict) else None
    return list(rows) if rows else []


def _condition_match(
    timeline: MatchTimeline,
    *,
    home_goals: int,
    away_goals: int,
    ro3: Any,
    pi: Any,
    d5: Any,
    dg: Any,
    npei_snap: Any,
    ks: Any,
    home_odds: float | None,
    away_odds: float | None,
    live_home_odds: float | None,
    live_away_odds: float | None,
    yellow_cards: Any,
    red_cards: Any,
    draw_odds: float | None = None,
    first_half: bool | None = None,
    p1: Any = None,
) -> ConditionMatch:
    snap = timeline.current
    yellow = _card_pair(yellow_cards)
    red = _card_pair(red_cards)

    def _chance(side: Side) -> float | None:
        reading = scoring_chance(
            side,
            minute=timeline.current_minute,
            home_goals=home_goals,
            away_goals=away_goals,
            home_odds=home_odds,
            draw_odds=draw_odds,
            away_odds=away_odds,
            first_half=first_half,
        )
        return None if reading is None else reading.chance * 100.0

    def _side(side: Side, index: int) -> dict[str, float | None]:
        team = snap.team(side) if snap is not None else None
        own, opp = (home_goals, away_goals) if side is Side.HOME else (away_goals, home_goals)
        return {
            "rule_of_three": float(ro3.team(side).unrealised_goals) if ro3 is not None else 0.0,
            "pressure_index": float(pi.team(side).pressure) if pi is not None else 0.0,
            "delta_5min": float(d5.team(side).pressure) if d5 is not None else 0.0,
            "delta_goal": dg.team(side).gap if dg is not None else None,
            "npei": float(npei_snap.team(side).score) if npei_snap is not None else 0.0,
            "kscore": float(ks.team(side).score) if ks is not None else 0.0,
            "pi1": float(p1.team(side).value) if p1 is not None else None,
            "shots_on_target": float(team.shots_on_target) if team is not None else 0.0,
            "shots_off_target": float(team.shots_off_target) if team is not None else 0.0,
            "attacks": float(team.attacks) if team is not None else 0.0,
            "dangerous_attacks": float(team.dangerous_attacks) if team is not None else 0.0,
            "corners": float(team.corners) if team is not None else 0.0,
            "possession": float(team.possession) if team is not None else 0.0,
            "yellow_cards": float(yellow[index]),
            "red_cards": float(red[index]),
            "goals": float(home_goals if side is Side.HOME else away_goals),
            "goals_when_ahead": float(own + opp) if own > opp else 0.0,
            "kickoff_odds": home_odds if side is Side.HOME else away_odds,
            "live_odds": live_home_odds if side is Side.HOME else live_away_odds,
            "chance": _chance(side),
        }

    return ConditionMatch(
        home=_side(Side.HOME, 0),
        away=_side(Side.AWAY, 1),
        favourite=favourite_from_kickoff(home_odds, away_odds),
    )


def _comeback_figures(
    timeline: MatchTimeline,
    pi: Any,
    live_home_odds: float | None,
    live_away_odds: float | None,
) -> dict[Side, dict[str, float | None]]:
    """Each team's figures for Comeback's terms.

    Its "pi1" figure is InPlayScanner's PI 1, which BFbot rules read. Since
    2026-12-07 that is Δ10′ (`pressure_index`), not Strategy 6.
    """
    snap = timeline.current

    def _side(side: Side) -> dict[str, float | None]:
        team = snap.team(side) if snap is not None else None
        return {
            "live_odds": live_home_odds if side is Side.HOME else live_away_odds,
            "shots_on_target": float(team.shots_on_target) if team is not None else None,
            "dangerous_attacks": float(team.dangerous_attacks) if team is not None else None,
            "possession": float(team.possession) if team is not None else None,
            "pi1": float(pi.team(side).pressure) if pi is not None else None,
        }

    return {Side.HOME: _side(Side.HOME), Side.AWAY: _side(Side.AWAY)}


def _extra_ok(conditions: Any, slot: int, side: Side, match: ConditionMatch | None) -> bool:
    if match is None:
        return True
    return passes_extra_conditions(_slot_rows(conditions, slot), match, side)


def _parse_decimal_odds(value: Any) -> float | None:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 1.0 else None


def _odds_pair(block: Any) -> tuple[float | None, float | None]:
    if not isinstance(block, dict):
        return None, None
    home = _parse_decimal_odds(block.get("home"))
    away = _parse_decimal_odds(block.get("away"))
    if home is None or away is None:
        return None, None
    return home, away


def home_away_odds(odds: dict[str, Any] | None) -> tuple[float | None, float | None]:
    """Kickoff 1X2 home/away only when both parse as decimal odds greater than 1."""
    if not isinstance(odds, dict):
        return None, None
    nested = _odds_pair(odds.get("kickoff"))
    if nested != (None, None):
        return nested
    return _odds_pair(odds)


def kickoff_draw_odds(odds: dict[str, Any] | None) -> float | None:
    """Kickoff draw price, read from the same block as `home_away_odds`."""
    if not isinstance(odds, dict):
        return None
    nested = odds.get("kickoff")
    if isinstance(nested, dict) and _odds_pair(nested) != (None, None):
        return _parse_decimal_odds(nested.get("draw"))
    return _parse_decimal_odds(odds.get("draw"))


def live_home_away_odds(
    odds: dict[str, Any] | None,
    *,
    now: datetime | None = None,
) -> tuple[float | None, float | None]:
    """Live 1X2 home/away, only from a stamped line fetched in the last few minutes.

    Missing, incomplete, unstamped or stale lines stay (None, None), so the
    ``live_odds`` extra-condition metric never reads an old price.
    """
    return _odds_pair(fresh_live_line(odds, now=now))


def evaluate_match(
    timeline: MatchTimeline,
    *,
    home_goals: int = 0,
    away_goals: int = 0,
    weights: WeightSet | None = None,
    thresholds: dict[int, float] | None = None,
    slots: tuple[int, ...] = (1, 2, 3, 4, 7),
    league_id: str | int | None = None,
    league_name: str | None = None,
    country_name: str | None = None,
    home_team_form: TeamForm | None = None,
    away_team_form: TeamForm | None = None,
    home_odds: float | None = None,
    away_odds: float | None = None,
    live_home_odds: float | None = None,
    live_away_odds: float | None = None,
    yellow_cards: Any = (0, 0),
    red_cards: Any = (0, 0),
    conditions: dict[int, list] | None = None,
    draw_odds: float | None = None,
    first_half: bool | None = None,
    first_half_goal_chance: float | None = None,
) -> list[AlertCandidate]:
    """Run selected strategy slots; return candidates that cross their threshold."""
    w = weights or WeightSet.defaults()
    th = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
    minute = timeline.current_minute
    candidates: list[AlertCandidate] = []

    npei_snap = None
    pi = None
    d5 = None
    ro3 = None
    dg = None
    ks = None
    p1 = None

    if 1 in slots:
        home_profile = _shot_profile(timeline, Side.HOME)
        away_profile = _shot_profile(timeline, Side.AWAY)
        ro3 = rule_of_three.evaluate(home_profile, away_profile, minute=minute, weights=w)
        shot_profiles = {Side.HOME: home_profile, Side.AWAY: away_profile}
        for side in (Side.HOME, Side.AWAY):
            team = ro3.team(side)
            has_evidence = shot_profiles[side].shots_on_target >= RULE_OF_THREE_MIN_SHOTS_ON_TARGET
            if has_evidence and _clears_fire(team.unrealised_goals, th[1]):
                candidates.append(
                    AlertCandidate(
                        1,
                        "rule_of_three",
                        side,
                        float(team.unrealised_goals),
                        {"unrealised": team.unrealised_goals},
                    )
                )

    if 2 in slots:
        pi = pressure_index.evaluate(
            timeline, home_goals=home_goals, away_goals=away_goals, weights=w
        )
        if pi is not None:
            for side in (Side.HOME, Side.AWAY):
                reading = pi.team(side)
                if _clears_fire(reading.pressure, th[2]):
                    candidates.append(
                        AlertCandidate(
                            2,
                            "pressure_index",
                            side,
                            float(reading.pressure),
                            {"pressure": reading.pressure},
                        )
                    )

    if 3 in slots:
        dg = delta_goal.evaluate(
            minute,
            home_score=home_goals,
            away_score=away_goals,
            home_recent_form=home_team_form,
            away_recent_form=away_team_form,
            threshold=th[3],
        )
        if dg.triggering_team is not None and _clears_fire(dg.trigger_value, th[3]):
            side = dg.triggering_team
            candidates.append(
                AlertCandidate(
                    3,
                    "delta_goal",
                    side,
                    float(dg.trigger_value),
                    dg.team(side).detail(minute),
                )
            )

    if 4 in slots:
        d5 = delta_5min.evaluate(timeline, weights=w)
        if (
            d5 is not None
            and d5.triggering_team is not None
            and _clears_fire(d5.trigger_value, th[4])
        ):
            side = d5.triggering_team
            candidates.append(
                AlertCandidate(
                    4,
                    "delta_5min",
                    side,
                    float(d5.trigger_value),
                    {"delta": d5.trigger_value},
                )
            )

    if 7 in slots:
        ks = _kindex(
            timeline,
            home_goals=home_goals,
            away_goals=away_goals,
            home_odds=home_odds,
            draw_odds=draw_odds,
            away_odds=away_odds,
            first_half=first_half,
            threshold=th[7],
            weights=w,
        )
        if ks.triggering_team is not None and _clears_fire(ks.trigger_value, th[7]):
            side = ks.triggering_team
            candidates.append(
                AlertCandidate(
                    7,
                    "kscore",
                    side,
                    float(ks.trigger_value),
                    {"score": ks.trigger_value, "match": ks.match_score},
                )
            )

    if 6 in slots:
        p1 = pi1.evaluate(timeline, home_goals=home_goals, away_goals=away_goals, weights=w)
        if p1 is not None:
            for side in (Side.HOME, Side.AWAY):
                reading = p1.team(side)
                if _clears_fire(reading.value, th[6]):
                    candidates.append(
                        AlertCandidate(
                            6,
                            "pi1",
                            side,
                            float(reading.value),
                            {"pi1": reading.value, "shots": reading.shots},
                        )
                    )

    if 9 in slots:
        fh = fh_goal.evaluate(
            minute=minute,
            home_goals=home_goals,
            away_goals=away_goals,
            chance=first_half_goal_chance,
            first_half=first_half,
        )
        if fh.open and fh.chance is not None and _clears_fire(fh.value, th[9]):
            candidates.append(
                AlertCandidate(
                    9,
                    "fh_goal",
                    None,
                    fh.value,
                    {"first_half_chance": fh.chance, "chance_left": fh.chance_left},
                )
            )

    if 8 in slots:
        if pi is None:
            pi = pressure_index.evaluate(
                timeline, home_goals=home_goals, away_goals=away_goals, weights=w
            )
        cb = comeback.evaluate(
            minute=minute,
            home_goals=home_goals,
            away_goals=away_goals,
            home_odds=home_odds,
            draw_odds=draw_odds,
            away_odds=away_odds,
            first_half=first_half,
            weights=w,
            figures=_comeback_figures(timeline, pi, live_home_odds, live_away_odds),
        )
        if cb.triggering_team is not None and _clears_fire(cb.trigger_value, th[8]):
            side = cb.triggering_team
            candidates.append(
                AlertCandidate(
                    8,
                    "comeback",
                    side,
                    cb.trigger_value,
                    {
                        "avoid_defeat_chance": cb.chance,
                        "rule": side.value,
                        "terms": [check.as_dict() for check in cb.checks],
                    },
                )
            )

    if candidates and any(_slot_rows(conditions, cand.strategy_slot) for cand in candidates):
        if p1 is None:
            p1 = pi1.evaluate(timeline, home_goals=home_goals, away_goals=away_goals, weights=w)
        if npei_snap is None:
            npei_snap = compute_npei(timeline, weights=w)
        if pi is None:
            pi = pressure_index.evaluate(
                timeline, home_goals=home_goals, away_goals=away_goals, weights=w
            )
        if d5 is None:
            d5 = delta_5min.evaluate(timeline, weights=w)
        if ro3 is None:
            ro3 = rule_of_three.evaluate(
                _shot_profile(timeline, Side.HOME),
                _shot_profile(timeline, Side.AWAY),
                minute=minute,
                weights=w,
            )
        if dg is None:
            dg = delta_goal.evaluate(
                minute,
                home_score=home_goals,
                away_score=away_goals,
                home_recent_form=home_team_form,
                away_recent_form=away_team_form,
                threshold=th[3],
            )
        if ks is None:
            ks = _kindex(
                timeline,
                home_goals=home_goals,
                away_goals=away_goals,
                home_odds=home_odds,
                draw_odds=draw_odds,
                away_odds=away_odds,
                first_half=first_half,
                threshold=th[7],
                weights=w,
            )
        ctx = _condition_match(
            timeline,
            home_goals=home_goals,
            away_goals=away_goals,
            ro3=ro3,
            pi=pi,
            d5=d5,
            dg=dg,
            npei_snap=npei_snap,
            ks=ks,
            home_odds=home_odds,
            away_odds=away_odds,
            live_home_odds=live_home_odds,
            live_away_odds=live_away_odds,
            yellow_cards=yellow_cards,
            red_cards=red_cards,
            draw_odds=draw_odds,
            first_half=first_half,
            p1=p1,
        )
        candidates = [
            cand
            for cand in candidates
            if cand.side is None or _extra_ok(conditions, cand.strategy_slot, cand.side, ctx)
        ]

    return candidates


def _team_cell(value: float, *, triggered: bool, digits: int = 1) -> dict[str, Any]:
    cell: dict[str, Any] = {"value": round(float(value), digits)}
    if triggered:
        cell["triggered"] = True
    return cell


def _form_bar_cell(team: delta_goal.TeamPace, minute: int, *, triggered: bool) -> dict[str, Any]:
    """Form Bar's cell: `value` is goals behind pace, `None` with no form (the
    board shows a dash, not a 0). `note` is the human reading; `delivered`
    swaps the number for a word on the board."""
    gap = team.gap
    cell: dict[str, Any] = {
        "value": None if gap is None else round(gap, 1),
        "note": team.note(minute),
    }
    if team.delivered:
        cell["delivered"] = True
    if triggered:
        cell["triggered"] = True
    return cell


def board_snapshot(
    timeline: MatchTimeline,
    *,
    home_goals: int = 0,
    away_goals: int = 0,
    weights: WeightSet | None = None,
    thresholds: dict[int, float] | None = None,
    league_id: str | int | None = None,
    league_name: str | None = None,
    country_name: str | None = None,
    home_team_form: TeamForm | None = None,
    away_team_form: TeamForm | None = None,
    home_odds: float | None = None,
    away_odds: float | None = None,
    live_home_odds: float | None = None,
    live_away_odds: float | None = None,
    yellow_cards: Any = (0, 0),
    red_cards: Any = (0, 0),
    conditions: dict[int, list] | None = None,
    draw_odds: float | None = None,
    first_half: bool | None = None,
    first_half_goal_chance: float | None = None,
) -> dict[str, Any]:
    """Continuous strategy + stat lines for the live board (not only alert fires)."""
    w = weights or WeightSet.defaults()
    th = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
    minute = timeline.current_minute
    npei_th = float(th.get(5, 55.0))

    home_profile = _shot_profile(timeline, Side.HOME)
    away_profile = _shot_profile(timeline, Side.AWAY)
    ro3 = rule_of_three.evaluate(home_profile, away_profile, minute=minute, weights=w)
    ro3_shot_profiles = {Side.HOME: home_profile, Side.AWAY: away_profile}
    pi = pressure_index.evaluate(timeline, home_goals=home_goals, away_goals=away_goals, weights=w)
    d5 = delta_5min.evaluate(timeline, weights=w)
    dg = delta_goal.evaluate(
        minute,
        home_score=home_goals,
        away_score=away_goals,
        home_recent_form=home_team_form,
        away_recent_form=away_team_form,
        threshold=th[3],
    )
    npei_snap = compute_npei(timeline, weights=w)
    p1 = pi1.evaluate(timeline, home_goals=home_goals, away_goals=away_goals, weights=w)
    cb = comeback.evaluate(
        minute=minute,
        home_goals=home_goals,
        away_goals=away_goals,
        home_odds=home_odds,
        draw_odds=draw_odds,
        away_odds=away_odds,
        first_half=first_half,
        weights=w,
        figures=_comeback_figures(timeline, pi, live_home_odds, live_away_odds),
    )
    fh = fh_goal.evaluate(
        minute=minute,
        home_goals=home_goals,
        away_goals=away_goals,
        chance=first_half_goal_chance,
        first_half=first_half,
    )

    ks = _kindex(
        timeline,
        home_goals=home_goals,
        away_goals=away_goals,
        home_odds=home_odds,
        draw_odds=draw_odds,
        away_odds=away_odds,
        first_half=first_half,
        threshold=th[7],
        weights=w,
    )

    ctx = None
    if conditions and any(conditions.values()):
        ctx = _condition_match(
            timeline,
            home_goals=home_goals,
            away_goals=away_goals,
            ro3=ro3,
            pi=pi,
            d5=d5,
            dg=dg,
            npei_snap=npei_snap,
            ks=ks,
            home_odds=home_odds,
            away_odds=away_odds,
            live_home_odds=live_home_odds,
            live_away_odds=live_away_odds,
            yellow_cards=yellow_cards,
            red_cards=red_cards,
            draw_odds=draw_odds,
            first_half=first_half,
            p1=p1,
        )

    def _fired(slot: int, side: Side, native: bool) -> bool:
        return bool(native) and _extra_ok(conditions, slot, side, ctx)

    strategy_status: dict[str, Any] = {
        "rule_of_three": {
            "teams": {
                "home": _team_cell(
                    ro3.home.unrealised_goals,
                    triggered=_fired(
                        1,
                        Side.HOME,
                        ro3.home.unrealised_goals >= th[1]
                        and ro3_shot_profiles[Side.HOME].shots_on_target
                        >= RULE_OF_THREE_MIN_SHOTS_ON_TARGET,
                    ),
                ),
                "away": _team_cell(
                    ro3.away.unrealised_goals,
                    triggered=_fired(
                        1,
                        Side.AWAY,
                        ro3.away.unrealised_goals >= th[1]
                        and ro3_shot_profiles[Side.AWAY].shots_on_target
                        >= RULE_OF_THREE_MIN_SHOTS_ON_TARGET,
                    ),
                ),
            },
            "threshold": th[1],
        },
        "pressure_index": {
            "teams": {
                "home": _team_cell(
                    pi.home.pressure if pi else 0.0,
                    triggered=_fired(2, Side.HOME, bool(pi and pi.home.pressure >= th[2])),
                    digits=0,
                ),
                "away": _team_cell(
                    pi.away.pressure if pi else 0.0,
                    triggered=_fired(2, Side.AWAY, bool(pi and pi.away.pressure >= th[2])),
                    digits=0,
                ),
            },
            "threshold": th[2],
        },
        "delta_5min": {
            "teams": {
                "home": _team_cell(
                    d5.home.pressure if d5 else 0.0,
                    triggered=_fired(
                        4,
                        Side.HOME,
                        bool(d5 and d5.home.pressure >= th[4] and d5.home.passes_gate),
                    ),
                    digits=1,
                ),
                "away": _team_cell(
                    d5.away.pressure if d5 else 0.0,
                    triggered=_fired(
                        4,
                        Side.AWAY,
                        bool(d5 and d5.away.pressure >= th[4] and d5.away.passes_gate),
                    ),
                    digits=1,
                ),
            },
            "threshold": th[4],
        },
        "delta_goal": {
            "teams": {
                "home": _form_bar_cell(
                    dg.home, minute, triggered=_fired(3, Side.HOME, dg.home.qualifies)
                ),
                "away": _form_bar_cell(
                    dg.away, minute, triggered=_fired(3, Side.AWAY, dg.away.qualifies)
                ),
            },
            "threshold": th[3],
        },
        "npei": {
            "teams": {
                "home": _team_cell(
                    npei_snap.home.score if npei_snap else 0.0,
                    triggered=bool(npei_snap and npei_snap.home.score >= npei_th),
                    digits=0,
                ),
                "away": _team_cell(
                    npei_snap.away.score if npei_snap else 0.0,
                    triggered=bool(npei_snap and npei_snap.away.score >= npei_th),
                    digits=0,
                ),
            },
            "threshold": npei_th,
        },
        "kscore": {
            "teams": {
                "home": _team_cell(
                    ks.home.score,
                    triggered=_fired(7, Side.HOME, ks.home.score >= th[7]),
                    digits=0,
                ),
                "away": _team_cell(
                    ks.away.score,
                    triggered=_fired(7, Side.AWAY, ks.away.score >= th[7]),
                    digits=0,
                ),
            },
            "threshold": th[7],
            "match": ks.match_score,
            "goal_soon": ks.goal_soon,
        },
        "pi1": {
            "teams": {
                side.value: _team_cell(
                    p1.team(side).value if p1 else 0.0,
                    triggered=_fired(6, side, bool(p1 and p1.team(side).value >= th[6])),
                    digits=0,
                )
                for side in (Side.HOME, Side.AWAY)
            },
            "threshold": th[6],
        },
        "comeback": {
            "teams": {
                side.value: _team_cell(
                    cb.team_value(side),
                    triggered=_fired(
                        8,
                        side,
                        cb.triggering_team is side and cb.trigger_value >= th[8],
                    ),
                    digits=0,
                )
                for side in (Side.HOME, Side.AWAY)
            },
            "threshold": th[8],
            "favourite": cb.favourite.value if cb.favourite else None,
            "behind": cb.behind,
            "checks": [check.as_dict() for check in cb.checks],
        },
        # A match bet: the same chance on both sides.
        "fh_goal": {
            "teams": {
                side.value: _team_cell(
                    fh.value,
                    triggered=fh.open and fh.chance is not None and fh.value >= th[9],
                    digits=0,
                )
                for side in (Side.HOME, Side.AWAY)
            },
            "threshold": th[9],
            "open": fh.open,
        },
    }

    active: list[str] = []
    for key, block in strategy_status.items():
        if key in BOARD_HIDDEN_KEYS:
            continue
        teams = block.get("teams") or {}
        if any((teams.get(side) or {}).get("triggered") for side in ("home", "away")):
            active.append(key)

    snap = timeline.current
    stat_lines: dict[str, dict[str, float | int]] = {}
    if snap is not None:
        for key in (
            "shots_on_target",
            "shots_off_target",
            "attacks",
            "dangerous_attacks",
            "corners",
            "possession",
        ):
            stat_lines[key] = {
                "home": getattr(snap.home, key),
                "away": getattr(snap.away, key),
            }
    xg_source: str | None = None
    if snap is not None:
        stat_lines["xg"], xg_source = match_xg(snap.home, snap.away)

    return {
        "strategy_status": strategy_status,
        "active_strategies": active,
        "hot_score": int(ks.match_score),
        "stat_lines": stat_lines,
        "xg_source": xg_source,
        "last_5min": delta_5min.last_5min_block(timeline),
        "last_10min": pressure_index.last_10min_block(timeline),
    }
