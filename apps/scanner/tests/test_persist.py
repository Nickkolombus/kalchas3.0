"""Scanner persistence + hydrate smoke tests."""

from __future__ import annotations

import time

from kalchas_football import LiveMatch
from kalchas_scanner.persist import MemoryMatchPersist
from kalchas_scanner.store import MinuteStore


def test_store_seeds_history_and_reports_has() -> None:
    store = MinuteStore()
    assert not store.has("m1")
    store.seed_history(
        "m1",
        {
            "10": {
                "shots_on_target": {"home": 1, "away": 0},
                "goals": {"home": 0, "away": 0},
            }
        },
    )
    assert store.has("m1")
    tl = store.timeline("m1", 10)
    assert tl is not None
    assert 10 in tl.minutes


def test_memory_persist_round_trip() -> None:
    persist = MemoryMatchPersist()
    block = {
        "shots_on_target": {"home": 2, "away": 1},
        "goals": {"home": 1, "away": 0},
    }
    persist.save_minute(
        match_id="99",
        home_team="Home",
        away_team="Away",
        home_team_id=1,
        away_team_id=2,
        league_name="Test",
        status_short="1H",
        home_score=1,
        away_score=0,
        minute=22,
        minute_block=block,
        league_id=152,
    )
    history = persist.load_history("99")
    assert history["22"]["shots_on_target"]["home"] == 2
    assert persist.matches["99"]["minute"] == 22
    assert persist.matches["99"]["league_id"] == 152


def test_process_match_persists_and_hydrates(monkeypatch) -> None:
    from kalchas_scanner.loop import Scanner
    from kalchas_scanner.outbox import MemoryAlertSink

    class FakeClient:
        def get_fixture_statistics(self, match_id: str):
            return {
                "home_team": {
                    "on_target": 2,
                    "off_target": 3,
                    "corners": 1,
                    "attacks": 10,
                    "dangerous_attacks": 4,
                },
                "away_team": {
                    "on_target": 0,
                    "off_target": 1,
                    "corners": 0,
                    "attacks": 3,
                    "dangerous_attacks": 1,
                },
            }

        def get_fixture_events(self, match_id: str):
            return {}

        def get_live_fixtures(self):
            return []

    persist = MemoryMatchPersist()
    # Pre-seed so hydrate path is exercised on a fresh store
    persist.save_minute(
        match_id="42",
        home_team="A",
        away_team="B",
        home_team_id=1,
        away_team_id=2,
        league_name="L",
        status_short="1H",
        home_score=0,
        away_score=0,
        minute=20,
        minute_block={
            "shots_on_target": {"home": 1, "away": 0},
            "goals": {"home": 0, "away": 0},
        },
    )

    scanner = Scanner(
        client=FakeClient(),  # type: ignore[arg-type]
        sink=MemoryAlertSink(),
        persist=persist,
    )
    monkeypatch.setattr(
        "kalchas_scanner.loop.evaluate_match",
        lambda *args, **kwargs: [],
    )

    match = LiveMatch(
        match_id="42",
        home_team="A",
        away_team="B",
        home_team_id=1,
        away_team_id=2,
        minute=25,
        home_score=1,
        away_score=0,
        status_short="1H",
        league_name="L",
    )
    scanner.process_match(match)
    assert scanner.store.has("42")
    assert "20" in scanner.store._histories["42"]  # hydrated
    assert "25" in persist.histories["42"]  # new minute written


def test_process_match_uses_embedded_stats_without_extra_request(monkeypatch) -> None:
    from kalchas_scanner.loop import Scanner
    from kalchas_scanner.outbox import MemoryAlertSink

    class NoStatsCallClient:
        def get_fixture_statistics(self, match_id: str):
            raise AssertionError("embedded stats present; get_statistics must not be called")

        def get_fixture_events(self, match_id: str):
            return {}

        def get_live_fixtures(self):
            return []

    persist = MemoryMatchPersist()
    scanner = Scanner(
        client=NoStatsCallClient(),  # type: ignore[arg-type]
        sink=MemoryAlertSink(),
        persist=persist,
    )
    monkeypatch.setattr("kalchas_scanner.loop.evaluate_match", lambda *a, **k: [])

    raw = {
        "match_id": "7",
        "match_hometeam_name": "A",
        "match_awayteam_name": "B",
        "goalscorer": [{"time": "12", "home_scorer": "Scorer", "away_scorer": ""}],
        "cards": [{"time": "25", "home_fault": "", "away_fault": "Booked", "card": "yellow card"}],
        "statistics": [
            {"type": "Attacks", "home": "40", "away": "30"},
            {"type": "Dangerous Attacks", "home": "18", "away": "9"},
            {"type": "On Target", "home": "3", "away": "1"},
            {"type": "Off Target", "home": "4", "away": "2"},
            {"type": "Shots Off Goal", "home": "2", "away": "1"},
            {"type": "Corners", "home": "5", "away": "1"},
            {"type": "Ball Possession", "home": "61%", "away": "39%"},
        ],
    }
    match = LiveMatch(
        match_id="7",
        home_team="A",
        away_team="B",
        home_team_id=1,
        away_team_id=2,
        minute=30,
        home_score=0,
        away_score=0,
        status_short="1H",
        league_name="L",
        raw=raw,
    )
    scanner.process_match(match)
    block = persist.histories["7"]["30"]
    assert block["dangerous_attacks"] == {"home": 18, "away": 9}
    assert block["shots_off_target"] == {"home": 4, "away": 2}
    assert block["possession"] == {"home": 61, "away": 39}
    assert [event["event_type"] for event in persist.events["7"]] == ["goal", "card"]


