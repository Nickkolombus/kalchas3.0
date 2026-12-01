"""Recent signals for matches already archived out of the live tables."""

from __future__ import annotations

from datetime import UTC, datetime

from kalchas_api.signals import confirmed_at, stored_alert_signal


def test_stored_confirmed_outcome_is_used() -> None:
    row = {
        "team": "away",
        "outcome_state": "Confirmed",
        "outcome_detail": {"kind": "confirmed", "scoring_side": "away", "goal_minute": 85},
    }
    signal = stored_alert_signal(row)
    assert signal is not None
    assert signal.state == "Confirmed"
    assert signal.kind == "confirmed"
    assert signal.scoring_side == "away"
    assert signal.goal_minute == 85


def test_counter_scored_gets_opponent_side() -> None:
    row = {
        "team": "home",
        "outcome_state": "Expired",
        "outcome_detail": {"kind": "counter_scored", "goal_minute": 70},
    }
    signal = stored_alert_signal(row)
    assert signal is not None
    assert signal.state == "Expired"
    assert signal.opponent_side == "away"


def test_no_stored_outcome_falls_through() -> None:
    assert stored_alert_signal({"team": "home"}) is None
    assert stored_alert_signal({"outcome_state": "Pending"}) is None


def test_confirmed_at_only_for_a_settled_goal() -> None:
    at = datetime(2026, 12, 1, 22, 41, tzinfo=UTC)
    settled = {"outcome_state": "Confirmed", "outcome_at": at}
    assert confirmed_at(settled, "confirmed") == at.isoformat()
    # The strip can read a goal before the scanner settles it: no time yet.
    assert confirmed_at({"outcome_state": None, "outcome_at": None}, "confirmed") is None
    assert confirmed_at({"outcome_state": "Expired", "outcome_at": at}, "no_goal") is None
    assert confirmed_at({"outcome_state": "Expired", "outcome_at": at}, "counter_scored") is None
