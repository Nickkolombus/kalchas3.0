"""Goal before half-time from history: the teams', the league's and the
meetings' first halves (rebuilt 2026-12-07; until then it read the kick-off
Over 2.5 price)."""

from __future__ import annotations

import math

import pytest
from kalchas_core.watchlist import list_row, match_patterns
from kalchas_core.watchlist.first_half import (
    B0,
    B_H2H,
    B_HAS_H2H,
    B_LEAGUE,
    B_TEAM,
    first_half_mark,
    history_chance,
    mark_from_research,
    meetings_record,
)
from kalchas_core.watchlist.patterns import watch_score
from test_watchlist import both_score_teams, norms


def _logit(p: float) -> float:
    return math.log(p / (1 - p))


def test_formula_without_meetings() -> None:
    team = ((7 + 5 * 0.72) / 15 + (8 + 5 * 0.72) / 15) / 2
    z = B0 + B_TEAM * _logit(team) + B_LEAGUE * _logit(0.72)
    assert history_chance((7, 10), (8, 10), 0.72, None) == pytest.approx(1 / (1 + math.exp(-z)))


def test_meetings_count_from_three() -> None:
    base = history_chance((7, 10), (8, 10), 0.72, None)
    assert history_chance((7, 10), (8, 10), 0.72, (2, 2)) == base
    with_h2h = history_chance((7, 10), (8, 10), 0.72, (5, 5))
    z = (
        B0
        + B_TEAM * _logit(((7 + 3.6) / 15 + (8 + 3.6) / 15) / 2)
        + B_LEAGUE * _logit(0.72)
        + B_H2H * _logit(6 / 7)
        + B_HAS_H2H
    )
    assert with_h2h == pytest.approx(1 / (1 + math.exp(-z)))
    assert with_h2h is not None and base is not None and with_h2h > base


def test_better_records_read_higher() -> None:
    low = history_chance((4, 10), (5, 10), 0.65, (1, 5))
    mid = history_chance((7, 10), (7, 10), 0.72, None)
    high = history_chance((9, 10), (9, 10), 0.80, (5, 5))
    assert low is not None and mid is not None and high is not None
    assert low < mid < high
    assert 0.6 < mid < 0.8


def test_needs_both_teams_and_a_league_rate() -> None:
    assert history_chance((0, 0), (5, 10), 0.72, None) is None
    assert history_chance((5, 10), (5, 10), 0.0, None) is None
    assert first_half_mark((5, 10), (0, 0), 0.72, None) is None


def test_meetings_record_skips_unknown_and_short() -> None:
    assert meetings_record([True, None, False]) is None
    assert meetings_record([True, None, False, True]) == (2, 3)


def test_mark_carries_its_records() -> None:
    mark = first_half_mark((7, 10), (8, 10), 0.716, (4, 5))
    assert mark is not None
    assert mark["home"] == [7, 10] and mark["away"] == [8, 10]
    assert mark["league_pct"] == 72 and mark["h2h"] == [4, 5]
    assert mark["chance"] == round(history_chance((7, 10), (8, 10), 0.716, (4, 5)) or 0, 3)
    assert first_half_mark((7, 10), (8, 10), 0.72, (2, 2))["h2h"] is None  # type: ignore[index]


def test_pattern_reads_the_mark() -> None:
    home, away = both_score_teams()
    mark = first_half_mark((9, 10), (9, 10), 0.80, (5, 5))
    found = {
        p.key: p for p in match_patterns(home, away, norms(), league="Ligue 2", first_half=mark)
    }
    early = found["first_half_goal"]
    assert early.title == "A goal before half-time looks likely."
    assert early.detail.startswith("9 of 10 of")
    full = first_half_mark((10, 10), (9, 10), 0.80, None)
    lead = {p.key: p for p in match_patterns(home, away, norms(), league="", first_half=full)}[
        "first_half_goal"
    ]
    assert lead.detail.startswith("All 10 of")
    assert "the Ligue 2 average of 72%" in early.detail
    assert "So did all 5 of their last meetings." in early.detail
    assert early.brief.startswith("From their record: a first-half goal about 8")


def test_no_mark_or_an_ordinary_one_says_nothing() -> None:
    home, away = both_score_teams()
    ordinary = first_half_mark((6, 10), (6, 10), 0.72, None)
    for mark in (None, ordinary):
        keys = {p.key for p in match_patterns(home, away, norms(), league="", first_half=mark)}
        assert "first_half_goal" not in keys


def test_it_shares_the_goals_family() -> None:
    home, away = both_score_teams()
    mark = first_half_mark((9, 10), (9, 10), 0.80, (5, 5))
    patterns = match_patterns(home, away, norms(btts=0.5), league="", first_half=mark)
    assert "first_half_goal" in {p.key for p in patterns}
    without = [p for p in patterns if p.key != "first_half_goal"]
    assert watch_score(patterns) == watch_score(without)


PAGE = {
    "match_id": "1",
    "kickoff": "2026-11-23T20:00:00+00:00",
    "home": {"name": "A", "badge": None, "position": None},
    "away": {"name": "B", "badge": None, "position": None},
    "odds": {"home": 2.0, "draw": 3.4, "away": 3.6},
    "watch": "quiet",
    "score": 0.1,
    "patterns": [],
}


def test_list_row_carries_the_stored_mark() -> None:
    mark = first_half_mark((7, 10), (8, 10), 0.72, (4, 5))
    assert list_row({**PAGE, "first_half": mark}, "1:L")["first_half"] == mark


def test_older_pages_get_a_mark_from_their_pattern_table() -> None:
    table = [
        {
            "key": "first_half_goal",
            "home": {"count": 7, "n": 10},
            "away": {"count": 8, "n": 10},
            "league_pct": 72,
        }
    ]
    # An old price-based "first_half" is ignored in favour of the records.
    old = {**PAGE, "pattern_table": table, "first_half": {"chance": 0.83, "over_2_5": 1.35}}
    assert mark_from_research(old) == first_half_mark((7, 10), (8, 10), 0.72, None)
    assert list_row(old, "1:L")["first_half"] == first_half_mark((7, 10), (8, 10), 0.72, None)
    assert list_row(PAGE, "1:L")["first_half"] is None


def test_scored_against_all_matches_not_the_league() -> None:
    """A high-scoring league's own rate is already in the chance: a match at
    about 78% in a 78% league still stands out against the 72% of all matches."""
    home, away = both_score_teams()
    mark = first_half_mark((9, 10), (9, 10), 0.78, None)
    assert mark is not None and 0.75 < mark["chance"] < 0.85
    found = {
        p.key: p
        for p in match_patterns(home, away, norms(first_half_goal=0.78), league="", first_half=mark)
    }
    assert found["first_half_goal"].score >= 0.15


def test_a_quiet_row_past_the_day_cap_still_says_what_stands_out() -> None:
    pattern = {
        "key": "first_half_goal",
        "tag": "First-half goals",
        "brief": "From their record: a first-half goal about 88%.",
    }
    capped = {**PAGE, "watch": "quiet", "score": 0.45, "patterns": [{**pattern, "score": 0.45}]}
    row = list_row(capped, "1:L")
    assert row["reason"] == pattern["brief"]
    assert row["headline"] == "" and row["lead_key"] == "" and row["outcome"] is None
    weak = {**capped, "score": 0.1, "patterns": [{**pattern, "score": 0.1}]}
    assert list_row(weak, "1:L")["reason"] == ""