def test_alert_payload_includes_live_stats(monkeypatch) -> None:
    from kalchas_core.match import Side
    from kalchas_core.runner import AlertCandidate
    from kalchas_scanner.loop import Scanner
    from kalchas_scanner.outbox import MemoryAlertSink

    class NoStatsCallClient:
        def get_fixture_statistics(self, match_id: str):
            raise AssertionError("embedded stats present; get_statistics must not be called")

        def get_fixture_events(self, match_id: str):
            return {}

        def get_live_fixtures(self):
            return []

    persist = MemoryMatchPersist()
    sink = MemoryAlertSink()
    scanner = Scanner(
        client=NoStatsCallClient(),  # type: ignore[arg-type]
        sink=sink,
        persist=persist,
    )
    scanner._odds_by_match["8"] = {"home": 2.1, "draw": 3.2, "away": 3.4}
    monkeypatch.setattr(
        "kalchas_scanner.loop.evaluate_match",
        lambda *a, **k: [AlertCandidate(4, "delta_5min", Side.HOME, 5.5, {})],
    )
    raw = {
        "match_id": "8",
        "match_hometeam_name": "A",
        "match_awayteam_name": "B",
        "cards": [{"time": "25", "home_fault": "", "away_fault": "Booked", "card": "yellow card"}],
        "statistics": [
            {"type": "Attacks", "home": "40", "away": "30"},
            {"type": "Dangerous Attacks", "home": "18", "away": "9"},
            {"type": "On Target", "home": "3", "away": "1"},
            {"type": "Off Target", "home": "4", "away": "2"},
            {"type": "Corners", "home": "5", "away": "1"},
            {"type": "Ball Possession", "home": "61%", "away": "39%"},
        ],
    }
    match = LiveMatch(
        match_id="8",
        home_team="A",
        away_team="B",
        home_team_id=1,
        away_team_id=2,
        minute=30,
        home_score=0,
        away_score=0,
        status_short="1H",
        league_name="L",
        raw=raw,
    )
    emitted = scanner.process_match(match)
    assert len(emitted) == 1
    payload = emitted[0]
    assert payload["league"] == "L"
    assert payload["sot"] == {"home": 3, "away": 1}
    assert payload["sofft"] == {"home": 4, "away": 2}
    assert payload["corners"] == {"home": 5, "away": 1}
    assert payload["attacks"] == {"home": 40, "away": 30}
    assert payload["da"] == {"home": 18, "away": 9}
    assert payload["possession"] == {"home": 61, "away": 39}
    assert payload["yc"] == {"home": 0, "away": 1}
    assert payload["rc"] == {"home": 0, "away": 0}
    assert payload["odds"]["home"] == 2.1
    assert payload["odds"]["kickoff"]["away"] == 3.4
    assert sink.items[0]["sot"] == payload["sot"]
    assert "omega" not in payload["board"]
    assert "kscore" in payload["board"]
    assert "sweet_spot" in payload
    assert payload["tslg_home"] is None or isinstance(payload["tslg_home"], int)


