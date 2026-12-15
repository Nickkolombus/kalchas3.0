"""HTML Telegram captions from an outbox row.

Crests and H2H go on the photo (banner.py). Fire captions: strategy,
firing team, clock, last-5-minute counts for Δ5, last-10-minute counts
for Δ10. Outcome replies: fire lede plus GOAL / No goal under the
original fire message.
"""

from __future__ import annotations

import html
import json
from collections.abc import Mapping, Sequence
from typing import Any

from kalchas_core.alert_outcomes import DEFAULT_RULES, rule_for_alert
from kalchas_core.weights import short_label_for

ALERT_NAMES: dict[str, str] = {
    "rule_of_three": "Unrealised goals",
    "delta_5min": "5-minute pressure",
    "pressure_index": "Sustained pressure",
    "delta_goal": "Form Bar",
    "npei": "Efficiency",
    "kscore": "K-Score",
    "pi1": "PI1 pressure",
    "comeback": "Comeback",
    "fh_goal": "1H goal",
}

# Joint posts: strategies listed in this order, and the first one (the lead)
# picks the stats underneath. Δ5′ > Δ10′ > Form Bar > UrG > K.
STRATEGY_ORDER: tuple[str, ...] = (
    "delta_5min",
    "pressure_index",
    "delta_goal",
    "rule_of_three",
    "kscore",
    "pi1",
    "comeback",
    "fh_goal",
    "npei",
)

STAT_KEYS: tuple[tuple[str, str, bool], ...] = (
    ("sot", "SOT", False),
    ("sofft", "SOFFT", False),
    ("da", "DA", False),
    ("corners", "Corners", False),
    ("possession", "Possession", True),
)

# Ceiling is a display cap (x / cap). None means show the number only.
ALERT_CEILING: dict[str, tuple[float | None, int, str]] = {
    "rule_of_three": (None, 1, ""),
    "delta_5min": (12.0, 1, ""),
    "pressure_index": (100.0, 0, ""),
    "delta_goal": (None, 1, ""),
    "npei": (100.0, 0, ""),
    "kscore": (100.0, 0, ""),
    "pi1": (None, 0, ""),
    "comeback": (100.0, 0, "%"),
    "fh_goal": (100.0, 0, "%"),
}


def format_alert_html(
    row: Mapping[str, Any],
    *,
    with_score: bool = False,
    compact: bool = False,
) -> str:
    """Telegram HTML parse_mode caption. Team names are escaped.

    ``compact`` is the fire lede only (versus, league, title) for outcome replies.
    """
    payload = _payload(row.get("payload"))
    home = _esc(row.get("home_team"))
    away = _esc(row.get("away_team"))
    key = str(row.get("strategy_key") or "")
    if key == "comeback":
        return format_comeback_html(row, with_score=with_score, compact=compact)
    short = _esc(short_label_for(key))
    name = _esc(ALERT_NAMES.get(key) or short)
    league = league_label(payload)
    minute = _minute(row.get("minute"))
    side = _trigger_side(row, payload)
    trigger = _trigger_name(side, home, away)

    lines = [_versus_line(side, home, away, minute, with_score=with_score, score=row.get("score"))]
    if league:
        lines.append(f"<i>{league}</i>")
    lines.append(_title_line(short, name, row, key, payload, trigger=trigger))

    if compact:
        return "\n".join(lines)

    stats = _stat_block(key, payload, row.get("minute"))
    if stats:
        lines.append("")
        lines.extend(stats)
    return "\n".join(lines)


COMEBACK_STATS: tuple[tuple[str, str, bool], ...] = (
    ("sot", "Shots on target", False),
    ("da", "Dangerous attacks", False),
    ("possession", "Possession", True),
    ("pi1", "PI1", False),
)
"""Comeback's stat lines, whole match so far (PI1 is its last-10-minute reading)."""


