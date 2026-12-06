"""InPlayScanner's PI 1 (Δ10′ since 2026-12-07), Comeback (slot 8), condition
offsets and the result market.

Numbers are from Borac Banja Luka 2-3 Atalanta (26 Nov 2026), the match the
user's BFbot lay won: Atalanta 1.44 at kickoff, 2-1 down at 87'.
"""

from conftest import timeline_from
from kalchas_core.alert_outcomes import AlertOutcomeEvaluator, GoalEvent, score_public_signal
from kalchas_core.chance import avoid_defeat_chance
from kalchas_core.conditions import ConditionMatch, passes_extra_conditions
from kalchas_core.cooldown import CooldownBook, CooldownRules
from kalchas_core.match import Side
from kalchas_core.runner import BOARD_HIDDEN_KEYS, board_snapshot, evaluate_match
from kalchas_core.strategies import comeback, pressure_index
from kalchas_core.weights import WeightSet

# Atalanta's minute rows (cumulative), 77' to 87': six shots, 64% possession.
ATALANTA = {
    77: {
        "home": {"shots_on_target": 2, "possession": 36, "dangerous_attacks": 32},
        "away": {
            "shots_on_target": 3,
            "shots_off_target": 11,
            "possession": 64,
            "dangerous_attacks": 46,
        },
    },
    87: {
        "home": {"shots_on_target": 2, "possession": 36, "dangerous_attacks": 32},
        "away": {
            "shots_on_target": 4,
            "shots_off_target": 16,
            "possession": 64,
            "dangerous_attacks": 55,
        },
    },
}

# Borac (the leader) live at 87'. Comeback's leader-price term needs a fresh line.
ATALANTA_LIVE = (2.1, 2.2)


def _comeback(minutes, minute, home_goals, away_goals, odds, live=None, weights=None):
    live_home, live_away = live or (None, None)
    return evaluate_match(
        timeline_from(minutes, current_minute=minute),
        home_goals=home_goals,
        away_goals=away_goals,
        slots=(8,),
        home_odds=odds[0],
        draw_odds=odds[1],
        away_odds=odds[2],
        live_home_odds=live_home,
        live_away_odds=live_away,
        weights=weights,
    )


def test_d10_is_ipts_pi1_ten_per_shot_plus_possession_over_five() -> None:
    result = pressure_index.evaluate(timeline_from(ATALANTA, current_minute=87))
    assert result is not None
    assert result.away.deltas.shots == 6
    # IPT: 10 per shot, 1 point per whole 5% of possession (64% -> 12, 36% -> 7).
    assert result.away.pressure == 6 * 10 + 12
    assert result.home.pressure == 7


def test_d10_has_no_reading_before_minute_five() -> None:
    assert pressure_index.evaluate(timeline_from({1: {}, 4: {}}, current_minute=4)) is None


def test_comeback_chance_is_the_favourites_and_needs_its_figures() -> None:
    result = comeback.evaluate(
        minute=87, home_goals=2, away_goals=1, home_odds=5.5, draw_odds=4.5, away_odds=1.44
    )
    assert result.favourite is Side.AWAY
    assert result.behind
    assert 15 < (result.chance or 0) < 25  # the price gave Borac ~80% to hold on
    # No live figures: every term but the kickoff price fails, so it stays quiet.
    assert result.triggering_team is None
    assert [c.key for c in result.checks if c.passed] == ["max_kickoff"]


def test_comeback_needs_exactly_one_goal_down() -> None:
    for home, away in ((2, 0), (1, 1), (0, 1)):
        fired = _comeback(ATALANTA, 87, home, away, (5.5, 4.5, 1.44), ATALANTA_LIVE)
        assert fired == [], (home, away)


def test_kickoff_cap_is_per_side() -> None:
    result = comeback.evaluate(
        minute=60, home_goals=1, away_goals=0, home_odds=2.6, draw_odds=3.3, away_odds=2.4
    )
    assert result.favourite is Side.AWAY
    assert result.checks[0].key == "max_kickoff" and not result.checks[0].passed
    assert result.checks[0].need == "<= 1.73"
    off = {
        f"away_{t}_on": 0.0
        for t in (
            "max_leader_live",
            "min_sot",
            "sot_margin",
            "da_margin",
            "min_possession",
            "min_pi1",
            "pi1_margin",
        )
    }
    looser = WeightSet.from_overrides({"comeback": {"away_max_kickoff": 2.5, **off}})
    result = comeback.evaluate(
        minute=60,
        home_goals=1,
        away_goals=0,
        home_odds=2.6,
        draw_odds=3.3,
        away_odds=2.4,
        weights=looser,
    )
    assert [c.key for c in result.checks] == ["max_kickoff"]
    assert result.triggering_team is Side.AWAY


