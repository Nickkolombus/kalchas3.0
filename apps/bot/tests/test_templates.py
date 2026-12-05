"""Alert text templates: same output as the built-in text by default, safe, and fall back."""

from __future__ import annotations

from typing import Any

import pytest
from kalchas_bot import templates as t
from kalchas_bot.format import format_alert_html, format_joint_html, format_outcome_html


def _row(**extra: Any) -> dict[str, Any]:
    payload = {
        "league": "Premier League",
        "country": "England",
        "tslg": "12 - 67",
        "sot": {"home": 6, "away": 2},
        "sofft": {"home": 5, "away": 3},
        "corners": {"home": 7, "away": 1},
        "attacks": {"home": 88, "away": 54},
        "da": {"home": 61, "away": 30},
        "possession": {"home": 62, "away": 38},
        "yc": {"home": 1, "away": 3},
        "rc": {"home": 0, "away": 0},
        "odds": {
            "home": 1.85,
            "draw": 3.6,
            "away": 4.2,
            "kickoff": {"home": 1.85, "draw": 3.6, "away": 4.2},
        },
        "h2h": {"sample": 8, "home_wins": 4, "draws": 2, "away_wins": 2},
        "last_5min": {
            "start": 62,
            "end": 67,
            "sot": {"home": 3, "away": 0},
            "da": {"home": 9, "away": 2},
        },
        "last_10min": {"start": 57, "end": 67, "sot": {"home": 4, "away": 1}},
    }
    row: dict[str, Any] = {
        "id": 10,
        "match_id": "555",
        "strategy_slot": 2,
        "strategy_key": "delta_5min",
        "team": "home",
        "value": 8.4,
        "minute": 67,
        "score": "1-0",
        "home_team": "Arsenal",
        "away_team": "Chelsea",
        "payload": payload,
    }
    row.update(extra)
    return row


ALERT = t.DEFAULT_TEMPLATES["alert"]
GOAL = t.DEFAULT_TEMPLATES["goal"]


@pytest.mark.parametrize(
    "row",
    [
        _row(),
        _row(strategy_key="pressure_index", value=72),
        _row(strategy_key="rule_of_three", value=2.3, team="away"),
        _row(strategy_key="delta_goal", value=1.2, payload={"form_bar": {"note": "Hot"}}),
        _row(strategy_key="kscore", team=None, payload={}),
        _row(home_team="A & <B>", payload={"league": 'L\'éague "x"'}),
    ],
)
def test_default_alert_template_matches_built_in(row: dict[str, Any]) -> None:
    assert t.render(ALERT, t.alert_values([row])) == format_alert_html(row)
    assert t.render(ALERT, t.alert_values([row], with_score=True)) == format_alert_html(
        row, with_score=True
    )


def test_default_alert_template_matches_built_in_joint_post() -> None:
    rows = [
        _row(),
        _row(id=11, strategy_slot=1, strategy_key="rule_of_three", value=2.1, team="away"),
    ]
    assert t.render(ALERT, t.alert_values(rows)) == format_joint_html(rows)
    rows = t.long_rows()
    assert t.render(ALERT, t.alert_values(rows)) == format_joint_html(rows)


def test_default_goal_template_matches_built_in() -> None:
    row = _row(
        state="Confirmed", detail={"goal_minute": 72, "fire_score": "1-0", "settle_score": "2-0"}
    )
    assert t.render(GOAL, t.goal_values(row)) == format_outcome_html(row)
    bare = _row(state="Confirmed", detail={})
    assert t.render(GOAL, t.goal_values(bare)) == format_outcome_html(bare)


def test_values_cover_every_tag() -> None:
    alert = t.alert_values([_row()])
    goal = t.goal_values(_row(state="Confirmed", detail={"goal_minute": 72}))
    miss = t.miss_values(_row(state="Expired", detail={"success_window_minutes": 15}))
    for tag in t.TAGS:
        source = alert if "alert" in tag.kinds else goal if "goal" in tag.kinds else miss
        assert tag.name in source, tag.name
    assert miss["miss_line"] == "No goal arrived within 15′"
    assert miss["miss_strategy"] == "<b>Δ5′</b> for <b>Arsenal</b>"
    assert miss["goal_line"] == ""
    assert alert["sot_home"] == "6"
    assert alert["possession_away"] == "38%"
    assert alert["favourite"] == "Arsenal"
    assert alert["team_odds"] == "1.85"
    assert alert["odds_draw"] == "3.60"
    assert alert["h2h_meetings"] == "8"
    assert alert["minute"] == "67′"
    assert alert["match_link"].endswith("?match=555")
    assert goal["goal_minute"] == "72′"