def test_pressure_index_payload_includes_last_10min(monkeypatch) -> None:
    from kalchas_core.match import Side
    from kalchas_core.runner import AlertCandidate
    from kalchas_scanner.loop import Scanner
    from kalchas_scanner.outbox import MemoryAlertSink

    class NoStatsCallClient:
        def get_fixture_statistics(self, match_id: str):
            raise AssertionError("embedded stats present; get_statistics must not be called")

        def get_fixture_events(self, match_id: str):
            return {}

        def get_live_fixtures(self):
            return []

    persist = MemoryMatchPersist()
    persist.save_minute(
        match_id="10",
        home_team="A",
        away_team="B",
        home_team_id=1,
        away_team_id=2,
        league_name="L",
        status_short="2H",
        home_score=1,
        away_score=1,
        minute=74,
        minute_block={
            "shots_on_target": {"home": 7, "away": 1},
            "shots_off_target": {"home": 4, "away": 4},
            "dangerous_attacks": {"home": 70, "away": 40},
            "corners": {"home": 10, "away": 3},
            "possession": {"home": 55, "away": 45},
            "attacks": {"home": 80, "away": 50},
        },
        league_id=1,
    )
    scanner = Scanner(
        client=NoStatsCallClient(),  # type: ignore[arg-type]
        sink=MemoryAlertSink(),
        persist=persist,
    )
    monkeypatch.setattr(
        "kalchas_scanner.loop.evaluate_match",
        lambda *a, **k: [AlertCandidate(2, "pressure_index", Side.HOME, 82.0, {})],
    )
    match = LiveMatch(
        match_id="10",
        home_team="A",
        away_team="B",
        home_team_id=1,
        away_team_id=2,
        minute=84,
        home_score=1,
        away_score=1,
        status_short="2H",
        league_name="L",
        raw={
            "match_id": "10",
            "match_hometeam_name": "A",
            "match_awayteam_name": "B",
            "statistics": [
                {"type": "Attacks", "home": "100", "away": "60"},
                {"type": "Dangerous Attacks", "home": "82", "away": "44"},
                {"type": "On Target", "home": "10", "away": "2"},
                {"type": "Off Target", "home": "6", "away": "5"},
                {"type": "Corners", "home": "13", "away": "4"},
                {"type": "Ball Possession", "home": "57%", "away": "43%"},
            ],
        },
    )
    emitted = scanner.process_match(match)
    assert len(emitted) == 1
    window = emitted[0]["last_10min"]
    assert window["start"] == 74
    assert window["end"] == 84
    assert window["sot"] == {"home": 3, "away": 1}
    assert window["sofft"] == {"home": 2, "away": 1}
    assert window["da"] == {"home": 12, "away": 4}
    assert window["corners"] == {"home": 3, "away": 1}
    assert emitted[0]["sot"] == {"home": 10, "away": 2}


def test_process_match_persists_lineup_before_min_minute_without_extra_http() -> None:
    from kalchas_scanner.loop import Scanner
    from kalchas_scanner.outbox import MemoryAlertSink

    class NoExtraClient:
        def get_fixture_statistics(self, match_id: str):
            raise AssertionError("live row has stats; get_statistics must not be called")

        def get_fixture_events(self, match_id: str):
            raise AssertionError("live row has events; get_events must not be called")

        def get_live_fixtures(self):
            return []

    persist = MemoryMatchPersist()
    scanner = Scanner(
        client=NoExtraClient(),  # type: ignore[arg-type]
        sink=MemoryAlertSink(),
        persist=persist,
    )
    raw = {
        "match_id": "3",
        "lineup": {
            "home": {
                "starting_lineups": [
                    {"lineup_player": "Home GK", "lineup_number": "1", "lineup_position": "1"}
                ],
                "coach": [{"lineup_player": "Home Coach"}],
            },
            "away": {"starting_lineups": [], "substitutes": []},
        },
        "substitutions": {
            "home": [{"time": "1", "substitution": "Out | In"}],
        },
        "statistics": [
            {"type": "Attacks", "home": "8", "away": "4"},
            {"type": "Dangerous Attacks", "home": "3", "away": "1"},
            {"type": "On Target", "home": "1", "away": "0"},
        ],
        "goalscorer": [],
        "cards": [],
    }
    match = LiveMatch(
        match_id="3",
        home_team="A",
        away_team="B",
        home_team_id=1,
        away_team_id=2,
        minute=3,
        home_score=0,
        away_score=0,
        status_short="1H",
        league_name="L",
        raw=raw,
    )
    assert scanner.process_match(match) == []
    assert (
        persist.matches["3"]["lineup"]["home"]["starting_lineups"][0]["lineup_player"] == "Home GK"
    )
    assert persist.histories["3"]["3"]["dangerous_attacks"] == {"home": 3, "away": 1}


def test_process_match_persists_country_and_cached_odds_without_get_odds() -> None:
    from kalchas_scanner.loop import Scanner
    from kalchas_scanner.outbox import MemoryAlertSink

    class NoOddsCallClient:
        def get_fixture_statistics(self, match_id: str):
            return {"home_team": {}, "away_team": {}}

        def get_fixture_events(self, match_id: str):
            return {}

        def get_live_fixtures(self):
            return []

        def get_odds_1x2_today(self):
            raise AssertionError("per-match path must use the cache, not get_odds")

    persist = MemoryMatchPersist()
    scanner = Scanner(
        client=NoOddsCallClient(),  # type: ignore[arg-type]
        sink=MemoryAlertSink(),
        persist=persist,
    )
    scanner._odds_by_match = {"9": {"home": 2.1, "draw": 3.2, "away": 3.4}}
    now = time.monotonic()
    scanner._odds_fetched_at = now
    scanner._live_odds_fetched_at = now
    match = LiveMatch(
        match_id="9",
        home_team="A",
        away_team="B",
        home_team_id=1,
        away_team_id=2,
        minute=20,
        home_score=0,
        away_score=0,
        status_short="1H",
        league_name="J-League Cup",
        country_name="Japan",
        country_logo="https://apiv3.apifootball.com/badges/logo_country/3_japan.png",
        raw={"statistics": [{"type": "On Target", "home": "1", "away": "0"}]},
    )
    scanner.process_match(match)
    stored = persist.matches["9"]
    assert stored["country_name"] == "Japan"
    assert stored["odds"]["home"] == 2.1
    assert stored["odds"]["kickoff"]["draw"] == 3.2
    assert "live" not in stored["odds"]