def test_avoid_defeat_chance_is_certain_when_level_at_the_end_and_grows_when_ahead() -> None:
    level = avoid_defeat_chance(
        Side.HOME,
        minute=95,
        home_goals=1,
        away_goals=1,
        home_odds=2.0,
        draw_odds=3.4,
        away_odds=3.8,
    )
    behind = avoid_defeat_chance(
        Side.HOME,
        minute=60,
        home_goals=0,
        away_goals=1,
        home_odds=2.0,
        draw_odds=3.4,
        away_odds=3.8,
    )
    ahead = avoid_defeat_chance(
        Side.HOME,
        minute=60,
        home_goals=1,
        away_goals=0,
        home_odds=2.0,
        draw_odds=3.4,
        away_odds=3.8,
    )
    assert level is not None and level > 0.9
    assert behind is not None and ahead is not None
    assert behind < 0.5 < ahead


def test_bfbot_away_rule_passes_at_87_minutes_through_the_runner() -> None:
    fired = _comeback(ATALANTA, 87, 2, 1, (5.5, 4.5, 1.44), ATALANTA_LIVE)
    assert [(c.strategy_key, c.side) for c in fired] == [("comeback", Side.AWAY)]
    detail = fired[0].detail
    assert detail["rule"] == "away"
    assert [t["key"] for t in detail["terms"]] == [
        "max_kickoff",
        "max_leader_live",
        "min_sot",
        "sot_margin",
        "da_margin",
        "min_possession",
        "min_pi1",
        "pi1_margin",
    ]
    assert all(t["passed"] for t in detail["terms"])


def test_no_fresh_leader_price_fails() -> None:
    assert _comeback(ATALANTA, 87, 2, 1, (5.5, 4.5, 1.44)) == []
    assert _comeback(ATALANTA, 87, 2, 1, (5.5, 4.5, 1.44), (2.6, 2.2)) == []


def test_a_switched_off_term_is_not_checked() -> None:
    # 87' Atalanta has 4 SOT; asking for 5 blocks it unless the term is off.
    stricter = WeightSet.from_overrides({"comeback": {"away_min_sot": 5}})
    assert _comeback(ATALANTA, 87, 2, 1, (5.5, 4.5, 1.44), ATALANTA_LIVE, stricter) == []
    off = WeightSet.from_overrides({"comeback": {"away_min_sot": 5, "away_min_sot_on": 0}})
    assert _comeback(ATALANTA, 87, 2, 1, (5.5, 4.5, 1.44), ATALANTA_LIVE, off)


def test_offset_is_what_blocks_a_narrow_shot_lead() -> None:
    match = ConditionMatch(
        home={"shots_on_target": 3.0}, away={"shots_on_target": 4.0}, favourite=None
    )
    row = {
        "left_scope": "triggering",
        "left_metric": "shots_on_target",
        "operator": ">=",
        "right_kind": "metric",
        "right_scope": "opponent",
        "right_metric": "shots_on_target",
        "multiplier": 1,
        "offset": 2,
    }
    assert not passes_extra_conditions([row], match, Side.AWAY)
    assert passes_extra_conditions([{**row, "offset": 0}], match, Side.AWAY)
    # A number right side ignores the offset.
    number = {**row, "right_kind": "value", "right_value": 4}
    assert passes_extra_conditions([number], match, Side.AWAY)


def test_pi1_and_comeback_cells_never_make_a_match_hot() -> None:
    board = board_snapshot(
        timeline_from(ATALANTA, current_minute=87),
        home_goals=2,
        away_goals=1,
        home_odds=5.5,
        draw_odds=4.5,
        away_odds=1.44,
        live_home_odds=ATALANTA_LIVE[0],
        live_away_odds=ATALANTA_LIVE[1],
        thresholds={6: 50.0},
    )
    status = board["strategy_status"]
    assert status["pi1"]["teams"]["away"]["triggered"] is True
    assert status["comeback"]["teams"]["away"]["triggered"] is True
    assert not BOARD_HIDDEN_KEYS & set(board["active_strategies"])


def test_result_strategy_ignores_goal_mute_and_team_stack() -> None:
    book = CooldownBook()
    book.rules[1] = CooldownRules(strategy_slot=1)
    book.rules[8] = CooldownRules(strategy_slot=8, mute_after_goal=False, team_stack=False)
    goal = [{"minute": 86, "side": "away"}]
    assert book.decide("m", 1, 80, 2.0, team="away").can_send  # UrG holds the turn
    assert not book.decide("m", 1, 87, 3.0, team="away", goal_events=goal).can_send
    decision = book.decide("m", 8, 87, 20.0, team="away", goal_events=goal)
    assert decision.can_send, decision.reason


