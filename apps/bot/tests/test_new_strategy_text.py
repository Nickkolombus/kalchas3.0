"""Telegram text for Comeback ↺ and 1H goal."""

from __future__ import annotations

from kalchas_bot.format import format_alert_html, format_outcome_html, miss_blocks
from kalchas_bot.templates import alert_values, over_bet_line

COMEBACK = {
    "match_id": 1,
    "strategy_key": "comeback",
    "strategy_slot": 8,
    "team": "home",
    "value": 64.2,
    "minute": 58,
    "score": "0-1",
    "home_team": "Arsenal",
    "away_team": "Chelsea",
    "payload": {
        "league": "Premier League",
        "comeback": {"avoid_defeat_chance": 0.642, "leader_live": 2.1},
        "market": "avoid_defeat",
    },
}

FH = {
    "match_id": 2,
    "strategy_key": "fh_goal",
    "strategy_slot": 9,
    "team": None,
    "value": 81.5,
    "minute": 5,
    "score": "0-0",
    "home_team": "G.A. Eagles",
    "away_team": "Oss",
    "payload": {
        "league": "Eerste Divisie",
        "over_bet": {
            "primary": "ht_o05",
            "bets": {
                "ht_o05": {"period": "h1", "line": 0.5, "label": "Over 0.5 HT", "price": 1.53}
            },
        },
    },
}


def test_comeback_alert_names_the_favourite_and_its_chance() -> None:
    text = format_alert_html(COMEBACK)
    assert "<b>↺ Comeback</b>: <b>Arsenal</b>, the favourite, is a goal down" in text
    assert "64% to avoid defeat" in text
    assert "/ 100" not in text


def test_comeback_paid_line_lays_the_leader() -> None:
    assert over_bet_line([COMEBACK]) == "🎯 Lay Chelsea @ 2.10"
    values = alert_values([COMEBACK])
    assert values["lay_team"] == "Chelsea"
    assert values["lay_price"] == "2.10"


def test_comeback_result_replies() -> None:
    detail = {
        "fire_score": "0-1",
        "settle_score": "1-1",
        "goal_minute": 78,
        "market": "avoid_defeat",
        "team": "home",
    }
    hit = format_outcome_html({**COMEBACK, "state": "Confirmed", "detail": detail})
    assert "⚽ Arsenal avoided defeat · 0-1 → 1-1" in hit
    assert "GOAL" not in hit
    miss = miss_blocks({**COMEBACK, "detail": {**detail, "settle_score": "0-2"}})
    assert miss["miss_line"] == "Arsenal lost 0-2"


def test_first_half_goal_text() -> None:
    text = format_alert_html(FH)
    assert "<b>1H goal</b>: 82% chance of a goal before half-time" in text
    assert over_bet_line([FH]) == "🎯 Over 0.5 HT @ 1.53"
    assert miss_blocks({**FH, "detail": {}})["miss_line"] == "No goal before half-time"
    hit = format_outcome_html(
        {
            **FH,
            "state": "Confirmed",
            "detail": {"fire_score": "0-0", "settle_score": "1-0", "goal_minute": 23},
        }
    )
    assert "⚽ GOAL at 23′ · 0-0 → 1-0" in hit
