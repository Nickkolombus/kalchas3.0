"""1H goal (slot 9): the board's first-half goal chance as a strategy."""

from conftest import timeline_from
from kalchas_core.runner import BOARD_HIDDEN_KEYS, board_snapshot, evaluate_match
from kalchas_core.strategies import fh_goal

QUIET = {1: {}, 3: {}}


def _fire(minute, home_goals, away_goals, chance, first_half=None, thresholds=None):
    return evaluate_match(
        timeline_from(QUIET if minute < 4 else {1: {}, minute: {}}, current_minute=minute),
        home_goals=home_goals,
        away_goals=away_goals,
        slots=(9,),
        first_half=first_half,
        first_half_goal_chance=chance,
        thresholds=thresholds,
    )


def test_fires_at_0_0_in_the_first_half_with_a_match_level_alert() -> None:
    fired = _fire(3, 0, 0, 0.83)
    assert [(c.strategy_slot, c.strategy_key, c.side) for c in fired] == [(9, "fh_goal", None)]
    assert fired[0].value == 83.0
    assert fired[0].detail["first_half_chance"] == 83.0
    # Three of 45 minutes gone without a goal: a little less left.
    assert 80.0 < fired[0].detail["chance_left"] < 83.0


def test_threshold_is_the_percent() -> None:
    assert _fire(3, 0, 0, 0.79) == []
    assert _fire(3, 0, 0, 0.79, thresholds={9: 75.0})


def test_needs_the_price_a_goalless_score_and_the_first_half() -> None:
    assert _fire(3, 0, 0, None) == []
    assert _fire(3, 1, 0, 0.9) == []
    assert _fire(50, 0, 0, 0.9) == []
    assert _fire(3, 0, 0, 0.9, first_half=False) == []


def test_chance_left_at_five_minutes() -> None:
    result = fh_goal.evaluate(minute=5, home_goals=0, away_goals=0, chance=0.82)
    assert result.chance == 82.0
    assert result.chance_left is not None and 77.0 < result.chance_left < 79.0


def test_evaluate_reads_minute_when_the_period_is_unknown() -> None:
    assert fh_goal.evaluate(minute=45, home_goals=0, away_goals=0, chance=0.8).open
    assert not fh_goal.evaluate(minute=46, home_goals=0, away_goals=0, chance=0.8).open


def test_board_cell_is_hidden_and_shows_the_chance_both_sides() -> None:
    board = board_snapshot(timeline_from(QUIET, current_minute=3), first_half_goal_chance=0.85)
    cell = board["strategy_status"]["fh_goal"]
    assert cell["teams"]["home"]["value"] == cell["teams"]["away"]["value"] == 85
    assert cell["teams"]["home"]["triggered"] is True
    assert "fh_goal" in BOARD_HIDDEN_KEYS
    assert "fh_goal" not in board["active_strategies"]