def test_avoid_defeat_settles_only_at_full_time() -> None:
    ev = AlertOutcomeEvaluator()
    goals = [
        GoalEvent(22, "home"),
        GoalEvent(29, "home"),
        GoalEvent(86, "away"),
        GoalEvent(90, "away"),
        GoalEvent(93, "away"),
    ]
    common = {
        "alert_minute": 87,
        "alert_score": "2-1",
        "strategy_slot": 8,
        "trigger_team": "away",
        "evaluator": ev,
    }
    live = score_public_signal(
        **common, current_minute=91, current_score="2-2", status_short="2H", goals=goals[:4]
    )
    assert live.state == "Monitoring"
    won = score_public_signal(
        **common, current_minute=96, current_score="2-3", status_short="FT", goals=goals
    )
    assert won.state == "Confirmed"
    drew = score_public_signal(
        **common, current_minute=96, current_score="2-2", status_short="FT", goals=goals[:4]
    )
    assert drew.state == "Confirmed"
    lost = score_public_signal(
        **common,
        current_minute=96,
        current_score="3-1",
        status_short="FT",
        goals=[GoalEvent(90, "home")],
    )
    assert lost.state == "Expired"
    assert lost.kind == "defeated"


# Groningen (1.40) 0-1 Willem II at 74': 6 shots in the window on IPT's feed
# (ours had 5), 59% possession, dangerous attacks 53-13.
GRONINGEN = {
    64: {
        "home": {
            "shots_on_target": 5,
            "shots_off_target": 5,
            "possession": 59,
            "dangerous_attacks": 43,
        },
        "away": {"shots_on_target": 3, "possession": 41, "dangerous_attacks": 11},
    },
    74: {
        "home": {
            "shots_on_target": 7,
            "shots_off_target": 9,
            "possession": 59,
            "dangerous_attacks": 53,
        },
        "away": {"shots_on_target": 3, "possession": 41, "dangerous_attacks": 13},
    },
}


def test_home_favourite_is_checked_against_the_home_rule_only() -> None:
    fired = _comeback(GRONINGEN, 74, 0, 1, (1.40, 4.75, 6.0), (1.9, 2.3))
    # Fails the away rule (59% < 62%), but that set is not checked for a home side.
    assert [(c.strategy_key, c.side) for c in fired] == [("comeback", Side.HOME)]
    terms = {t["key"]: t for t in fired[0].detail["terms"]}
    assert set(terms) == {
        "max_kickoff",
        "max_leader_live",
        "da_margin",
        "possession_margin",
        "min_pi1",
    }
    assert terms["possession_margin"]["need"] == "> 41 + 8"
    assert terms["max_leader_live"]["value"] == 2.3


def test_away_favourite_is_checked_against_the_away_rule_only() -> None:
    # Atalanta are away, so the away set (with its shots-on-target terms) is checked.
    fired = _comeback(ATALANTA, 87, 2, 1, (5.5, 4.5, 1.44), ATALANTA_LIVE)
    assert [(c.strategy_key, c.side) for c in fired] == [("comeback", Side.AWAY)]


def test_away_favourite_at_1_75_fails_the_away_cap() -> None:
    assert _comeback(ATALANTA, 87, 2, 1, (4.5, 3.9, 1.75), ATALANTA_LIVE) == []
    # The home cap (1.78) would let it through: each side has its own.
    assert _comeback(ATALANTA, 87, 2, 1, (4.5, 3.9, 1.72), ATALANTA_LIVE)


def test_comeback_settings_sit_under_two_tabs_with_switches() -> None:
    rows = WeightSet.defaults().describe("comeback")
    groups = {row["group"] for row in rows}
    assert groups == {"Home to comeback", "Visitors to comeback"}
    switches = {row["toggle_for"]: row["current"] for row in rows if row["toggle_for"]}
    assert "home_max_kickoff" not in switches  # always on
    assert switches["home_min_sot"] == 0 and switches["away_min_sot"] == 1
    assert switches["home_possession_margin"] == 1 and switches["away_possession_margin"] == 0


def test_side_marked_rows_are_skipped_for_the_other_side() -> None:
    match = ConditionMatch(home={"possession": 40.0}, away={"possession": 60.0}, favourite=None)
    row = {
        "left_scope": "triggering",
        "left_metric": "possession",
        "operator": ">=",
        "right_kind": "value",
        "right_value": 62,
    }
    assert not passes_extra_conditions([row], match, Side.AWAY)
    assert passes_extra_conditions([{**row, "applies_to": "home"}], match, Side.AWAY)
    assert not passes_extra_conditions([{**row, "applies_to": "away"}], match, Side.AWAY)