def format_comeback_html(
    row: Mapping[str, Any],
    *,
    with_score: bool = False,
    compact: bool = False,
) -> str:
    """Comeback's own post: the trailing favourite's story, then its numbers.

    ↺ Chelsea vs Crystal Palace · 81′ / league / "Chelsea are a goal down and
    look ready to turn the game around:" / shots on target, dangerous attacks,
    possession and PI1 with the favourite's side in bold. The bet lines are
    added per channel (``templates.over_bet_line`` / ``free_bet_line``).
    """
    payload = _payload(row.get("payload"))
    home = _esc(row.get("home_team"))
    away = _esc(row.get("away_team"))
    league = league_label(payload)
    side = _trigger_side(row, payload)
    team = _trigger_name(side, home, away)
    versus = _versus_line(
        side,
        home,
        away,
        _minute(row.get("minute")),
        with_score=with_score,
        score=row.get("score"),
    )
    lines = [f"↺ {versus}"]
    if league:
        lines.append(f"<i>{league}</i>")
    if compact:
        short = _esc(short_label_for("comeback"))
        lines.append(_comeback_title(short, None, trigger=team))
        return "\n".join(lines)
    subject = f"<b>{team}</b>" if team else "The favourite"
    lines.extend(
        [
            "",
            f"{subject} {_deficit_text(row.get('score') or payload.get('score'), side)}",
            "and look ready to turn the game around:",
        ]
    )
    stats = [
        line
        for stat, label, percent in COMEBACK_STATS
        if (line := _side_pair_line(payload.get(stat), label, side, percent=percent))
    ]
    if stats:
        lines.append("")
        lines.extend(stats)
    return "\n".join(lines)


def _deficit_text(score: object, side: str) -> str:
    """ "are a goal down" / "are 2 goals down" / "are behind"."""
    parts = _score(score).split("-")
    try:
        home, away = int(parts[0]), int(parts[1])
    except (IndexError, ValueError):
        return "are behind"
    if side not in ("home", "away"):
        return "are behind"
    down = (away - home) if side == "home" else (home - away)
    if down == 1:
        return "are a goal down"
    if down > 1:
        return f"are {down} goals down"
    return "are behind"


def _side_pair_line(raw: object, label: str, side: str, *, percent: bool) -> str:
    """ "Shots on target  <b>6</b> - 2": the given side's number in bold."""
    if not isinstance(raw, Mapping):
        return ""
    try:
        home = round(float(raw.get("home") or 0))
        away = round(float(raw.get("away") or 0))
    except (TypeError, ValueError):
        return ""
    if home == 0 and away == 0:
        return ""
    unit = "%" if percent else ""
    home_s, away_s = f"{home}{unit}", f"{away}{unit}"
    if side == "home":
        pair = f"<b>{home_s}</b> - {away_s}"
    elif side == "away":
        pair = f"{home_s} - <b>{away_s}</b>"
    else:
        pair = _bold_bigger(home, away, percent=percent)
    return f"{label}  {pair}"


def double_chance_price(leader_live: float | None) -> float | None:
    """The fair "favourite or draw" price from the leader's live price.

    Laying the leader at L wins on the same results as backing the other two,
    whose fair price is 1 / (1 - 1/L). Bookmakers offer a little less.
    """
    if leader_live is None or leader_live <= 1.0:
        return None
    return 1.0 / (1.0 - 1.0 / leader_live)


def strategy_rank(key: str) -> int:
    """Place in the joint-post order; unknown strategies go last."""
    try:
        return STRATEGY_ORDER.index(key)
    except ValueError:
        return len(STRATEGY_ORDER)


