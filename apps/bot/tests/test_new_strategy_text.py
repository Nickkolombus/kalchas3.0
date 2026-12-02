"""Telegram text for Comeback ↺ and 1H goal."""

from __future__ import annotations

from kalchas_bot.format import format_alert_html, format_outcome_html, miss_blocks
from kalchas_bot.templates import alert_texts, alert_values, goal_texts, over_bet_line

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


def test_comeback_alert_tells_the_story_with_the_favourites_numbers() -> None:
    row = {
        **COMEBACK,
        "payload": {
            **COMEBACK["payload"],
            "sot": {"home": 6, "away": 2},
            "da": {"home": 71, "away": 12},
            "possession": {"home": 73, "away": 27},
            "pi1": {"home": 74.0, "away": 35.0},
        },
    }
    text = format_alert_html(row)
    assert text.startswith("↺ <b>Arsenal</b> vs Chelsea · 58′\n<i>Premier League</i>")
    assert "<b>Arsenal</b> are a goal down\nand look ready to turn the game around:" in text
    assert "Shots on target  <b>6</b> - 2" in text
    assert "Dangerous attacks  <b>71</b> - 12" in text
    assert "Possession  <b>73%</b> - 27%" in text
    assert "PI1  <b>74</b> - 35" in text
    assert "to avoid defeat" not in text
    assert "/ 100" not in text


def test_comeback_bold_follows_the_favourite_even_when_behind_on_a_stat() -> None:
    away_fav = {
        **COMEBACK,
        "team": "away",
        "score": "2-1",
        "payload": {**COMEBACK["payload"], "sot": {"home": 5, "away": 4}},
    }
    text = format_alert_html(away_fav)
    assert "<b>Chelsea</b> are a goal down" in text
    assert "Shots on target  5 - <b>4</b>" in text


def test_comeback_paid_lines_lay_the_leader_or_back_the_double_chance() -> None:
    assert over_bet_line([COMEBACK]) == (
        "🏛️ Lay Chelsea @ 2.10\nOR Arsenal or draw (double chance) @ ~1.91"
    )
    values = alert_values([COMEBACK])
    assert values["lay_team"] == "Chelsea"
    assert values["lay_price"] == "2.10"
    assert values["double_chance_price"] == "1.91"


def test_comeback_free_post_has_only_the_double_chance() -> None:
    caption = format_alert_html(COMEBACK)
    texts = alert_texts([COMEBACK], None, caption=caption, fallback=caption)
    assert texts.free.caption.endswith("🏛️ Arsenal or draw (double chance) @ ~1.91")
    assert "Lay" not in texts.free.caption
    assert "Lay Chelsea @ 2.10" in texts.paid.caption
    assert "Lay" not in texts.x


def test_comeback_never_uses_default_templates() -> None:
    templates = {
        ("default", "paid", "alert"): "{versus} default alert",
        ("default", "paid", "goal"): "⚽ {team} scores!",
    }
    caption = format_alert_html(COMEBACK)
    texts = alert_texts([COMEBACK], templates, caption=caption, fallback=caption)
    assert "default alert" not in texts.paid.caption
    detail = {"fire_score": "0-1", "settle_score": "1-1", "market": "avoid_defeat"}
    goals = goal_texts([{**COMEBACK, "state": "Confirmed", "detail": detail}], templates)
    assert "scores!" not in goals.paid
    assert goals.paid.startswith("✅ <b>Comeback landed</b>")
    assert not goals.x.startswith("✅ ✅")


def test_comeback_result_replies() -> None:
    detail = {
        "fire_score": "0-1",
        "settle_score": "2-1",
        "fire_minute": 58,
        "goal_minute": 78,
        "market": "avoid_defeat",
        "team": "home",
    }
    hit = format_outcome_html({**COMEBACK, "state": "Confirmed", "detail": detail})
    assert hit == (
        "✅ <b>Comeback landed</b> · Arsenal 2-1 Chelsea\n"
        "0-1 at 58′ → 2-1 at full time. Arsenal avoided defeat, so the bet won."
    )
    miss = miss_blocks({**COMEBACK, "detail": {**detail, "settle_score": "0-2"}})
    assert miss["miss_line"] == "Chelsea held on · 0-2"
    assert miss["miss_strategy"] == "<b>↺ Comeback</b> for <b>Arsenal</b>"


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
