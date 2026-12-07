"""Watchlist API: reads the archive the scanner writes, never the provider."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from kalchas_api import watchlist
from kalchas_api.app import app

DAY = {
    "day": "2026-11-03",
    "built_at": "2026-11-02T20:00:00+00:00",
    "timezone": "+03:00",
    "partial": False,
    "matches": [
        {
            "match_id": "100",
            "kickoff": "2026-11-03T22:45:00+03:00",
            "league_key": "153:Championship",
            "home": {"name": "Norwich", "badge": None, "position": 4},
            "away": {"name": "Hull", "badge": None, "position": 17},
            "odds": {"home": 1.95, "draw": 3.6, "away": 3.9},
            "watch": "strong",
            "score": 0.6,
            "headline": "Both teams to score looks likely.",
            "reason": "Both teams scored in 8 of 10 and 7 of 10 of their last games.",
            "tags": [{"label": "Both score", "outcome": "landed"}],
            "result": {"status": "finished", "label": "FT", "home": 2, "away": 1, "pens": None},
            "outcome": "landed",
            "outcome_note": "Both teams scored.",
        }
    ],
    "leagues": [
        {
            "key": "153:Championship",
            "name": "Championship",
            "country": "England",
            "logo": None,
            "record": {"confirmed": 38, "settled": 57},
            "match_ids": ["100"],
        }
    ],
    "shortlist": ["100"],
    "overall_record": {"confirmed": 500, "settled": 860},
    "summary": {
        "matches": 1,
        "strong": 1,
        "look": 0,
        "finished": 1,
        "called_off": 0,
        "top": {"landed": 1, "settled": 1},
        "strong_tally": {"landed": 1, "settled": 1},
        "look_tally": {"landed": 0, "settled": 0},
    },
}


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("DATABASE_URL", "postgresql://test")
    monkeypatch.setattr("kalchas_db.watchlist.first_watchlist_day", lambda dsn: "2026-11-02")
    monkeypatch.setattr(watchlist, "board_today", lambda now=None: datetime(2026, 11, 3).date())
    return TestClient(app)


def test_resolve_day_uses_the_board_time_zone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FOOTBALL_TIMEZONE", "+03:00")
    late = datetime(2026, 11, 2, 22, 30, tzinfo=UTC)  # already 3 Nov in +03:00
    assert watchlist.resolve_day("today", late) == "2026-11-03"
    assert watchlist.resolve_day("tomorrow", late) == "2026-11-04"
    assert watchlist.resolve_day("2026-10-20", late) == "2026-10-20"
    for bad in ("2026-11-05", "yesterday", "2026-13-01"):
        with pytest.raises(HTTPException):
            watchlist.resolve_day(bad, late)


def test_day_list_is_served_from_the_archive(client: TestClient, monkeypatch) -> None:
    seen: list[str] = []

    def load(dsn: str, day: str) -> dict | None:
        seen.append(day)
        return DAY

    monkeypatch.setattr("kalchas_db.watchlist.load_watchlist_day", load)
    body = client.get("/api/watchlist/day/2026-11-03").json()
    assert seen == ["2026-11-03"]
    assert body["status"] == "ready"
    assert body["today"] == "2026-11-03" and body["first_day"] == "2026-11-02"
    row = body["matches"][0]
    assert row["result"]["home"] == 2 and row["outcome"] == "landed"
    assert body["summary"]["top"] == {"landed": 1, "settled": 1}


def test_our_hit_rates_are_never_served(client: TestClient, monkeypatch) -> None:
    monkeypatch.setattr("kalchas_db.watchlist.load_watchlist_day", lambda *a: DAY)
    body = client.get("/api/watchlist/day/tomorrow").json()
    assert "overall_record" not in body
    assert "record" not in body["leagues"][0]


def test_missing_days_say_preparing_or_none(client: TestClient, monkeypatch) -> None:
    monkeypatch.setattr("kalchas_db.watchlist.load_watchlist_day", lambda *a: None)
    assert client.get("/api/watchlist/day/today").json()["status"] == "preparing"
    assert client.get("/api/watchlist/day/2026-10-01").json()["status"] == "none"


def test_month_lists_each_day_with_its_tally(client: TestClient, monkeypatch) -> None:
    captured: list[tuple] = []

    def month(dsn: str, start, end) -> list[dict]:
        captured.append((start.isoformat(), end.isoformat()))
        return [{"day": "2026-11-03", "summary": DAY["summary"]}]

    monkeypatch.setattr("kalchas_db.watchlist.load_watchlist_month", month)
    body = client.get("/api/watchlist/month/2026-12").json()
    assert captured == [("2026-12-01", "2027-01-01")]
    assert body["days"][0]["summary"]["strong"] == 1
    assert client.get("/api/watchlist/month/2026-13").status_code == 404


def test_unknown_day_and_match(client: TestClient, monkeypatch) -> None:
    monkeypatch.setattr("kalchas_db.watchlist.load_watchlist_match", lambda *a: None)
    assert client.get("/api/watchlist/day/yesterday").status_code == 404
    assert client.get("/api/watchlist/match/100").status_code == 404
    assert client.get("/api/watchlist/match/abc").status_code == 404


def test_picks_lists_strong_watches_and_the_next_to_kick_off(
    client: TestClient, monkeypatch
) -> None:
    later = {
        **DAY["matches"][0],
        "match_id": "101",
        "kickoff": "2099-01-01T20:00:00+03:00",
        "result": None,
    }
    sooner = {**later, "match_id": "102", "kickoff": "2098-01-01T20:00:00+03:00"}
    quiet = {**later, "match_id": "103", "watch": "quiet"}
    look = {**later, "match_id": "104", "watch": "look", "kickoff": "2097-01-01T20:00:00+03:00"}
    played = {**DAY["matches"][0], "kickoff": "2020-01-01T20:00:00+03:00"}
    today = {**DAY, "matches": [played, later, sooner, quiet, look]}
    monkeypatch.setattr(
        "kalchas_db.watchlist.load_watchlist_day",
        lambda dsn, day: today if day == "2026-11-03" else None,
    )
    body = client.get("/api/watchlist/picks").json()
    assert [p["match_id"] for p in body["picks"]] == ["100", "101", "102", "104"]
    assert [p["watch"] for p in body["picks"]] == ["strong", "strong", "strong", "look"]
    # A worth a look kicking off first is still not the hero's next pick.
    assert body["next"]["match_id"] == "102"
    assert body["picks"][0]["tag"] == "Both score"
    assert body["picks"][0]["lead_side"] is None  # a row from before sides
    assert body["picks"][0]["outcome"] == "landed"


def test_picks_carry_the_first_half_marks(client: TestClient, monkeypatch) -> None:
    row = DAY["matches"][0]
    mark = {"chance": 0.83, "home": [8, 10], "away": [7, 10], "league_pct": 74, "h2h": None}
    marked = {**row, "match_id": "301", "watch": "quiet", "first_half": mark}
    below = {**row, "match_id": "302", "first_half": {**mark, "chance": 0.76}}
    priced = {**row, "match_id": "304", "first_half": {"chance": 0.9, "over_2_5": 1.2}}
    older = {**row, "match_id": "303"}  # built before the field existed
    yesterday = {**DAY, "matches": [{**marked, "match_id": "300"}]}
    today = {**DAY, "matches": [marked, below, older, priced]}
    monkeypatch.setattr(
        "kalchas_db.watchlist.load_watchlist_day",
        lambda dsn, day: today if day == "2026-11-03" else yesterday,
    )
    board_min: list[float | None] = [None]
    monkeypatch.setattr("kalchas_db.settings.first_half_board_min", lambda dsn: board_min[0])
    body = client.get("/api/watchlist/picks").json()
    expected = {"match_id": "301", **mark}
    # Blank setting: 80%. The old price-based chance (304) never marks.
    assert body["first_half"] == [{**expected, "match_id": "300"}, expected]
    # A quiet match carries the mark but is not a pick.
    assert "301" not in {p["match_id"] for p in body["picks"]}
    board_min[0] = 75.0
    body = client.get("/api/watchlist/picks").json()
    assert [m["match_id"] for m in body["first_half"]] == ["300", "301", "302"]


def test_live_scores_for_unsettled_matches_under_way(client: TestClient, monkeypatch) -> None:
    under_way = {
        **DAY["matches"][0],
        "match_id": "200",
        "kickoff": "2020-01-01T20:00:00+03:00",
        "result": None,
    }
    later = {**under_way, "match_id": "201", "kickoff": "2099-01-01T20:00:00+03:00"}
    day = {**DAY, "matches": [DAY["matches"][0], under_way, later]}
    asked: list[list[str]] = []

    def matches(dsn: str, ids: list[str]) -> dict:
        asked.append(ids)
        return {
            "200": {
                "status_short": "2H",
                "home_score": 1,
                "away_score": 0,
                "minute": 63,
                "minute_display": "63",
            }
        }

    monkeypatch.setattr("kalchas_db.watchlist.load_watchlist_day", lambda dsn, d: day)
    monkeypatch.setattr("kalchas_db.matches.get_matches_sync", matches)
    watchlist._live_scores.clear()
    body = client.get("/api/watchlist/live/2026-11-02").json()
    assert asked == [["200"]]  # settled and not-yet-started matches aren't looked up
    assert body["200"] == {
        "home": 1,
        "away": 0,
        "minute": 63,
        "display": "63",
        "status": "2H",
        "finished": False,
    }