def test_process_match_keeps_team_badges_on_clock_persist(monkeypatch) -> None:
    from kalchas_scanner.loop import Scanner, ScannerConfig
    from kalchas_scanner.outbox import MemoryAlertSink

    class NoStatsCallClient:
        def get_fixture_statistics(self, match_id: str):
            raise AssertionError("stats HTTP budget spent; get_statistics must not be called")

        def get_fixture_events(self, match_id: str):
            return {}

        def get_live_fixtures(self):
            return []

    persist = MemoryMatchPersist()
    scanner = Scanner(
        client=NoStatsCallClient(),  # type: ignore[arg-type]
        sink=MemoryAlertSink(),
        persist=persist,
        config=ScannerConfig(max_stats_http_per_cycle=0),
    )
    monkeypatch.setattr("kalchas_scanner.loop.evaluate_match", lambda *a, **k: [])
    badge_home = "https://apiv3.apifootball.com/badges//2222_puerto-montt.jpg"
    badge_away = "https://apiv3.apifootball.com/badges/553_colo-colo.jpg"
    first = LiveMatch(
        match_id="860018",
        home_team="D. Puerto Montt",
        away_team="Colo Colo",
        home_team_id=2222,
        away_team_id=553,
        minute=12,
        home_score=0,
        away_score=0,
        status_short="1H",
        home_team_logo=badge_home,
        away_team_logo=badge_away,
        raw={
            "team_home_badge": badge_home,
            "team_away_badge": badge_away,
        },
    )
    scanner.process_match(first)
    later = LiveMatch(
        match_id="860018",
        home_team="D. Puerto Montt",
        away_team="Colo Colo",
        home_team_id=2222,
        away_team_id=553,
        minute=13,
        home_score=0,
        away_score=0,
        status_short="1H",
    )
    scanner.process_match(later)
    stored = persist.matches["860018"]
    assert stored["home_team_logo"] == "https://apiv3.apifootball.com/badges/2222_puerto-montt.jpg"
    assert stored["away_team_logo"] == badge_away
    assert stored["minute"] == 13


def test_run_once_refreshes_odds_cache_once() -> None:
    from kalchas_scanner.loop import Scanner, ScannerConfig
    from kalchas_scanner.outbox import MemoryAlertSink

    calls = {"odds": 0}

    class EmptyLiveClient:
        def get_odds_1x2_today(self):
            calls["odds"] += 1
            return {"1": {"home": 1.9, "away": 4.0}}

        def get_live_fixtures(self):
            return []

    scanner = Scanner(
        client=EmptyLiveClient(),  # type: ignore[arg-type]
        sink=MemoryAlertSink(),
        persist=MemoryMatchPersist(),
        config=ScannerConfig(odds_refresh_sec=600),
    )
    scanner.run_once()
    scanner.run_once()
    assert calls["odds"] == 1
    assert scanner._odds_by_match["1"]["home"] == 1.9


def test_odds_cache_keeps_kickoff_when_refresh_returns_empty() -> None:
    from kalchas_scanner.loop import Scanner, ScannerConfig
    from kalchas_scanner.outbox import MemoryAlertSink

    calls = {"odds": 0}

    class EmptyThenGone:
        def get_odds_1x2_today(self):
            calls["odds"] += 1
            if calls["odds"] == 1:
                return {"1": {"home": 1.9, "away": 4.0}}
            return {}

        def get_live_fixtures(self):
            return []

    scanner = Scanner(
        client=EmptyThenGone(),  # type: ignore[arg-type]
        sink=MemoryAlertSink(),
        persist=MemoryMatchPersist(),
        config=ScannerConfig(odds_refresh_sec=0),
    )
    scanner.run_once()
    scanner.run_once()
    assert calls["odds"] == 2
    assert scanner._odds_by_match["1"]["home"] == 1.9


def test_process_match_refreshes_odds_and_persists_live_1x2() -> None:
    from kalchas_scanner.loop import Scanner
    from kalchas_scanner.outbox import MemoryAlertSink

    class OddsClient:
        def get_odds_1x2_today(self):
            return {"12": {"home": 2.2, "draw": 3.1, "away": 3.4}}

        def get_live_odds_1x2(self):
            return {"12": {"home": 1.7, "draw": 3.6, "away": 5.0}}

        def get_live_fixtures(self):
            return []

        def get_fixture_statistics(self, match_id: str):
            return {"home_team": {}, "away_team": {}}

        def get_fixture_events(self, match_id: str):
            return {}

    persist = MemoryMatchPersist()
    scanner = Scanner(
        client=OddsClient(),  # type: ignore[arg-type]
        sink=MemoryAlertSink(),
        persist=persist,
    )
    match = LiveMatch(
        match_id="12",
        home_team="A",
        away_team="B",
        home_team_id=1,
        away_team_id=2,
        minute=20,
        home_score=0,
        away_score=0,
        status_short="1H",
        league_name="L",
        raw={"statistics": [{"type": "On Target", "home": "1", "away": "0"}]},
    )
    scanner.process_match(match)
    stored = persist.matches["12"]["odds"]
    assert stored["home"] == 2.2
    assert stored["kickoff"]["away"] == 3.4
    live = dict(stored["live"])
    assert live.pop("fetched_at")
    assert live == {"home": 1.7, "draw": 3.6, "away": 5.0}