def ordered_rows(rows: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """Rows in joint-post order: Δ5′, Δ10′, Form Bar, UrG, K."""
    return sorted(rows, key=_strategy_sort_key)


def lead_key(rows: Sequence[Mapping[str, Any]]) -> str:
    """The strategy that leads a message: its text and its stats are used."""
    if not rows:
        return ""
    return str(ordered_rows(rows)[0].get("strategy_key") or "")


def format_joint_html(
    rows: Sequence[Mapping[str, Any]],
    *,
    with_score: bool = False,
) -> str:
    """One caption for every strategy that fired on the same match minute."""
    if len(rows) == 1:
        return format_alert_html(rows[0], with_score=with_score)
    ordered = sorted(rows, key=_strategy_sort_key)
    first = ordered[0]
    payload = _merged_payload(ordered)
    home = _esc(first.get("home_team"))
    away = _esc(first.get("away_team"))
    league = league_label(payload)
    minute = _minute(first.get("minute"))
    sides = {_trigger_side(row, _payload(row.get("payload"))) for row in ordered}
    sides.discard("")

    lines = [
        _versus_line(
            "",
            home,
            away,
            minute,
            with_score=with_score,
            score=first.get("score"),
            bold_sides=sides,
        )
    ]
    if league:
        lines.append(f"<i>{league}</i>")
    for row in ordered:
        row_payload = _payload(row.get("payload"))
        key = str(row.get("strategy_key") or "")
        short = _esc(short_label_for(key))
        name = _esc(ALERT_NAMES.get(key) or short)
        side = _trigger_side(row, row_payload)
        trigger = _trigger_name(side, home, away)
        lines.append(_title_line(short, name, row, key, row_payload, trigger=trigger))

    stats = _stat_block(lead_key(ordered), payload, first.get("minute"))
    if stats:
        lines.append("")
        lines.extend(stats)
    return "\n".join(lines)


def format_outcome_html(row: Mapping[str, Any]) -> str:
    """Reply under the original fire: GOAL (or Comeback's result), or the miss line."""
    detail = _payload(row.get("detail"))
    if str(row.get("state") or "") == "Confirmed" and _is_comeback(
        str(row.get("strategy_key") or ""), detail
    ):
        return _comeback_landed_html(row, detail)
    if str(row.get("state") or "") == "Confirmed":
        blocks = goal_blocks(row)
        return f"{blocks['lede']}\n\n⚽ {blocks['goal_line']}"
    miss = miss_blocks(row)
    return f"{miss['miss_line']}\n{miss['miss_strategy']}"


def _comeback_result(row: Mapping[str, Any], detail: Mapping[str, Any], *, landed: bool) -> str:
    """ "Arsenal avoided defeat" / "Arsenal lost": Comeback settles on the favourite's result."""
    home = str(row.get("home_team") or detail.get("home_team") or "")
    away = str(row.get("away_team") or detail.get("away_team") or "")
    side = str(row.get("team") or detail.get("team") or "").lower()
    team = home if side == "home" else away if side == "away" else "The favourite"
    return f"{team} avoided defeat" if landed else f"{team} lost"


def _comeback_landed_html(row: Mapping[str, Any], detail: Mapping[str, Any]) -> str:
    """ "✅ Comeback landed · Chelsea 2-1 Crystal Palace" / "0-1 at 81′ → 2-1 at full
    time. Chelsea avoided defeat, so the bet won." Both channels: the paid lay and
    the free double chance win on the same results."""
    home = row.get("home_team") or detail.get("home_team") or ""
    away = row.get("away_team") or detail.get("away_team") or ""
    fire = _score(detail.get("fire_score") or row.get("score"))
    settle = _score(detail.get("settle_score"))
    fire_at = _plain_minute(
        row.get("minute") if row.get("minute") is not None else detail.get("fire_minute")
    )
    head = "✅ <b>Comeback landed</b>"
    home_away = settle.split("-")
    if len(home_away) == 2 and home and away:
        head = f"{head} · {_esc(home)} {_esc(home_away[0])}-{_esc(home_away[1])} {_esc(away)}"
    story = _esc(_comeback_result(row, detail, landed=True))
    if fire and settle:
        at = f" at {fire_at}" if fire_at else ""
        return f"{head}\n{_esc(fire)}{at} → {_esc(settle)} at full time. {story}, so the bet won."
    return f"{head}\n{story}, so the bet won."


def miss_blocks(row: Mapping[str, Any]) -> dict[str, str]:
    """Pieces of a miss reply (X only): ``miss_line`` and ``miss_strategy``."""
    detail = _payload(row.get("detail"))
    home = _esc(row.get("home_team") or detail.get("home_team"))
    away = _esc(row.get("away_team") or detail.get("away_team"))
    key = str(row.get("strategy_key") or "")
    # The board's "Bar" means nothing on its own in a reply.
    short = _esc("Form Bar" if key == "delta_goal" else short_label_for(key))
    side = str(row.get("team") or detail.get("team") or "").lower()
    trigger = _trigger_name(side if side in ("home", "away") else "", home, away)
    if _is_comeback(key, detail):
        # "Crystal Palace held on · 0-1" / "↺ Comeback for Chelsea"
        leader = away if side == "home" else home if side == "away" else ""
        head = f"{leader} held on" if leader else _esc(_comeback_result(row, detail, landed=False))
        settle = _score(detail.get("settle_score"))
        if settle:
            head = f"{head} · {_esc(settle)}"
        strategy = f"<b>{short} Comeback</b>"
        if trigger:
            strategy = f"{strategy} for <b>{trigger}</b>"
        return {"miss_line": head, "miss_strategy": strategy}
    if key == "fh_goal":
        return {"miss_line": "No goal before half-time", "miss_strategy": f"<b>{short} goal</b>"}
    window = _success_window(row, detail)
    if window is None:
        head = "No goal arrived"
    else:
        head = f"No goal arrived within {_plain_minute(window)}"
    strategy = f"<b>{short}</b> for <b>{trigger}</b>" if trigger else f"<b>{short}</b>"
    return {"miss_line": head, "miss_strategy": strategy}


def alert_blocks(
    rows: Sequence[Mapping[str, Any]],
    *,
    with_score: bool = False,
) -> dict[str, str]:
    """The pieces ``format_alert_html`` / ``format_joint_html`` are made of, as HTML.

    Keys: ``versus`` (match line, firing team bold), ``strategy_lines`` (one
    line per strategy) and ``stats`` (the stat lines, empty when there are none).
    Templates place these; the wording inside them stays here.
    """
    if not rows:
        return {"versus": "", "strategy_lines": "", "stats": ""}
    if len(rows) == 1:
        row = rows[0]
        payload = _payload(row.get("payload"))
        home = _esc(row.get("home_team"))
        away = _esc(row.get("away_team"))
        key = str(row.get("strategy_key") or "")
        short = _esc(short_label_for(key))
        name = _esc(ALERT_NAMES.get(key) or short)
        side = _trigger_side(row, payload)
        trigger = _trigger_name(side, home, away)
        return {
            "versus": _versus_line(
                side,
                home,
                away,
                _minute(row.get("minute")),
                with_score=with_score,
                score=row.get("score"),
            ),
            "strategy_lines": _title_line(short, name, row, key, payload, trigger=trigger),
            "stats": "\n".join(_stat_block(key, payload, row.get("minute"))),
        }
    ordered = sorted(rows, key=_strategy_sort_key)
    first = ordered[0]
    merged = _merged_payload(ordered)
    home = _esc(first.get("home_team"))
    away = _esc(first.get("away_team"))
    sides = {_trigger_side(row, _payload(row.get("payload"))) for row in ordered}
    sides.discard("")
    titles: list[str] = []
    for row in ordered:
        row_payload = _payload(row.get("payload"))
        key = str(row.get("strategy_key") or "")
        short = _esc(short_label_for(key))
        name = _esc(ALERT_NAMES.get(key) or short)
        trigger = _trigger_name(_trigger_side(row, row_payload), home, away)
        titles.append(_title_line(short, name, row, key, row_payload, trigger=trigger))
    return {
        "versus": _versus_line(
            "",
            home,
            away,
            _minute(first.get("minute")),
            with_score=with_score,
            score=first.get("score"),
            bold_sides=sides,
        ),
        "strategy_lines": "\n".join(titles),
        "stats": "\n".join(_stat_block(lead_key(ordered), merged, first.get("minute"))),
    }


def goal_blocks(row: Mapping[str, Any]) -> dict[str, str]:
    """Pieces of a GOAL reply: ``lede`` (the fire lines), ``goal_line`` and the raw parts."""
    detail = _payload(row.get("detail"))
    payload = _payload(row.get("payload"))
    if not payload.get("league") and detail.get("league"):
        payload = {**payload, "league": detail.get("league")}
    key = str(row.get("strategy_key") or "")
    fire = _score(detail.get("fire_score"))
    settle = _score(detail.get("settle_score"))
    goal_at = _minute_int(detail.get("goal_minute"))
    settle_at = _minute_int(detail.get("settle_minute"))
    clock = _plain_minute(goal_at if goal_at is not None else settle_at)
    if _is_comeback(key, detail):
        head = _comeback_result(row, detail, landed=True)
    else:
        head = f"GOAL at {clock}" if clock else "GOAL"
    if fire and settle:
        head = f"{head} · {fire} → {settle}"
    elif settle:
        head = f"{head} · {settle}"
    fire_minute = row.get("minute")
    if fire_minute is None:
        fire_minute = detail.get("fire_minute")
    lede = format_alert_html(
        {
            "home_team": row.get("home_team") or detail.get("home_team"),
            "away_team": row.get("away_team") or detail.get("away_team"),
            "minute": fire_minute,
            "strategy_key": key,
            "team": row.get("team") or detail.get("team"),
            "value": row.get("value"),
            "payload": payload,
        },
        compact=True,
    )
    return {
        "lede": lede,
        "goal_line": _esc(head),
        "goal_minute": clock,
        "fire_score": _esc(fire),
        "settle_score": _esc(settle),
    }


def value_text(row: Mapping[str, Any]) -> str:
    """The reading shown in a title line, e.g. ``8.4 / 12.0``. Plain text."""
    return _value_over_ceiling(row.get("value"), key=str(row.get("strategy_key") or ""))


def _success_window(row: Mapping[str, Any], detail: Mapping[str, Any]) -> int | None:
    if detail.get("infinite_ttl"):
        return None
    stored = _minute_int(detail.get("success_window_minutes"))
    if stored is not None:
        return stored
    key = str(row.get("strategy_key") or "") or None
    rule = rule_for_alert(strategy_slot=None, strategy_key=key, rules=DEFAULT_RULES)
    if rule.infinite_ttl:
        return None
    return int(rule.success_window_minutes)


def _trigger_side(row: Mapping[str, Any], payload: Mapping[str, Any]) -> str:
    side = str(row.get("team") or payload.get("team") or "").lower()
    if side in ("home", "away"):
        return side
    return ""


def _trigger_name(side: str, home: str, away: str) -> str:
    if side == "home":
        return home
    if side == "away":
        return away
    return ""


def _title_line(
    short: str,
    name: str,
    row: Mapping[str, Any],
    key: str,
    payload: Mapping[str, Any],
    *,
    trigger: str,
) -> str:
    if key == "delta_goal":
        return _form_bar_title(row.get("value"), trigger=trigger)
    if key == "comeback":
        return _comeback_title(short, row.get("value"), trigger=trigger)
    if key == "fh_goal":
        return _first_half_title(short, row.get("value"))
    shown = _value_over_ceiling(row.get("value"), key=key)
    if short == name:
        head = f"<b>{short}</b>: {shown}" if shown else f"<b>{short}</b>"
    elif shown:
        head = f"<b>{short}</b> ({name}): {shown}"
    else:
        head = f"<b>{short}</b> ({name})"
    if trigger:
        return f"{head} for <b>{trigger}</b>"
    return head


def _form_bar_title(raw: object, *, trigger: str) -> str:
    """ "Form Bar: <team> recent form expects 1 more goal (+1.2)"."""
    try:
        gap = float(raw)
    except (TypeError, ValueError):
        gap = None
    if gap is None or not trigger:
        return f"<b>Form Bar</b> for <b>{trigger}</b>" if trigger else "<b>Form Bar</b>"
    goals = max(1, int(gap + 0.5))
    noun = "goal" if goals == 1 else "goals"
    return f"<b>Form Bar</b>: <b>{trigger}</b> recent form expects {goals} more {noun} (+{gap:.1f})"


def _percent(raw: object) -> str:
    try:
        return f"{float(raw):.0f}%"  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return ""


def _comeback_title(short: str, raw: object, *, trigger: str) -> str:
    """ "↺ Comeback: <favourite>, the favourite, are a goal down".

    No model chance: next to the lay it reads as "the bet is overpriced" whenever
    the model sits below the market (28% vs the lay's 35% on Chelsea, 2 Dec).
    ``raw`` is kept for the call shape.
    """
    del raw
    head = f"<b>{short} Comeback</b>"
    if not trigger:
        return head
    return f"{head}: <b>{trigger}</b>, the favourite, are a goal down"


def _first_half_title(short: str, raw: object) -> str:
    """ "1H goal: 82% chance of a goal before half-time"."""
    head = f"<b>{short} goal</b>"
    pct = _percent(raw)
    return f"{head}: {pct} chance of a goal before half-time" if pct else head


def comeback_lay(row: Mapping[str, Any]) -> tuple[str, str, float | None] | None:
    """(leader side, leader name, leader's live price) a Comeback alert lays, or None."""
    if str(row.get("strategy_key") or "") != "comeback":
        return None
    payload = _payload(row.get("payload"))
    side = _trigger_side(row, payload)
    if not side:
        return None
    leader = "away" if side == "home" else "home"
    name = str(row.get(f"{leader}_team") or payload.get(leader) or "")
    detail = payload.get("comeback")
    price: float | None = None
    if isinstance(detail, Mapping):
        try:
            price = float(detail.get("leader_live"))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            price = None
    return leader, name, price


def _is_comeback(key: str, detail: Mapping[str, Any]) -> bool:
    return key == "comeback" or detail.get("market") == "avoid_defeat"


def _strategy_sort_key(row: Mapping[str, Any]) -> tuple[int, int, int]:
    rank = strategy_rank(str(row.get("strategy_key") or ""))
    try:
        slot = int(row.get("strategy_slot") or 0)
    except (TypeError, ValueError):
        slot = 0
    try:
        alert_id = int(row.get("id") or 0)
    except (TypeError, ValueError):
        alert_id = 0
    return rank, slot, alert_id


def _merged_payload(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    for row in rows:
        payload = _payload(row.get("payload"))
        for key, value in payload.items():
            # First one wins: rows come lead first, so the lead's numbers are used.
            if value not in (None, "", {}, []) and key not in merged:
                merged[key] = value
    return merged


def _versus_line(
    side: str,
    home: str,
    away: str,
    minute: str,
    *,
    with_score: bool,
    score: object = None,
    bold_sides: set[str] | None = None,
) -> str:
    bold = bold_sides if bold_sides is not None else {side} if side else set()
    home_html = f"<b>{home}</b>" if "home" in bold else home
    away_html = f"<b>{away}</b>" if "away" in bold else away
    parts = [f"{home_html} vs {away_html}"]
    if with_score:
        scored = _score(score)
        if scored:
            parts.append(scored)
    if minute:
        parts.append(minute)
    return " · ".join(parts)


def stat_parts(key: str, payload: Mapping[str, Any], minute: object) -> dict[str, str]:
    """The stat lines under an alert, one by one, as HTML.

    ``heading`` (Last 5/10 mins, Δ5′ and Δ10′ only), ``note`` (Form Bar's note)
    and one line per stat in ``STAT_KEYS``, empty when it's 0 - 0 or missing.
    Δ5′ uses the last 5 minutes, Δ10′ the last 10 (whole match if that window
    is missing), every other strategy the whole match so far.
    """
    parts = {"heading": "", "note": "", **{stat: "" for stat, _, _ in STAT_KEYS}}
    source: Mapping[str, Any] | None = payload
    span = 0
    if key == "delta_5min":
        window = payload.get("last_5min")
        source, span = (window, 5) if isinstance(window, Mapping) else (None, 0)
    elif key == "pressure_index" and isinstance(payload.get("last_10min"), Mapping):
        source, span = payload["last_10min"], 10
    elif key == "delta_goal":
        form_bar = payload.get("form_bar")
        note = form_bar.get("note") if isinstance(form_bar, Mapping) else None
        parts["note"] = _esc(note) if note else ""
    if source is None:
        return parts
    for stat, label, percent in STAT_KEYS:
        parts[stat] = _pair_line(source.get(stat), label, percent=percent)
    if span and any(parts[stat] for stat, _, _ in STAT_KEYS):
        parts["heading"] = _window_heading(source, minute, span=span)
    return parts


MATCH_STAT_KEYS: tuple[tuple[str, str, bool], ...] = (
    *STAT_KEYS,
    ("attacks", "Attacks", False),
    ("yc", "Yellow cards", False),
    ("rc", "Red cards", False),
)
"""Whole-match stat lines: the five under every alert plus attacks and cards."""

_TAG_NAME = {"yc": "yellow", "rc": "red"}


def fixed_stat_parts(payload: Mapping[str, Any], minute: object) -> dict[str, str]:
    """Stat lines for one fixed span each, whatever strategy fired, as HTML.

    Keys are ``l5_*`` (last 5 minutes), ``l10_*`` (last 10) and ``match_*``
    (whole match so far): ``*_heading``, one line per stat (empty when it's
    0 - 0 or missing) and ``*_stats`` (heading plus the five usual lines).
    A heading is empty when none of its five lines has anything to show.
    """
    parts: dict[str, str] = {}
    spans: tuple[tuple[str, object, int, tuple[tuple[str, str, bool], ...]], ...] = (
        ("l5", payload.get("last_5min"), 5, STAT_KEYS),
        ("l10", payload.get("last_10min"), 10, STAT_KEYS),
        ("match", payload, 0, MATCH_STAT_KEYS),
    )
    for prefix, raw, span, keys in spans:
        source = raw if isinstance(raw, Mapping) else {}
        for stat, label, percent in keys:
            name = _TAG_NAME.get(stat, stat)
            parts[f"{prefix}_{name}"] = _pair_line(source.get(stat), label, percent=percent)
        five = [parts[f"{prefix}_{stat}"] for stat, _, _ in STAT_KEYS]
        heading = ""
        if any(five):
            heading = _window_heading(source, minute, span=span) if span else _match_heading(minute)
        parts[f"{prefix}_heading"] = heading
        parts[f"{prefix}_stats"] = "\n".join(line for line in (heading, *five) if line)
    return parts


def _match_heading(minute: object) -> str:
    end = _minute_int(minute)
    return f"<b>Whole match (0′-{end}′):</b>" if end is not None else "<b>Whole match:</b>"


def _stat_block(key: str, payload: Mapping[str, Any], minute: object) -> list[str]:
    parts = stat_parts(key, payload, minute)
    order = ("heading", "note", *(stat for stat, _, _ in STAT_KEYS))
    return [parts[name] for name in order if parts[name]]


def _window_heading(window: Mapping[str, Any], minute: object, *, span: int) -> str:
    start = _minute_int(window.get("start"))
    end = _minute_int(window.get("end"))
    if end is None:
        end = _minute_int(minute)
    if start is not None and end is not None:
        return f"<b>Last {span} mins ({start}′-{end}′):</b>"
    return f"<b>Last {span} mins:</b>"


def _pair_line(raw: object, label: str, *, percent: bool) -> str:
    if not isinstance(raw, Mapping):
        return ""
    try:
        home = int(raw.get("home") or 0)
        away = int(raw.get("away") or 0)
    except (TypeError, ValueError):
        return ""
    if home == 0 and away == 0:
        return ""
    return f"{label}: {_bold_bigger(home, away, percent=percent)}"


def _bold_bigger(home: int, away: int, *, percent: bool) -> str:
    home_s = f"{home}%" if percent else str(home)
    away_s = f"{away}%" if percent else str(away)
    if home > away:
        return f"<b>{home_s}</b> - {away_s}"
    if away > home:
        return f"{home_s} - <b>{away_s}</b>"
    return f"{home_s} - {away_s}"


def _payload(raw: object) -> Mapping[str, Any]:
    if isinstance(raw, str) and raw.strip():
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return {}
    if isinstance(raw, Mapping):
        return raw
    return {}


def league_label(payload: Mapping[str, Any]) -> str:
    """League name, HTML-safe, with its star rating when the league has one:
    "Thai League 1 ★★★★" (the scanner stamps ``league_rating`` on the alert)."""
    league = _esc(payload.get("league") or "")
    rating = payload.get("league_rating")
    stars = rating.get("stars") if isinstance(rating, Mapping) else 0
    try:
        stars = max(0, min(5, int(stars or 0)))
    except (TypeError, ValueError):
        stars = 0
    return f"{league} {'★' * stars}" if league and stars else league


def _esc(value: object) -> str:
    return html.escape(str(value or ""), quote=True)


def _score(raw: object) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    return text.replace("–", "-")


def _minute_int(raw: object) -> int | None:
    if raw is None or raw == "":
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _plain_minute(raw: object) -> str:
    value = _minute_int(raw)
    if value is None:
        return f"{raw}′" if raw not in (None, "") else ""
    return f"{value}′"


def _minute(raw: object) -> str:
    return _plain_minute(raw)


def _value_over_ceiling(raw: object, *, key: str) -> str:
    if raw is None or raw == "":
        return ""
    try:
        numeric = float(raw)
    except (TypeError, ValueError):
        return ""
    ceiling, digits, suffix = ALERT_CEILING.get(key, (None, 1, ""))
    if digits <= 0:
        shown = f"{numeric:.0f}{suffix}"
        cap = f"{ceiling:.0f}{suffix}" if ceiling is not None else ""
    else:
        shown = f"{numeric:.{digits}f}{suffix}"
        cap = f"{ceiling:.{digits}f}{suffix}" if ceiling is not None else ""
    if cap:
        return f"{shown} / {cap}"
    return shown