def test_chance_tags_read_for_the_signal_team() -> None:
    # No stamp on the alert: worked out from kickoff odds, minute and score.
    home = t.alert_values([_row()])
    assert home["chance"] == "51%"
    assert home["chance_odds_only"] == "38%"
    away = t.alert_values([_row(team="away")])
    assert away["chance"] == "40%"
    # A stamped reading is what the alert said when it fired.
    stamped = _row()
    stamped["payload"] = {**stamped["payload"], "chance": {"chance": 0.62, "baseline": 0.47}}
    assert t.alert_values([stamped])["chance"] == "62%"
    assert t.render("Chance: {chance} (odds alone {chance_odds_only})", home) == (
        "Chance: 51% (odds alone 38%)"
    )


def test_chance_line_drops_without_one_team_or_without_odds() -> None:
    both = t.alert_values(
        [_row(), _row(id=11, strategy_slot=1, strategy_key="rule_of_three", team="away")]
    )
    no_odds = t.alert_values([_row(payload={"league": "Premier League"})])
    for values in (both, no_odds):
        assert values["chance"] == ""
        assert t.render("{home}\nChance: {chance}", values) == "Arsenal"


def test_joint_values_join_strategies_and_blank_team_when_both_sides() -> None:
    rows = [
        _row(),
        _row(id=11, strategy_slot=1, strategy_key="rule_of_three", value=2.1, team="away"),
    ]
    values = t.alert_values(rows)
    assert values["strategy_short"].count("+") == 1
    assert values["team"] == ""
    # Δ5′ leads (Δ5′ > Δ10′ > Form Bar > UrG > K), so its reading comes first.
    assert values["value"] == "8.4 / 12.0 · 2.1"
    assert values["stats_heading"] == "<b>Last 5 mins (62′-67′):</b>"
    assert values["stat_sot"] == "SOT: <b>3</b> - 0"


def test_everything_typed_and_every_value_is_escaped() -> None:
    row = _row(home_team="<b>Evil</b> & Co")
    out = t.render("<i>hi</i> & {home} **{away}**", t.alert_values([row]))
    assert out == "&lt;i&gt;hi&lt;/i&gt; &amp; &lt;b&gt;Evil&lt;/b&gt; &amp; Co <b>Chelsea</b>"


def test_backslash_gives_plain_characters() -> None:
    out = t.render("a\\_b \\*\\* \\{home\\}", {"home": "X"})
    assert out == "a_b ** {home}"


def test_line_with_only_empty_tags_is_dropped_and_separators_tidied() -> None:
    body = (
        "{home} vs {away} · {league} · {minute}\n_{country}_\n\n\n\nLink: {match_link}\n\n{stats}"
    )
    out = t.render(body, {"home": "A", "away": "B", "minute": "5′", "match_link": "x"})
    assert out == "A vs B · 5′\n\nLink: x"


def test_lines_without_tags_stay() -> None:
    assert t.render("Hello\n\nWorld", {}) == "Hello\n\nWorld"


@pytest.mark.parametrize(
    ("body", "kind", "needle"),
    [
        ("{nope}", "alert", "there's no {nope} tag"),
        ("{Home}", "alert", "{Home} should be written {home}"),
        ("{goal_minute}", "alert", "only works in the goal reply"),
        ("**open", "alert", "** isn't closed"),
        ("a_b", "alert", "_ isn't closed"),
        ("**a _b** c_", "alert", "overlap"),
        ("   ", "alert", "empty"),
        ("{}", "alert", "{} is empty"),
    ],
)
def test_check_explains_problems(body: str, kind: str, needle: str) -> None:
    problems = t.check(body, kind)
    assert problems
    assert any(needle in p.message for p in problems), problems


def test_check_accepts_defaults_and_goal_tags_in_goal() -> None:
    assert t.check(ALERT, "alert") == []
    assert t.check(GOAL, "goal") == []
    assert t.check("{goal_minute} {home}", "goal") == []