class _LiveOddsFeed:
    """Bundle client whose snapshot the test swaps between refreshes."""

    def __init__(self, odds: dict, clocks: dict | None = None) -> None:
        self.odds = odds
        self.clocks = clocks or {}
        self.fail = False

    def get_odds_1x2_today(self):
        return {}

    def get_live_odds_comments_bundle(self):
        if self.fail:
            raise RuntimeError("provider down")
        return self.odds, self.clocks, set()


def _scanner_on(feed: _LiveOddsFeed):
    from kalchas_scanner.loop import Scanner, ScannerConfig
    from kalchas_scanner.outbox import MemoryAlertSink

    return Scanner(
        client=feed,  # type: ignore[arg-type]
        sink=MemoryAlertSink(),
        persist=MemoryMatchPersist(),
        config=ScannerConfig(live_odds_refresh_sec=0),
    )


def test_live_odds_are_stamped_with_fetch_time_and_feed_minute() -> None:
    from datetime import UTC, datetime

    from kalchas_core.runner import live_home_away_odds

    feed = _LiveOddsFeed({"7": {"home": 3.1, "draw": 2.05, "away": 4.75}}, clocks={"7": 68})
    scanner = _scanner_on(feed)
    before = datetime.now(UTC).replace(microsecond=0)
    scanner._refresh_live_odds_cache()
    payload = scanner._odds_payload("7")
    assert payload is not None
    live = payload["live"]
    assert live["minute"] == 68
    assert datetime.fromisoformat(live["fetched_at"]) >= before
    assert live_home_away_odds(payload) == (3.1, 4.75)


def test_match_missing_from_the_next_feed_snapshot_loses_its_live_line() -> None:
    """The cache used to only add, so a match whose 1X2 left the feed kept
    its last price for the rest of the game (Bodo/Glimt v Lille, alert 11689)."""
    feed = _LiveOddsFeed(
        {
            "7": {"home": 11.0, "draw": 1.055, "away": 17.0},
            "8": {"home": 2.0, "draw": 3.2, "away": 3.9},
        }
    )
    scanner = _scanner_on(feed)
    scanner._refresh_live_odds_cache()
    assert scanner._odds_payload("7")["live"]["draw"] == 1.055
    feed.odds = {"8": {"home": 1.9, "draw": 3.3, "away": 4.1}}
    scanner._refresh_live_odds_cache()
    assert scanner._odds_payload("7") is None
    assert scanner._odds_payload("8")["live"]["home"] == 1.9


def test_live_line_ages_out_when_refreshes_keep_failing() -> None:
    feed = _LiveOddsFeed({"7": {"home": 3.1, "draw": 2.05, "away": 4.75}})
    scanner = _scanner_on(feed)
    scanner._refresh_live_odds_cache()
    assert scanner._odds_payload("7") is not None
    feed.fail = True
    scanner._refresh_live_odds_cache()
    # Still young: the last snapshot is usable.
    assert scanner._odds_payload("7") is not None
    # Make it older than the limit; the payload (and so alerts, match rows
    # and the live_odds condition) must stop carrying it.
    scanner._live_odds_by_match["7"]["fetched_at"] = "2026-11-03T20:00:00+00:00"
    assert scanner._odds_payload("7") is None


def test_process_match_fills_stoppage_from_comment_clock() -> None:
    from kalchas_scanner.loop import Scanner
    from kalchas_scanner.outbox import MemoryAlertSink

    class ClockClient:
        def get_odds_1x2_today(self):
            return {}

        def get_live_odds_comments_bundle(self):
            return {}, {"12": 92}

        def get_live_fixtures(self):
            return []

        def get_fixture_statistics(self, match_id: str):
            return {"home_team": {}, "away_team": {}}

        def get_fixture_events(self, match_id: str):
            return {}

    persist = MemoryMatchPersist()
    scanner = Scanner(
        client=ClockClient(),  # type: ignore[arg-type]
        sink=MemoryAlertSink(),
        persist=persist,
    )
    match = LiveMatch(
        match_id="12",
        home_team="A",
        away_team="B",
        home_team_id=1,
        away_team_id=2,
        minute=90,
        home_score=1,
        away_score=0,
        status_short="2H",
        minute_display="90+",
        league_name="L",
        raw={},
    )
    scanner.process_match(match)
    stored = persist.matches["12"]
    assert stored["minute"] == 92
    assert stored["minute_display"] == "90+2"


