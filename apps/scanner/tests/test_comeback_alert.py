"""Comeback alerts are recorded with their result market, off the channels."""

from __future__ import annotations

from typing import Any

from kalchas_core.match import Side
from kalchas_core.runner import AlertCandidate
from kalchas_db.sync import delivery_status_for
from kalchas_football import LiveMatch
from kalchas_scanner.loop import Scanner
from kalchas_scanner.outbox import MemoryAlertSink
from kalchas_scanner.persist import MemoryMatchPersist


class _Client:
    def get_fixture_statistics(self, match_id: str):
        raise AssertionError("embedded stats present")

    def get_fixture_events(self, match_id: str):
        return {}

    def get_live_fixtures(self):
        return []


def _match() -> LiveMatch:
    raw = {
        "match_id": "9",
        "match_hometeam_name": "Borac",
        "match_awayteam_name": "Atalanta",
        "statistics": [
            {"type": "Dangerous Attacks", "home": "32", "away": "55"},
            {"type": "On Target", "home": "2", "away": "4"},
            {"type": "Off Target", "home": "0", "away": "16"},
            {"type": "Ball Possession", "home": "36%", "away": "64%"},
        ],
    }
    return LiveMatch(
        match_id="9",
        home_team="Borac",
        away_team="Atalanta",
        home_team_id=1,
        away_team_id=2,
        minute=87,
        home_score=2,
        away_score=1,
        status_short="2H",
        league_name="Conference League",
        raw=raw,
    )


def _fire(monkeypatch, candidate: AlertCandidate) -> dict[str, Any]:
    monkeypatch.setattr("kalchas_scanner.loop.evaluate_match", lambda *a, **k: [candidate])
    scanner = Scanner(
        client=_Client(),  # type: ignore[arg-type]
        sink=MemoryAlertSink(),
        persist=MemoryMatchPersist(),
    )
    scanner._odds_by_match["9"] = {"home": 5.5, "draw": 4.5, "away": 1.44}
    emitted = scanner.process_match(_match())
    assert len(emitted) == 1
    return emitted[0]


def test_comeback_alert_is_silent_and_carries_its_detail(monkeypatch) -> None:
    payload = _fire(
        monkeypatch, AlertCandidate(8, "comeback", Side.AWAY, 20.4, {"avoid_defeat_chance": 20.4})
    )
    assert payload["market"] == "avoid_defeat"
    assert payload["post"] is False
    assert delivery_status_for(payload) == "silent"
    assert "over_bet" not in payload
    assert payload["comeback"]["favourite_kickoff"] == 1.44
    assert payload["comeback"]["leader_kickoff"] == 5.5
    assert payload["comeback"]["avoid_defeat_chance"] == 20.4
    assert set(payload["pi1"]) == {"home", "away"}


def test_goal_strategy_alerts_still_post(monkeypatch) -> None:
    payload = _fire(monkeypatch, AlertCandidate(1, "rule_of_three", Side.AWAY, 1.8, {}))
    assert payload["market"] == "goal"
    assert "post" not in payload
    assert delivery_status_for(payload) == "pending"


def _first_half_match() -> LiveMatch:
    match = _match()
    return LiveMatch(
        match_id="9",
        home_team="Borac",
        away_team="Atalanta",
        home_team_id=1,
        away_team_id=2,
        minute=6,
        home_score=0,
        away_score=0,
        status_short="1H",
        league_name="Conference League",
        raw=match.raw,
    )


def test_first_half_goal_alert_is_a_match_bet_graded_on_ht_over_0_5(monkeypatch) -> None:
    candidate = AlertCandidate(
        9, "fh_goal", None, 83.0, {"first_half_chance": 83.0, "chance_left": 79.5}
    )
    monkeypatch.setattr("kalchas_scanner.loop.evaluate_match", lambda *a, **k: [candidate])
    scanner = Scanner(
        client=_Client(),  # type: ignore[arg-type]
        sink=MemoryAlertSink(),
        persist=MemoryMatchPersist(),
    )
    scanner.over_first_half_mode = "ft_o15"
    emitted = scanner.process_match(_first_half_match())
    assert len(emitted) == 1
    payload = emitted[0]
    assert payload["team"] is None
    assert payload["market"] == "goal"
    assert payload["first_half_goal"] == {"chance": 83.0, "chance_left": 79.5}
    # The admin's first-half choice is FT Over +1.5, but 1H goal's bet is HT Over 0.5.
    assert payload["over_bet"]["primary"] == "ht_o05"


def test_scanner_passes_the_watchlist_chance_to_the_runner(monkeypatch) -> None:
    seen: dict[str, Any] = {}

    def fake(*args, **kwargs):
        seen.update(kwargs)
        return []

    monkeypatch.setattr("kalchas_scanner.loop.evaluate_match", fake)
    scanner = Scanner(
        client=_Client(),  # type: ignore[arg-type]
        sink=MemoryAlertSink(),
        persist=MemoryMatchPersist(),
    )
    scanner._first_half_chances["9"] = 0.84
    scanner.process_match(_first_half_match())
    assert seen["first_half_goal_chance"] == 0.84