def test_validate_blocks_templates_too_long_for_a_caption() -> None:
    body = "{strategy_lines}\n{stats}\n" * 4
    problems = t.validate("paid", "alert", body)
    assert problems and "1,024" in problems[0]
    assert t.validate("discord", "alert", body) == []  # 2,000 on Discord


def test_no_templates_means_built_in_everywhere() -> None:
    texts = t.alert_texts([_row()], {}, caption="C", fallback="F")
    assert texts.paid.caption == "C" and texts.free.fallback == "F"
    assert texts.discord_paid == "C" and texts.discord_free == "C"
    assert not texts.paid.templated
    assert texts.fallbacks == []


D = t.DEFAULT_STRATEGY


def test_free_template_only_changes_free_and_its_discord() -> None:
    row = _row()
    caption, fallback = t.builtin_alert([row])
    texts = t.alert_texts(
        [row], {(D, "free", "alert"): "Free: {home}\nJoin paid"}, caption=caption, fallback=fallback
    )
    assert texts.free.caption == "Free: Arsenal\nJoin paid"
    assert texts.free.templated
    assert texts.paid.caption == caption
    assert texts.discord_free == texts.free.caption
    assert texts.discord_paid == caption
    # X follows the free text when it has no template of its own.
    assert texts.x == "Free: Arsenal\nJoin paid\n\n↳ https://kalchas.live/?match=555&via=x&p=a10"


def test_discord_template_covers_both_discord_channels() -> None:
    row = _row()
    caption, fallback = t.builtin_alert([row])
    texts = t.alert_texts(
        [row], {(D, "discord", "alert"): "**{home}** {minute}"}, caption=caption, fallback=fallback
    )
    assert texts.discord_paid == texts.discord_free == "<b>Arsenal</b> 67′"
    assert texts.paid.caption == caption


def test_template_that_breaks_falls_back_and_is_reported() -> None:
    row = _row()
    caption, fallback = t.builtin_alert([row])
    texts = t.alert_texts(
        [row],
        {(D, "paid", "alert"): "{nope}", (D, "free", "alert"): "{league}"},
        caption=caption,
        fallback=fallback,
    )
    assert texts.paid.caption == caption
    assert (D, "paid", "alert") in {(st, ch, kd) for st, ch, kd, _ in texts.fallbacks}
    assert texts.free.caption == "Premier League"


def test_template_empty_for_this_alert_falls_back() -> None:
    row = _row(payload={})
    caption, fallback = t.builtin_alert([row])
    texts = t.alert_texts(
        [row], {(D, "paid", "alert"): "{league}"}, caption=caption, fallback=fallback
    )
    assert texts.paid.caption == caption
    assert "empty" in texts.fallbacks[0][3]


def test_too_long_for_a_caption_falls_back() -> None:
    row = _row()
    caption, fallback = t.builtin_alert([row])
    texts = t.alert_texts(
        [row], {(D, "paid", "alert"): "x" * 1100}, caption=caption, fallback=fallback
    )
    assert texts.paid.caption == caption
    assert "1,024" in texts.fallbacks[0][3]


def test_strategy_template_beats_default_and_others_keep_default() -> None:
    templates = {
        (D, "paid", "alert"): "Default {home}",
        ("kscore", "paid", "alert"): "K {home}",
    }
    for key, expected in (("kscore", "K Arsenal"), ("delta_5min", "Default Arsenal")):
        row = _row(strategy_key=key)
        caption, fallback = t.builtin_alert([row])
        texts = t.alert_texts([row], templates, caption=caption, fallback=fallback)
        assert texts.paid.caption == expected
    assert t.owner_of(templates, "kscore", "paid", "alert") == "kscore"
    assert t.owner_of(templates, "delta_5min", "paid", "alert") == D


def test_joint_post_uses_the_lead_strategys_template() -> None:
    rows = [
        _row(id=11, strategy_slot=7, strategy_key="kscore", value=70),
        _row(),  # Δ5′ outranks K, so it leads
    ]
    templates = {
        ("kscore", "paid", "alert"): "K {strategy_short}",
        ("delta_5min", "paid", "alert"): "D5 {strategy_short}\n{stats_heading}",
    }
    caption, fallback = t.builtin_alert(rows)
    texts = t.alert_texts(rows, templates, caption=caption, fallback=fallback)
    assert texts.paid.caption == "D5 Δ5′ + K\n<b>Last 5 mins (62′-67′):</b>"


