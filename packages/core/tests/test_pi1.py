"""PI1 (Strategy 6): the square-rooted 10-minute pressure index.

This was the Pressure Index (Δ10′, Strategy 2) until 2026-12-07, when Δ10′
took InPlayScanner's PI 1 formula and this slot kept the old one. These are
the old index's tests, pointed at its new home.
"""

from __future__ import annotations

import math

import pytest
from conftest import timeline_from
from kalchas_core.match import MatchTimeline, Side, TeamDeltas
from kalchas_core.strategies.pi1 import (
    MAX_VALUE,
    MINIMUM_MINUTE,
    TeamPI1,
    evaluate,
    game_state_modifier,
    raw_pressure,
)
from kalchas_core.weights import WeightSet

DEFAULTS = WeightSet.defaults()


def deltas(**kwargs: int) -> TeamDeltas:
    base = {
        "attacks": 0,
        "dangerous_attacks": 0,
        "shots": 0,
        "shots_on_target": 0,
        "corners": 0,
    }
    return TeamDeltas(**{**base, **kwargs})


def busy_timeline(
    *,
    start_minute: int = 10,
    end_minute: int = 20,
    home: dict[str, int] | None = None,
    away: dict[str, int] | None = None,
) -> MatchTimeline:
    """A timeline where the given activity happens between the two minutes."""
    return timeline_from(
        {
            start_minute: {"home": {}, "away": {}},
            end_minute: {"home": home or {}, "away": away or {}},
        },
        current_minute=end_minute,
    )


class TestRawPressure:
    def test_no_activity_is_no_pressure(self) -> None:
        assert raw_pressure(deltas(), DEFAULTS) == 0.0

    def test_shots_on_target_are_the_biggest_contributor(self) -> None:
        one_of_each = {
            "shots_on_target": raw_pressure(deltas(shots=1, shots_on_target=1), DEFAULTS),
            "shots_off_target": raw_pressure(deltas(shots=1), DEFAULTS),
            "corners": raw_pressure(deltas(corners=1), DEFAULTS),
            "dangerous_attacks": raw_pressure(deltas(dangerous_attacks=1), DEFAULTS),
        }
        assert one_of_each["shots_on_target"] == max(one_of_each.values())
        assert one_of_each["dangerous_attacks"] == min(one_of_each.values())

    def test_scaling_has_diminishing_returns(self) -> None:
        """Square-rooted, so four shots is twice one shot, not four times."""
        one = raw_pressure(deltas(shots=1, shots_on_target=1), DEFAULTS)
        four = raw_pressure(deltas(shots=4, shots_on_target=4), DEFAULTS)
        assert four == pytest.approx(2 * one)

    def test_a_busy_first_half_window_lands_near_seventy(self) -> None:
        """Ferroviaria-style 2 SOT / 1 SOFF / 2 corners / 8 DA at 28', 0-0."""
        raw = raw_pressure(
            deltas(shots=3, shots_on_target=2, corners=2, dangerous_attacks=8),
            DEFAULTS,
        )
        expected = (
            math.sqrt(2) * 26.0 + math.sqrt(1) * 16.0 + math.sqrt(2) * 10.0 + math.sqrt(8) * 4.0
        )
        assert raw == pytest.approx(expected)

    def test_shots_off_target_are_derived_from_the_shot_totals(self) -> None:
        assert raw_pressure(deltas(shots=5, shots_on_target=2), DEFAULTS) == pytest.approx(
            raw_pressure(deltas(shots=2, shots_on_target=2), DEFAULTS)
            + raw_pressure(deltas(shots=3), DEFAULTS)
        )

    def test_pressure_is_capped(self) -> None:
        assert raw_pressure(deltas(shots=999, shots_on_target=999, corners=999), DEFAULTS) == (
            MAX_VALUE
        )

    def test_weights_change_the_balance(self) -> None:
        shots = deltas(shots=4, shots_on_target=4)
        emphasised = WeightSet.from_preset("pi1", "Shots emphasized")
        assert raw_pressure(shots, emphasised) > raw_pressure(shots, DEFAULTS)


class TestGameState:
    def test_level_is_neutral(self) -> None:
        assert game_state_modifier(1, 1) == 1.0

    def test_chasing_counts_for_more_than_leading(self) -> None:
        assert game_state_modifier(0, 1) > 1.0 > game_state_modifier(1, 0)

    def test_a_bigger_lead_discounts_further(self) -> None:
        assert game_state_modifier(3, 0) < game_state_modifier(1, 0)

    def test_two_down_is_worth_slightly_less_than_one_down(self) -> None:
        """Two behind is a bigger hill, so the signal is trusted marginally less."""
        assert game_state_modifier(0, 2) < game_state_modifier(0, 1)


