"""Alerts carry the league country's flag for the banner."""

from __future__ import annotations

from typing import Any

from kalchas_core.match import Side
from kalchas_core.runner import AlertCandidate
from kalchas_football import LiveMatch
from kalchas_scanner.loop import Scanner
from kalchas_scanner.outbox import MemoryAlertSink
from kalchas_scanner.persist import MemoryMatchPersist


class _Client:
    def get_fixture_statistics(self, match_id: str):
        return {}

    def get_fixture_events(self, match_id: str):
        return {}

    def get_live_fixtures(self):
        return []


def _fire(monkeypatch, country_logo: str) -> dict[str, Any]:
    def fake_evaluate(*args: Any, **kwargs: Any) -> list[AlertCandidate]:
        return [AlertCandidate(4, "delta_5min", Side.HOME, 5.5, {})]

    monkeypatch.setattr("kalchas_scanner.loop.evaluate_match", fake_evaluate)
    scanner = Scanner(
        client=_Client(),  # type: ignore[arg-type]
        sink=MemoryAlertSink(),
        persist=MemoryMatchPersist(),
    )
    match = LiveMatch(
        match_id="8",
        home_team="Jaen",
        away_team="Valencia",
        home_team_id=1,
        away_team_id=2,
        minute=62,
        home_score=0,
        away_score=1,
        status_short="2H",
        league_name="Copa del Rey",
        country_name="Spain",
        country_logo=country_logo,
        raw={"match_id": "8"},
    )
    emitted = scanner.process_match(match)
    assert len(emitted) == 1
    return emitted[0]


def test_alert_carries_the_country_flag(monkeypatch) -> None:
    payload = _fire(monkeypatch, "https://apiv3.apifootball.com/badges/logo_country/6_spain.png")
    assert (
        payload["country_logo"] == "https://apiv3.apifootball.com/badges/logo_country/6_spain.png"
    )


def test_alert_without_a_flag_says_none(monkeypatch) -> None:
    assert _fire(monkeypatch, "")["country_logo"] is None