def test_x_template_is_its_own_and_built_in_x_matches_default() -> None:
    row = _row()
    caption, fallback = t.builtin_alert([row])
    plain = t.alert_texts([row], {}, caption=caption, fallback=fallback)
    templated = t.alert_texts(
        [row],
        {(D, "x", "alert"): t.default_template("x", "alert")},
        caption=caption,
        fallback=fallback,
    )
    assert templated.x == plain.x
    assert plain.x.endswith("\n\n↳ https://kalchas.live/?match=555&via=x&p=a10")
    short = t.alert_texts(
        [row], {(D, "x", "alert"): "**{home}** {match_link}"}, caption=caption, fallback=fallback
    )
    assert short.x == "Arsenal https://kalchas.live/?match=555&via=x&p=a10"
    assert short.free.caption == caption


def test_goal_texts_per_channel() -> None:
    row = _row(
        state="Confirmed", detail={"goal_minute": 72, "fire_score": "1-0", "settle_score": "2-0"}
    )
    goals = t.goal_texts([row, row], {(D, "free", "goal"): "⚽ {home} at {goal_minute}"})
    built_in = format_outcome_html(row)
    assert goals.paid == f"{built_in}\n\n{built_in}"
    assert goals.free == "⚽ Arsenal at 72′\n\n⚽ Arsenal at 72′"
    assert goals.discord_free == goals.free
    assert goals.discord_paid == goals.paid
    assert goals.x == f"✅ {goals.free}"


def test_goal_replies_keep_each_alerts_own_strategy_text() -> None:
    detail = {"goal_minute": 72, "fire_score": "1-0", "settle_score": "2-0"}
    d5 = _row(state="Confirmed", detail=detail)
    k = _row(id=11, strategy_key="kscore", state="Confirmed", detail=detail)
    goals = t.goal_texts(
        [d5, k],
        {("kscore", "paid", "goal"): "K goal {goal_minute}", (D, "x", "goal"): "X {home}"},
    )
    assert goals.paid == f"{format_outcome_html(d5)}\n\nK goal 72′"
    assert goals.x == "X Arsenal\n\nX Arsenal"


def test_default_x_goal_and_miss_templates_match_built_in() -> None:
    goal = _row(
        state="Confirmed", detail={"goal_minute": 72, "fire_score": "1-0", "settle_score": "2-0"}
    )
    plain = t.goal_texts([goal], {})
    templated = t.goal_texts([goal], {(D, "x", "goal"): t.default_template("x", "goal")})
    assert templated.x == plain.x
    miss = _row(state="Expired", detail={"success_window_minutes": 15})
    built_in, _ = t.miss_tweet([miss], {})
    assert built_in == f"❌ {format_outcome_html(miss)}"
    made, problems = t.miss_tweet([miss], {(D, "x", "miss"): t.default_template("x", "miss")})
    assert made == built_in and problems == []
    custom, _ = t.miss_tweet([miss], {("delta_5min", "x", "miss"): "😢 {team}"})
    assert custom == "😢 Arsenal"


@pytest.mark.parametrize(
    ("detail", "expected"),
    [
        ({"scoring_side": "away", "fire_score": "1-0", "settle_score": "1-1"}, "Chelsea"),
        ({"scoring_side": "home"}, "Arsenal"),
        ({"fire_score": "1-0", "settle_score": "2-0"}, "Arsenal"),  # older rows: from the score
        ({"fire_score": "1-0", "settle_score": "1-1"}, "Chelsea"),
        ({"fire_score": "1-0", "settle_score": "2-1"}, ""),  # both scored: can't tell
        ({}, ""),
    ],
)
def test_scoring_team(detail: dict[str, Any], expected: str) -> None:
    row = _row(state="Confirmed", detail={"goal_minute": 72, **detail})
    assert t.goal_values(row)["scoring_team"] == expected


def test_scorer_message_and_missing_scorer_line_drops() -> None:
    body = "{scoring_team} scores! ⚽\n{lede}"
    row = _row(state="Confirmed", detail={"goal_minute": 72, "scoring_side": "away"})
    assert t.render(body, t.goal_values(row)).startswith("Chelsea scores! ⚽\n")
    unknown = _row(state="Confirmed", detail={"goal_minute": 72})
    assert not t.render(body, t.goal_values(unknown)).startswith(" scores")
    assert t.check("{scoring_team}", "alert")  # goal reply only


