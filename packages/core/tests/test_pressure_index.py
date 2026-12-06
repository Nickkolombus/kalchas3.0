"""Pressure Index, Δ10′ (Strategy 2): InPlayScanner's PI 1 since 2026-12-07.

Δ10′ = 10 per shot (on or off target) in the last 10 minutes + 1 point per
whole 5% of the match possession so far. No cap, score or clock modifier.
"""

from __future__ import annotations

import pytest
from conftest import timeline_from
from kalchas_core.match import MatchTimeline, Side
from kalchas_core.strategies.pressure_index import (
    MINIMUM_MINUTE,
    TeamPressure,
    evaluate,
    last_10min_block,
    team_value,
)
from kalchas_core.weights import WeightSet

DEFAULTS = WeightSet.defaults()


def busy_timeline(
    *,
    start_minute: int = 10,
    end_minute: int = 20,
    home: dict[str, int] | None = None,
    away: dict[str, int] | None = None,
) -> MatchTimeline:
    return timeline_from(
        {
            start_minute: {"home": {}, "away": {}},
            end_minute: {"home": home or {}, "away": away or {}},
        },
        current_minute=end_minute,
    )


class TestFormula:
    def test_ten_per_shot_plus_possession_in_whole_five_percent_steps(self) -> None:
        assert team_value(6, 64, DEFAULTS) == pytest.approx(6 * 10 + 12)
        assert team_value(0, 59, DEFAULTS) == pytest.approx(11)
        assert team_value(0, 0, DEFAULTS) == 0

    def test_every_shot_counts_the_same(self) -> None:
        assert team_value(6, 0, DEFAULTS) == pytest.approx(2 * team_value(3, 0, DEFAULTS))

    def test_weights_are_read_from_d10(self) -> None:
        heavier = WeightSet.from_overrides({"pressure_index": {"shot_points": 12}})
        assert team_value(2, 0, heavier) == pytest.approx(24)

    def test_no_cap(self) -> None:
        assert team_value(12, 70, DEFAULTS) == pytest.approx(134)


class TestEvaluate:
    def test_on_and_off_target_shots_both_count(self) -> None:
        result = evaluate(
            busy_timeline(
                home={"shots_on_target": 2, "shots_off_target": 3, "possession": 61},
                away={"possession": 39},
            )
        )
        assert result is not None
        assert result.home.pressure == pytest.approx(5 * 10 + 12)
        assert result.away.pressure == pytest.approx(7)

    def test_corners_and_dangerous_attacks_do_not_count(self) -> None:
        result = evaluate(busy_timeline(home={"corners": 5, "dangerous_attacks": 30}))
        assert result is not None
        assert result.home.pressure == 0

    def test_the_score_does_not_change_it(self) -> None:
        timeline = busy_timeline(home={"shots_on_target": 3})
        chasing = evaluate(timeline, home_goals=0, away_goals=1)
        leading = evaluate(timeline, home_goals=1, away_goals=0)
        assert chasing is not None and leading is not None
        assert chasing.home.pressure == leading.home.pressure
        assert chasing.home.game_state_modifier == 1.0
        assert chasing.home.raw_pressure == chasing.home.pressure

    def test_no_clock_boost(self) -> None:
        early = evaluate(busy_timeline(start_minute=30, end_minute=40, home={"shots_on_target": 3}))
        late = evaluate(busy_timeline(start_minute=70, end_minute=80, home={"shots_on_target": 3}))
        assert early is not None and late is not None
        assert early.home.pressure == late.home.pressure == 30

    def test_total_leader_and_lookup(self) -> None:
        result = evaluate(busy_timeline(home={"shots_on_target": 4}, away={"shots_on_target": 1}))
        assert result is not None
        assert result.total == pytest.approx(result.home.pressure + result.away.pressure)
        assert result.leader is Side.HOME
        assert isinstance(result.team(Side.AWAY), TeamPressure)

    def test_burst_is_shots_in_the_last_three_minutes(self) -> None:
        timeline = timeline_from(
            {
                10: {"home": {}},
                12: {"home": {"shots_on_target": 2}},
                18: {"home": {"shots_on_target": 2}},
                20: {"home": {"shots_on_target": 3, "shots_off_target": 1}},
            },
            current_minute=20,
        )
        result = evaluate(timeline)
        assert result is not None
        assert result.home.pressure == pytest.approx(40)
        assert result.home.burst == pytest.approx(20)


class TestNoReading:
    def test_a_match_younger_than_the_minimum(self) -> None:
        timeline = timeline_from({1: {}, 2: {}}, current_minute=2)
        assert timeline.current_minute < MINIMUM_MINUTE
        assert evaluate(timeline) is None

    def test_a_partial_window_is_still_a_reading(self) -> None:
        result = evaluate(busy_timeline(start_minute=1, end_minute=6, home={"shots_on_target": 1}))
        assert result is not None
        assert result.home.pressure == 10

    def test_no_earlier_minute_at_all(self) -> None:
        assert evaluate(timeline_from({20: {}}, current_minute=20)) is None


class TestPeriodClamp:
    def test_a_window_after_the_interval_excludes_the_first_half(self) -> None:
        timeline = timeline_from(
            {
                44: {"home": {"shots_on_target": 0}},
                48: {"home": {"shots_on_target": 0}},
                51: {"home": {"shots_on_target": 0}},
                55: {"home": {"shots_on_target": 4}},
            },
            current_minute=55,
        )
        result = evaluate(timeline)
        assert result is not None
        assert result.window_start_minute == 51


class TestLast10MinBlock:
    def test_counts_are_window_deltas_not_match_totals(self) -> None:
        timeline = timeline_from(
            {
                74: {
                    "home": {
                        "shots_on_target": 7,
                        "shots_off_target": 4,
                        "dangerous_attacks": 70,
                        "corners": 10,
                        "possession": 55,
                    },
                    "away": {
                        "shots_on_target": 1,
                        "shots_off_target": 4,
                        "dangerous_attacks": 40,
                        "corners": 3,
                        "possession": 45,
                    },
                },
                84: {
                    "home": {
                        "shots_on_target": 10,
                        "shots_off_target": 6,
                        "dangerous_attacks": 82,
                        "corners": 13,
                        "possession": 57,
                    },
                    "away": {
                        "shots_on_target": 2,
                        "shots_off_target": 5,
                        "dangerous_attacks": 44,
                        "corners": 4,
                        "possession": 43,
                    },
                },
            },
            current_minute=84,
        )
        block = last_10min_block(timeline)
        assert block is not None
        assert block["start"] == 74
        assert block["end"] == 84
        assert block["sot"] == {"home": 3, "away": 1}
        assert block["sofft"] == {"home": 2, "away": 1}
        assert block["da"] == {"home": 12, "away": 4}
        assert block["corners"] == {"home": 3, "away": 1}
        assert block["possession"] == {"home": 57, "away": 43}

    def test_too_early_returns_none(self) -> None:
        timeline = busy_timeline(start_minute=1, end_minute=3, home={"shots_on_target": 1})
        assert last_10min_block(timeline) is None