def test_process_match_updates_clock_when_stats_http_budget_is_spent(monkeypatch) -> None:
    from kalchas_scanner.loop import Scanner, ScannerConfig
    from kalchas_scanner.outbox import MemoryAlertSink

    class NoStatsCallClient:
        def get_fixture_statistics(self, match_id: str):
            raise AssertionError("stats HTTP budget spent; get_statistics must not be called")

        def get_fixture_events(self, match_id: str):
            return {}

        def get_live_fixtures(self):
            return []

    persist = MemoryMatchPersist()
    scanner = Scanner(
        client=NoStatsCallClient(),  # type: ignore[arg-type]
        sink=MemoryAlertSink(),
        persist=persist,
        config=ScannerConfig(max_stats_http_per_cycle=0),
    )
    monkeypatch.setattr("kalchas_scanner.loop.evaluate_match", lambda *a, **k: [])
    match = LiveMatch(
        match_id="786889",
        home_team="Somalia",
        away_team="Ivory Coast",
        home_team_id=630,
        away_team_id=738,
        minute=58,
        home_score=0,
        away_score=0,
        status_short="2H",
        minute_display="90+",
        league_name="Africa Cup of Nations Qualification - Qualification",
    )
    assert scanner.process_match(match) == []
    header = persist.matches["786889"]
    assert header["minute"] == 58
    assert header["status_short"] == "2H"
    assert header["minute_display"] == "90+"


def test_process_match_persists_when_stats_http_hits_hourly_budget(monkeypatch) -> None:
    from kalchas_football import RateLimitBudgetExceeded
    from kalchas_scanner.loop import Scanner
    from kalchas_scanner.outbox import MemoryAlertSink

    class RateLimitedStatsClient:
        def get_fixture_statistics(self, match_id: str):
            raise RateLimitBudgetExceeded(3497.6)

        def get_fixture_events(self, match_id: str):
            return {}

        def get_live_fixtures(self):
            return []

    persist = MemoryMatchPersist()
    scanner = Scanner(
        client=RateLimitedStatsClient(),  # type: ignore[arg-type]
        sink=MemoryAlertSink(),
        persist=persist,
    )
    monkeypatch.setattr("kalchas_scanner.loop.evaluate_match", lambda *a, **k: [])
    match = LiveMatch(
        match_id="786889",
        home_team="Somalia",
        away_team="Ivory Coast",
        home_team_id=630,
        away_team_id=738,
        minute=75,
        home_score=0,
        away_score=0,
        status_short="2H",
        league_name="Africa Cup of Nations Qualification - Qualification",
    )
    assert scanner.process_match(match) == []
    header = persist.matches["786889"]
    assert header["minute"] == 75
    assert header["status_short"] == "2H"


def test_process_match_persists_finished_as_ft_without_zeroing_minute(monkeypatch) -> None:
    from kalchas_scanner.loop import Scanner
    from kalchas_scanner.outbox import MemoryAlertSink

    class MustNotCallClient:
        def get_fixture_statistics(self, match_id: str):
            raise AssertionError("Finished matches must not call get_statistics")

        def get_fixture_events(self, match_id: str):
            raise AssertionError("Finished matches must not call get_events")

        def get_live_fixtures(self):
            return []

    persist = MemoryMatchPersist()
    persist.save_minute(
        match_id="uxbridge",
        home_team="Uxbridge",
        away_team="Away",
        home_team_id=1,
        away_team_id=2,
        league_name="National League",
        status_short="2H",
        home_score=1,
        away_score=0,
        minute=90,
        minute_block={"shots_on_target": {"home": 3, "away": 1}},
    )
    scanner = Scanner(
        client=MustNotCallClient(),  # type: ignore[arg-type]
        sink=MemoryAlertSink(),
        persist=persist,
    )
    called = {"eval": 0}

    def _boom(*args: object, **kwargs: object) -> list:
        called["eval"] += 1
        raise AssertionError("Finished matches must not evaluate alerts")

    monkeypatch.setattr("kalchas_scanner.loop.evaluate_match", _boom)
    finished = LiveMatch(
        match_id="uxbridge",
        home_team="Uxbridge",
        away_team="Away",
        home_team_id=1,
        away_team_id=2,
        minute=0,
        home_score=1,
        away_score=0,
        status_short="FT",
        league_name="National League",
    )
    assert scanner.process_match(finished) == []
    header = persist.matches["uxbridge"]
    assert header["status_short"] == "FT"
    assert header["minute"] == 90
    assert called["eval"] == 0