def test_visible_length_counts_what_telegram_counts() -> None:
    assert t.visible_length("<b>a&amp;b</b>") == 3
    assert t.visible_length("⚽") == 1
    assert t.visible_length("😢") == 2  # UTF-16 pair


def test_preview_free_alert_shows_telegram_discord_and_x() -> None:
    out = t.preview(D, "free", "alert", "**{home}** vs {away}", [_row()])
    assert out["problems"] == []
    assert out["telegram"] == "<b>Arsenal</b> vs Chelsea"
    assert out["discord"] == "**Arsenal** vs Chelsea"
    assert out["x"] == "Arsenal vs Chelsea\n\n↳ https://kalchas.live/?match=555&via=x&p=a10"
    assert out["discord_follows"] is True
    assert out["x_follows"] is True
    assert out["fell_back"] is None
    assert out["limit"] == 1024


def test_preview_reports_problems_and_fallback() -> None:
    out = t.preview(D, "paid", "alert", "{nope}", [_row()])
    assert out["problems"]
    assert out["fell_back"]
    assert out["telegram"] == format_alert_html(_row())


def test_preview_discord_goal() -> None:
    row = _row(state="Confirmed", detail={"goal_minute": 72})
    out = t.preview(D, "discord", "goal", "GOAL {goal_minute}", [row])
    assert out["discord"] == "GOAL 72′"
    assert out["telegram"] == ""
    assert out["limit"] == 2000


def test_preview_renders_any_sample_as_the_tabs_strategy() -> None:
    out = t.preview("kscore", "paid", "alert", "K: {home}", [_row()])  # a Δ5′ alert
    assert out["telegram"] == "K: Arsenal"


def test_preview_x_alert_drops_lines_from_the_bottom_to_fit() -> None:
    body = "{home}\n" + "\n".join(f"Line {i} " + "x" * 40 for i in range(8)) + "\n{match_link}"
    out = t.preview(D, "x", "alert", body, [_row()])
    assert out["problems"] == []  # X never blocks saving for length
    assert out["limit"] == 280
    assert out["length"] > 280
    assert out["x"].startswith("Arsenal\nLine 0")
    assert out["x"].endswith("https://kalchas.live/?match=555&via=x&p=a10")
    assert out["x_dropped"] and out["x_dropped"][-1].startswith("Line 7")
    assert out["telegram"] == "" and out["discord"] == ""


def test_preview_x_miss() -> None:
    row = _row(state="Expired", detail={"success_window_minutes": 15})
    out = t.preview("delta_5min", "x", "miss", "😢 {miss_line}", [row])
    assert out["x"] == "😢 No goal arrived within 15′"
    assert t.check("{miss_line}", "goal")  # no-goal reply only


@pytest.mark.parametrize("key", ["delta_5min", "pressure_index", "kscore"])
def test_span_tags_do_not_depend_on_the_strategy(key: str) -> None:
    values = t.alert_values([_row(strategy_key=key)])
    assert values["l5_heading"] == "<b>Last 5 mins (62′-67′):</b>"
    assert values["l5_sot"] == "SOT: <b>3</b> - 0"
    assert values["l5_corners"] == ""  # missing in the window: line left out
    assert values["l10_heading"] == "<b>Last 10 mins (57′-67′):</b>"
    assert values["l10_sot"] == "SOT: <b>4</b> - 1"
    assert values["l10_da"] == ""
    assert values["match_heading"] == "<b>Whole match (0′-67′):</b>"
    assert values["match_sot"] == "SOT: <b>6</b> - 2"
    assert values["match_yellow"] == "Yellow cards: 1 - <b>3</b>"
    assert values["match_red"] == ""  # 0 - 0
    assert values["l5_stats"] == (
        "<b>Last 5 mins (62′-67′):</b>\nSOT: <b>3</b> - 0\nDA: <b>9</b> - 2"
    )


def test_span_heading_is_empty_without_stats() -> None:
    row = _row()
    row["payload"] = {k: v for k, v in row["payload"].items() if k != "last_10min"}
    values = t.alert_values([row])
    assert values["l10_heading"] == ""
    assert values["l10_stats"] == ""
    text = t.render("{l10_heading}\n{l10_sot}\n{versus}", values)
    assert "Last 10" not in text