class TestEvaluate:
    def test_activity_produces_pressure(self) -> None:
        result = evaluate(busy_timeline(home={"shots_on_target": 3, "corners": 2}))
        assert result is not None
        assert result.home.value > 0
        assert result.away.value == 0

    def test_teams_are_scored_independently(self) -> None:
        result = evaluate(busy_timeline(home={"shots_on_target": 4}, away={"shots_on_target": 1}))
        assert result is not None
        assert result.home.value > result.away.value

    def test_the_scoreline_shapes_the_reading(self) -> None:
        timeline = busy_timeline(home={"shots_on_target": 3})

        chasing = evaluate(timeline, home_goals=0, away_goals=1)
        leading = evaluate(timeline, home_goals=1, away_goals=0)

        assert chasing is not None and leading is not None
        assert chasing.home.value > leading.home.value

    def test_the_contributing_factors_are_reported(self) -> None:
        result = evaluate(
            busy_timeline(end_minute=80, home={"shots_on_target": 3}),
            home_goals=0,
            away_goals=1,
        )
        assert result is not None
        assert result.home.game_state_modifier == pytest.approx(1.15)
        assert result.home.shots == 3

    def test_no_clock_boost(self) -> None:
        """The time-of-match multiplier was removed: the same window reads the same late."""
        early = evaluate(busy_timeline(start_minute=30, end_minute=40, home={"shots_on_target": 3}))
        late = evaluate(busy_timeline(start_minute=70, end_minute=80, home={"shots_on_target": 3}))
        assert early is not None and late is not None
        assert early.home.value > 0
        assert early.home.value == pytest.approx(late.home.value)

    def test_pressure_is_capped_after_the_modifiers(self) -> None:
        """A maxed raw score times a chasing team's 1.15 must still land at 100."""
        result = evaluate(
            busy_timeline(end_minute=80, home={"shots_on_target": 99, "shots_off_target": 99}),
            home_goals=0,
            away_goals=1,
        )
        assert result is not None
        assert result.home.raw == MAX_VALUE
        assert result.home.value == MAX_VALUE

    def test_window_bounds_are_reported(self) -> None:
        result = evaluate(busy_timeline(start_minute=12, end_minute=20))
        assert result is not None
        assert result.window_start_minute == 12
        assert result.window_end_minute == 20

    def test_team_lookup_by_side(self) -> None:
        result = evaluate(busy_timeline(home={"shots_on_target": 1}))
        assert result is not None
        assert result.team(Side.HOME) is result.home
        assert isinstance(result.team(Side.AWAY), TeamPI1)


class TestNoReading:
    """None means no reading, not a reading of zero pressure."""

    def test_a_match_younger_than_the_minimum(self) -> None:
        timeline = timeline_from({1: {}, 2: {}}, current_minute=2)
        assert timeline.current_minute < MINIMUM_MINUTE
        assert evaluate(timeline) is None

    def test_a_partial_window_is_still_a_reading(self) -> None:
        """The ten-minute window must not blank the first ten minutes of a match."""
        result = evaluate(busy_timeline(start_minute=1, end_minute=6, home={"corners": 2}))
        assert result is not None
        assert result.home.value > 0

    def test_current_minute_never_recorded(self) -> None:
        assert evaluate(timeline_from({10: {}, 11: {}}, current_minute=40)) is None

    def test_no_earlier_minute_at_all(self) -> None:
        assert evaluate(timeline_from({20: {}}, current_minute=20)) is None

    def test_a_stale_snapshot_is_still_used_within_the_fallback(self) -> None:
        """A gap in polling degrades the reading rather than dropping it."""
        result = evaluate(
            timeline_from(
                {28: {"home": {}}, 40: {"home": {"shots_on_target": 3}}}, current_minute=40
            )
        )
        assert result is not None
        assert result.window_start_minute == 28


class TestPeriodClamp:
    def test_a_window_after_the_interval_excludes_the_first_half(self) -> None:
        """The ten-minute lookback must not count first-half events as current."""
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
        assert result.window_start_minute == 51, "window reached back across half-time"

    def test_the_clamp_lifts_once_the_half_is_underway(self) -> None:
        timeline = timeline_from({m: {"home": {}} for m in range(51, 71)}, current_minute=70)
        result = evaluate(timeline)

        assert result is not None
        assert result.window_start_minute == 60