def test_process_match_marks_full_time_from_comments(monkeypatch) -> None:
    from kalchas_scanner.loop import Scanner
    from kalchas_scanner.outbox import MemoryAlertSink

    class CommentClient:
        def get_odds_1x2_today(self):
            return {}

        def get_live_odds_comments_bundle(self):
            return {}, {}, {"12"}

        def get_live_fixtures(self):
            return []

        def get_fixture_statistics(self, match_id: str):
            raise AssertionError("Full-time matches must not call get_statistics")

        def get_fixture_events(self, match_id: str):
            raise AssertionError("Full-time matches must not call get_events")

    persist = MemoryMatchPersist()
    scanner = Scanner(
        client=CommentClient(),  # type: ignore[arg-type]
        sink=MemoryAlertSink(),
        persist=persist,
    )

    def _boom(*args: object, **kwargs: object) -> list:
        raise AssertionError("Full-time matches must not evaluate alerts")

    monkeypatch.setattr("kalchas_scanner.loop.evaluate_match", _boom)
    match = LiveMatch(
        match_id="12",
        home_team="A",
        away_team="B",
        home_team_id=1,
        away_team_id=2,
        minute=90,
        home_score=1,
        away_score=0,
        status_short="2H",
        minute_display="90+",
        league_name="L",
    )
    assert scanner.process_match(match) == []
    header = persist.matches["12"]
    assert header["status_short"] == "FT"
    assert header["minute"] == 90


def test_run_once_processes_every_live_match(monkeypatch) -> None:
    from kalchas_scanner.loop import Scanner, ScannerConfig
    from kalchas_scanner.outbox import MemoryAlertSink

    matches = [
        LiveMatch(
            match_id=str(i),
            home_team=f"H{i}",
            away_team=f"A{i}",
            home_team_id=i,
            away_team_id=i + 10,
            minute=10 + i,
            home_score=0,
            away_score=0,
            status_short="1H",
            league_name="L",
        )
        for i in range(3)
    ]

    class LiveClient:
        def get_odds_1x2_today(self):
            return {}

        def get_live_fixtures(self):
            return list(matches)

        def get_fixture_statistics(self, match_id: str):
            return {"home_team": {}, "away_team": {}}

        def get_fixture_events(self, match_id: str):
            return {}

    persist = MemoryMatchPersist()
    scanner = Scanner(
        client=LiveClient(),  # type: ignore[arg-type]
        sink=MemoryAlertSink(),
        persist=persist,
        config=ScannerConfig(max_stats_http_per_cycle=0),
    )
    monkeypatch.setattr("kalchas_scanner.loop.evaluate_match", lambda *a, **k: [])
    scanner.run_once()
    assert set(persist.matches) == {"0", "1", "2"}
    assert persist.matches["2"]["minute"] == 12


class _GoalOddsFeed(_LiveOddsFeed):
    def __init__(self, odds: dict, goals: dict) -> None:
        super().__init__(odds)
        self.goals = goals

    def get_live_odds_comments_bundle(self):
        return self.odds, self.clocks, set(), self.goals


def test_live_goal_odds_pick_next_goal_and_first_half_lines() -> None:
    line = {"over": 1.44, "under": 2.62, "updated_at": "2026-11-18 22:34:47"}
    feed = _GoalOddsFeed(
        {"7": {"home": 3.1, "draw": 2.05, "away": 4.75}},
        {
            "7": {
                "ft": {"1.5": line},
                "h1": {"1.5": line},
                "next_goal": {
                    "1": {"home": 1.8, "none": 10.0, "away": 2.2},
                    "2": {"home": 1.6, "none": 2.6, "away": 9.5},
                },
                "btts": {"yes": 2.2, "no": 1.6},
            }
        },
    )
    scanner = _scanner_on(feed)
    scanner._refresh_live_odds_cache()
    second_half = scanner._live_goal_odds("7", home_goals=0, away_goals=1, first_half=False)
    assert second_half is not None
    assert second_half["ft"] == {"1.5": line}
    assert "h1" not in second_half
    assert second_half["next_goal"] == {"goal": 2, "home": 1.6, "none": 2.6, "away": 9.5}
    assert second_half["btts"] == {"yes": 2.2, "no": 1.6}
    assert second_half["fetched_at"]
    first_half = scanner._live_goal_odds("7", home_goals=0, away_goals=0, first_half=True)
    assert first_half["h1"] == {"1.5": line}
    assert first_half["next_goal"]["goal"] == 1
    assert scanner._live_goal_odds("8", home_goals=0, away_goals=0, first_half=False) is None


def test_live_goal_odds_age_out_and_leave_with_the_feed() -> None:
    feed = _GoalOddsFeed({}, {"7": {"ft": {"0.5": {"over": 1.5, "under": 2.5}}}})
    scanner = _scanner_on(feed)
    scanner._refresh_live_odds_cache()
    assert scanner._live_goal_odds("7", home_goals=0, away_goals=0, first_half=False)
    scanner._live_goal_odds_by_match["7"]["fetched_at"] = "2026-11-03T20:00:00+00:00"
    assert scanner._live_goal_odds("7", home_goals=0, away_goals=0, first_half=False) is None
    feed.goals = {}
    scanner._refresh_live_odds_cache()
    assert scanner._live_goal_odds_by_match == {}