def test_span_tags_render_in_a_template() -> None:
    text = t.render("{l5_stats}\n\n{l10_heading}\n{l10_sot}", t.alert_values([_row()]))
    assert text == (
        "<b>Last 5 mins (62′-67′):</b>\nSOT: <b>3</b> - 0\nDA: <b>9</b> - 2\n\n"
        "<b>Last 10 mins (57′-67′):</b>\nSOT: <b>4</b> - 1"
    )
    assert t.check("{l5_sot}\n{match_red}", "goal") == []


def test_preview_returns_tag_values() -> None:
    out = t.preview("default", "paid", "alert", t.DEFAULT_TEMPLATES["alert"], [_row()])
    assert out["values"]["l10_sot"] == "SOT: <b>4</b> - 1"


def _over_row(price: float | None = 1.7) -> dict[str, Any]:
    row = _row()
    row["payload"]["over_bet"] = {
        "primary": "ft_o05",
        "bets": {"ft_o05": {"period": "ft", "line": 1.5, "label": "Over 1.5 FT", "price": price}},
    }
    return row


LINE = "🎯 Over 1.5 FT @ 1.70"


def test_paid_channels_add_the_over_bet_line_free_and_x_do_not() -> None:
    row = _over_row()
    caption, fallback = t.builtin_alert([row])
    texts = t.alert_texts([row], {}, caption=caption, fallback=fallback)
    assert texts.paid.caption == caption + "\n\n" + LINE
    assert texts.paid.fallback.endswith(LINE)
    assert texts.discord_paid.endswith(LINE)
    assert texts.free.caption == caption
    assert texts.discord_free == caption
    assert "Over 1.5" not in texts.x
    # Built-in text with the line is not a template: nothing to retry.
    assert not texts.paid.templated


def test_over_line_without_a_price_and_without_a_bet() -> None:
    texts = t.alert_texts([_over_row(price=None)], {}, caption="C", fallback="F")
    assert texts.paid.caption == "C\n\n🎯 Over 1.5 FT"
    plain = t.alert_texts([_row()], {}, caption="C", fallback="F")
    assert plain.paid.caption == "C"


def test_paid_template_gets_the_line_unless_it_places_the_tag() -> None:
    row = _over_row()
    caption, fallback = t.builtin_alert([row])
    added = t.alert_texts(
        [row], {(D, "paid", "alert"): "{home} v {away}"}, caption=caption, fallback=fallback
    )
    assert added.paid.caption == "Arsenal v Chelsea\n\n" + LINE
    # If Telegram rejects the template, the retry is the built-in text with the line.
    assert added.paid.builtin[0].endswith(LINE)
    placed = t.alert_texts(
        [row],
        {(D, "paid", "alert"): "{over_line} at {over_price}\n{home}"},
        caption=caption,
        fallback=fallback,
    )
    assert placed.paid.caption == "Over 1.5 FT at 1.70\nArsenal"
    discord = t.alert_texts(
        [row], {(D, "discord", "alert"): "{home}"}, caption=caption, fallback=fallback
    )
    assert discord.discord_paid == "Arsenal\n\n" + LINE
    assert discord.discord_free == "Arsenal"


def test_each_channel_links_with_its_own_tag() -> None:
    row = _row()
    caption, fallback = t.builtin_alert([row])
    body = "{home}\n↳ {match_link}"
    texts = t.alert_texts(
        [row],
        {(D, "paid", "alert"): body, (D, "free", "alert"): body},
        caption=caption,
        fallback=fallback,
    )
    link = "https://kalchas.live/?match=555&amp;via={}&amp;p=a10"
    assert texts.paid.caption.endswith(link.format("tg-paid"))
    assert texts.paid.fallback.endswith(link.format("tg-paid"))
    assert texts.free.caption.endswith(link.format("tg-free"))
    assert texts.discord_paid.endswith(link.format("dc-paid"))
    assert texts.discord_free.endswith(link.format("dc-free"))
    # X follows the free text, with the free link switched to X's own tag.
    assert "via=tg-free" not in texts.x
    assert texts.x.endswith("?match=555&via=x&p=a10")
