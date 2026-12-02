"""1H goal waits for its live first-half Over 0.5 price before it fires."""

from __future__ import annotations

from kalchas_core.runner import AlertCandidate
from kalchas_football import LiveMatch
from kalchas_scanner.loop import Scanner, fire_prices_from_rules, line_price
from kalchas_scanner.outbox import MemoryAlertSink
from kalchas_scanner.persist import MemoryMatchPersist

KEYS = {1: "rule_of_three", 9: "fh_goal"}


class _Client:
    def get_fixture_statistics(self, match_id: str):
        raise AssertionError("embedded stats present")

    def get_fixture_events(self, match_id: str):
        return {}

    def get_live_fixtures(self):
        return []


def _match(minute: int) -> LiveMatch:
    raw = {
        "match_id": "7",
        "match_hometeam_name": "Rangers",
        "match_awayteam_name": "Dundee Utd",
        "statistics": [
            {"type": "Dangerous Attacks", "home": "12", "away": "4"},
            {"type": "On Target", "home": "1", "away": "0"},
            {"type": "Off Target", "home": "2", "away": "1"},
            {"type": "Ball Possession", "home": "60%", "away": "40%"},
        ],
    }
    return LiveMatch(
        match_id="7",
        home_team="Rangers",
        away_team="Dundee Utd",
        home_team_id=1,
        away_team_id=2,
        minute=minute,
        home_score=0,
        away_score=0,
        status_short="1H",
        league_name="Premiership",
        raw=raw,
    )


def _scanner(monkeypatch, price: float | None) -> tuple[Scanner, MemoryAlertSink]:
    cand = AlertCandidate(9, "fh_goal", None, 82.8, {"first_half_chance": 82.8})
    monkeypatch.setattr("kalchas_scanner.loop.evaluate_match", lambda *a, **k: [cand])
    sink = MemoryAlertSink()
    scanner = Scanner(
        client=_Client(),  # type: ignore[arg-type]
        sink=sink,
        persist=MemoryMatchPersist(),
    )
    monkeypatch.setattr(scanner, "_refresh_tuning", lambda: None)
    scanner.fire_prices = {9: 1.78}
    from datetime import UTC, datetime

    stamp = datetime.now(UTC).isoformat(timespec="seconds")
    h1 = {"0.5": {"over": price, "under": 3.0}} if price is not None else {}
    scanner._live_goal_odds_by_match = {"7": {"h1": h1, "ft": {}, "fetched_at": stamp}}
    return scanner, sink


def test_fire_prices_only_for_price_triggered_strategies() -> None:
    rules = [
        {"strategy_slot": 9, "tips_min_price": 1.78},
        {"strategy_slot": 1, "tips_min_price": 1.5},
    ]
    assert fire_prices_from_rules(rules, KEYS) == {9: 1.78}
    assert fire_prices_from_rules([{"strategy_slot": 9, "tips_min_price": None}], KEYS) == {}
    assert fire_prices_from_rules([{"strategy_slot": 9, "tips_min_price": 1.0}], KEYS) == {}


def test_line_price_reads_goals_so_far_plus_half() -> None:
    odds = {"h1": {"0.5": {"over": 1.8}, "1.5": {"over": 3.2}}, "ft": {"1.5": {"over": 1.4}}}
    assert line_price(odds, goals=0, first_half=True) == 1.8
    assert line_price(odds, goals=1, first_half=True) == 3.2
    assert line_price(odds, goals=1, first_half=False) == 1.4
    assert line_price(None, goals=0, first_half=True) is None


def test_waits_below_the_fire_price(monkeypatch) -> None:
    scanner, _ = _scanner(monkeypatch, price=1.40)
    assert scanner.process_match(_match(18)) == []


def test_waits_without_a_price(monkeypatch) -> None:
    scanner, _ = _scanner(monkeypatch, price=None)
    assert scanner.process_match(_match(18)) == []


def test_fires_once_the_price_reaches_it(monkeypatch) -> None:
    scanner, _ = _scanner(monkeypatch, price=1.80)
    emitted = scanner.process_match(_match(27))
    assert len(emitted) == 1
    assert emitted[0]["live_goal_odds"]["h1"]["0.5"]["over"] == 1.80