def test_three_part_bundle_still_works_without_goal_markets() -> None:
    feed = _LiveOddsFeed({"7": {"home": 3.1, "draw": 2.05, "away": 4.75}})
    scanner = _scanner_on(feed)
    scanner._refresh_live_odds_cache()
    assert scanner._odds_payload("7") is not None
    assert scanner._live_goal_odds("7", home_goals=0, away_goals=0, first_half=False) is None


def test_match_end_totals_read_half_time_and_ninety_minutes() -> None:
    from types import SimpleNamespace

    from kalchas_scanner.settle import match_end_totals

    raw = {
        "match_id": "9",
        "match_status": "After ET",
        "match_hometeam_score": "3",
        "match_awayteam_score": "2",
        "match_hometeam_ft_score": "2",
        "match_awayteam_ft_score": "2",
        "match_hometeam_halftime_score": "1",
        "match_awayteam_halftime_score": "0",
    }
    match = SimpleNamespace(raw=raw, status_short="AET", home_score=3, away_score=2)
    assert match_end_totals(match) == (1, 4)
    bare = SimpleNamespace(raw=None, status_short="FT", home_score=2, away_score=1)
    assert match_end_totals(bare) == (None, 3)
    extra_time = SimpleNamespace(raw=None, status_short="AET", home_score=3, away_score=2)
    assert match_end_totals(extra_time) == (None, None)


def test_graded_rows_use_the_stamped_bet_or_rebuild_it_from_stored_prices() -> None:
    from kalchas_core.over_bet import over_bets_for_alert
    from kalchas_scanner.settle import graded_over_bet_rows

    odds = {"ft": {"1.5": {"over": 1.7, "under": 2.1}, "0.5": {"over": 1.2, "under": 4.0}}}
    stamped = over_bets_for_alert(
        score="0-0", first_half=True, goal_odds=odds, first_half_mode="ht_o05"
    )
    rows = graded_over_bet_rows(
        [
            {"id": 1, "minute": 30, "score": "0-0", "over_bet": stamped},
            {"id": 2, "minute": 70, "score": "1-0", "over_bet": None, "live_goal_odds": odds},
        ],
        ht_total=0,
        ft_total=2,
    )
    first, second = rows
    assert first["primary_variant"] == "ht_o05"
    assert first["bets"]["ht_o05"]["won"] is False
    assert first["bets"]["ft_o15"]["won"] is True
    assert (first["ht_goals"], first["ft_goals"]) == (0, 2)
    assert second["primary_variant"] == "ft_o05"
    assert second["bets"]["ft_o05"] == {
        "period": "ft",
        "line": 1.5,
        "label": "Over 1.5 FT",
        "price": 1.7,
        "won": True,
    }


def test_minute_row_keeps_fresh_live_prices(monkeypatch) -> None:
    from datetime import UTC, datetime, timedelta

    from kalchas_scanner.loop import Scanner
    from kalchas_scanner.outbox import MemoryAlertSink

    class Client:
        def get_fixture_statistics(self, match_id: str):
            return {
                "home_team": {"on_target": 2, "off_target": 1},
                "away_team": {"on_target": 0, "off_target": 1},
            }

        def get_fixture_events(self, match_id: str):
            return {}

        def get_live_fixtures(self):
            return []

    persist = MemoryMatchPersist()
    scanner = Scanner(client=Client(), sink=MemoryAlertSink(), persist=persist)  # type: ignore[arg-type]
    monkeypatch.setattr("kalchas_scanner.loop.evaluate_match", lambda *a, **k: [])
    now = datetime.now(UTC).isoformat(timespec="seconds")
    scanner._live_odds_by_match = {"5": {"home": 1.5, "draw": 4.0, "away": 6.0, "fetched_at": now}}
    scanner._live_goal_odds_by_match = {
        "5": {"fetched_at": now, "ft": {"1.5": {"over": 1.7, "under": 2.1}}}
    }

    def match(minute: int) -> LiveMatch:
        return LiveMatch(
            match_id="5",
            home_team="A",
            away_team="B",
            home_team_id=1,
            away_team_id=2,
            minute=minute,
            home_score=1,
            away_score=0,
            status_short="2H",
            league_name="L",
        )

    scanner.process_match(match(60))
    assert persist.prices["5"]["60"] == {
        "x": [1.5, 4.0, 6.0],
        "ft": {"1.5": [1.7, 2.1]},
        "t": now,
    }

    old = (datetime.now(UTC) - timedelta(minutes=10)).isoformat(timespec="seconds")
    scanner._live_odds_by_match["5"]["fetched_at"] = old
    scanner._live_goal_odds_by_match["5"]["fetched_at"] = old
    scanner.process_match(match(61))
    assert "61" in persist.histories["5"]
    assert "61" not in persist.prices["5"]
