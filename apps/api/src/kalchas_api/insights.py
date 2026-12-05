"""The numbers behind the admin Overview, Results and Visitors pages.

Everything here is a pure function over rows the routes already loaded --
alert results shaped by ``admin._result_item`` and visits shaped by
``visitors.visit_item`` -- so the maths is testable without a database.

Days are the admin's own calendar days (`tz` from the browser), and every
period is compared with the period of the same length right before it.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from statistics import median
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

WEEKDAYS: tuple[str, ...] = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
CLOCKS: tuple[str, ...] = ("1-15", "16-30", "31-45", "46-60", "61-75", "76+")
SETTLED = frozenset({"Confirmed", "Expired"})
BOUNCE_SECONDS = 15
ENGAGED_SECONDS = 60
DURATION_BUCKETS: tuple[tuple[str, int, int | None], ...] = (
    ("<15s", 0, 15),
    ("15-60s", 15, 60),
    ("1-3 min", 60, 180),
    ("3-10 min", 180, 600),
    ("10-30 min", 600, 1800),
    ("30 min+", 1800, None),
)


def resolve_zone(name: str | None) -> tuple[tzinfo, str]:
    try:
        return ZoneInfo(name or "UTC"), name or "UTC"
    except (ZoneInfoNotFoundError, ValueError):
        return UTC, "UTC"


@dataclass(frozen=True)
class Window:
    """Inclusive run of local calendar days."""

    first: date
    last: date
    tz: tzinfo

    @property
    def days(self) -> int:
        return (self.last - self.first).days + 1

    @property
    def start(self) -> datetime:
        return datetime.combine(self.first, time.min, tzinfo=self.tz)

    @property
    def end(self) -> datetime:
        return datetime.combine(self.last + timedelta(days=1), time.min, tzinfo=self.tz)

    def previous(self) -> Window:
        return Window(
            self.first - timedelta(days=self.days), self.first - timedelta(days=1), self.tz
        )

    def widen_to(self, days: int) -> Window:
        """Same last day, at least `days` long (charts keep 14 days of context)."""
        if self.days >= days:
            return self
        return Window(self.last - timedelta(days=days - 1), self.last, self.tz)

    def contains(self, at: datetime | None) -> bool:
        return at is not None and self.start <= at < self.end

    def each_day(self) -> list[date]:
        return [self.first + timedelta(days=i) for i in range(self.days)]

    def as_dict(self) -> dict[str, Any]:
        return {"first": self.first.isoformat(), "last": self.last.isoformat(), "days": self.days}


def window_from_params(
    *,
    days: int | None,
    since: str | None,
    until: str | None,
    zone: tzinfo,
    today: date | None = None,
    max_days: int = 400,
) -> Window:
    """`since`/`until` (YYYY-MM-DD, inclusive) win over `days`; never past today."""
    today = today or datetime.now(zone).date()
    if since and until:
        first, last = date.fromisoformat(since[:10]), date.fromisoformat(until[:10])
        if last < first:
            first, last = last, first
        last = min(last, today)
        first = max(min(first, last), last - timedelta(days=max_days - 1))
        return Window(first, last, zone)
    n = max(1, min(int(days or 7), max_days))
    return Window(today - timedelta(days=n - 1), today, zone)


def parse_time(value: Any) -> datetime | None:
    """ISO string or datetime to an aware datetime (naive means UTC)."""
    if not value:
        return None
    if isinstance(value, datetime):
        at = value
    else:
        try:
            at = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def _rate(confirmed: int, settled: int) -> float | None:
    return confirmed / settled if settled else None


# ---------------------------------------------------------------- results


def _factors(row: Mapping[str, Any]) -> Mapping[str, Any]:
    raw = row.get("factors")
    return raw if isinstance(raw, Mapping) else {}


def _minutes_to_goal(row: Mapping[str, Any]) -> int | None:
    if row.get("state") != "Confirmed":
        return None
    try:
        gap = int(row["settle_minute"]) - int(row["minute"])
    except (KeyError, TypeError, ValueError):
        return None
    return gap if gap >= 0 else None


def alert_stats(rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    total = confirmed = expired = void = 0
    gaps: list[int] = []
    for row in rows:
        total += 1
        state = row.get("state")
        if state == "Confirmed":
            confirmed += 1
            gap = _minutes_to_goal(row)
            if gap is not None:
                gaps.append(gap)
        elif state == "Expired":
            expired += 1
        elif state == "Void":
            void += 1
    settled = confirmed + expired
    return {
        "total": total,
        "confirmed": confirmed,
        "expired": expired,
        "void": void,
        "open": total - settled - void,
        "settled": settled,
        "hit_rate": _rate(confirmed, settled),
        "median_to_goal": median(gaps) if gaps else None,
    }


def _day_of(row: Mapping[str, Any], zone: tzinfo) -> date | None:
    at = parse_time(row.get("created_at"))
    return at.astimezone(zone).date() if at else None


def daily_hits(rows: Sequence[Mapping[str, Any]], window: Window) -> list[dict[str, Any]]:
    by_day: dict[date, list[Mapping[str, Any]]] = defaultdict(list)
    for row in rows:
        day = _day_of(row, window.tz)
        if day is not None:
            by_day[day].append(row)
    out = []
    for day in window.each_day():
        stats = alert_stats(by_day.get(day, []))
        out.append(
            {
                "date": day.isoformat(),
                "total": stats["total"],
                "confirmed": stats["confirmed"],
                "settled": stats["settled"],
                "hit_rate": stats["hit_rate"],
            }
        )
    return out


_SCORE_LABELS = {
    "0-0": "0-0",
    "level": "Level, not 0-0",
    "leading": "Trigger side leading",
    "trailing": "Trigger side trailing",
}


def _price(value: Any) -> float | None:
    try:
        price = float(value)
    except (TypeError, ValueError):
        return None
    return price if price > 1 else None


def kickoff_role(row: Mapping[str, Any]) -> str | None:
    """`Favourite` or `Underdog`: the trigger side's kickoff price against the
    other side's. `None` without both prices, or when they are equal."""
    factors = _factors(row)
    home, away = _price(factors.get("odds_home")), _price(factors.get("odds_away"))
    team = row.get("team")
    own, other = (
        (home, away) if team == "home" else (away, home) if team == "away" else (None, None)
    )
    if own is None or other is None or own == other:
        return None
    return "Favourite" if own < other else "Underdog"


def _slice_dims(zone: tzinfo) -> tuple[tuple[str, Callable[[Mapping[str, Any]], Any]], ...]:
    def clock(row: Mapping[str, Any]) -> str | None:
        bucket = _factors(row).get("clock_bucket")
        return f"{bucket}'" if bucket else None

    def half(row: Mapping[str, Any]) -> str | None:
        return {"1H": "1st half", "2H": "2nd half"}.get(str(_factors(row).get("half") or ""))

    def sweet(row: Mapping[str, Any]) -> str | None:
        flag = _factors(row).get("sweet_spot")
        if flag is None:
            return None
        return "Inside sweet spot" if flag else "Outside sweet spot"

    def weekday(row: Mapping[str, Any]) -> str | None:
        at = parse_time(row.get("created_at"))
        return WEEKDAYS[at.astimezone(zone).weekday()] if at else None

    def known(value: Any) -> str | None:
        text = str(value or "").strip()
        return text if text and text != "unknown" else None

    return (
        ("Minute", clock),
        ("Half", half),
        ("Score", lambda row: _SCORE_LABELS.get(str(_factors(row).get("score_state") or ""))),
        ("Kickoff odds", lambda row: known(_factors(row).get("odds_bucket"))),
        ("Kickoff role", kickoff_role),
        # Chance given for the alerted team to score before full time.
        ("Scoring chance", lambda row: known(_factors(row).get("chance_bucket"))),
        ("Side", lambda row: {"home": "Home team", "away": "Away team"}.get(row.get("team") or "")),
        ("Sweet spot", sweet),
        ("Time since last goal", lambda row: known(_factors(row).get("tslg_bucket"))),
        ("League", lambda row: known(row.get("league"))),
        ("Country", lambda row: known(_factors(row).get("country"))),
        ("Weekday", weekday),
    )


def slices(rows: Sequence[Mapping[str, Any]], zone: tzinfo) -> list[dict[str, Any]]:
    """Hit rate of every value of every dimension, settled alerts only."""
    out: list[dict[str, Any]] = []
    settled = [row for row in rows if row.get("state") in SETTLED]
    for dim, getter in _slice_dims(zone):
        buckets: dict[str, list[int]] = {}
        for row in settled:
            label = getter(row)
            if not label:
                continue
            bucket = buckets.setdefault(str(label), [0, 0])
            bucket[1] += 1
            if row.get("state") == "Confirmed":
                bucket[0] += 1
        for label, (confirmed, n) in buckets.items():
            out.append(
                {
                    "dim": dim,
                    "label": label,
                    "n": n,
                    "confirmed": confirmed,
                    "hit_rate": confirmed / n,
                }
            )
    return out


def best_slice(rows: Sequence[Mapping[str, Any]], zone: tzinfo) -> dict[str, Any] | None:
    """The slice that beats this strategy's own rate by the most, on enough alerts."""
    stats = alert_stats(rows)
    if stats["settled"] < 10 or stats["hit_rate"] is None:
        return None
    floor = max(10, int(stats["settled"] * 0.15))
    better = [
        item
        for item in slices(rows, zone)
        if item["n"] >= floor and item["hit_rate"] > stats["hit_rate"]
    ]
    if not better:
        return None
    return max(better, key=lambda item: (item["hit_rate"], item["n"]))


def clock_matrix(rows: Sequence[Mapping[str, Any]], keys: Sequence[str]) -> dict[str, Any]:
    cells: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0])
    for row in rows:
        if row.get("state") not in SETTLED:
            continue
        bucket = _factors(row).get("clock_bucket")
        if bucket not in CLOCKS:
            continue
        cell = cells[(str(row.get("strategy")), str(bucket))]
        cell[1] += 1
        if row.get("state") == "Confirmed":
            cell[0] += 1
    return {
        "columns": list(CLOCKS),
        "rows": [
            {
                "strategy": key,
                "cells": [
                    {"confirmed": cells[(key, c)][0], "settled": cells[(key, c)][1]} for c in CLOCKS
                ],
            }
            for key in keys
        ],
    }


_SIDE_GROUPS: tuple[tuple[str, tuple[str, ...], Callable[[Mapping[str, Any]], str | None]], ...] = (
    (
        "Side",
        ("Home", "Away"),
        lambda row: {"home": "Home", "away": "Away"}.get(row.get("team") or ""),
    ),
    ("Kickoff odds", ("Favourite", "Underdog"), kickoff_role),
    (
        "Score at fire",
        ("0-0", "Level", "Leading", "Trailing"),
        lambda row: {
            "0-0": "0-0",
            "level": "Level",
            "leading": "Leading",
            "trailing": "Trailing",
        }.get(str(_factors(row).get("score_state") or "")),
    ),
)


def side_matrix(rows: Sequence[Mapping[str, Any]], keys: Sequence[str]) -> dict[str, Any]:
    """Hit rate per strategy by who it fired for: home or away, kickoff favourite
    or underdog, and the trigger side's score. Each group counts an alert once;
    an alert with no reading for a group (no kickoff odds) is left out of it."""
    cells: dict[tuple[str, str, str], list[int]] = defaultdict(lambda: [0, 0])
    for row in rows:
        if row.get("state") not in SETTLED:
            continue
        for group, _labels, getter in _SIDE_GROUPS:
            label = getter(row)
            if not label:
                continue
            cell = cells[(str(row.get("strategy")), group, label)]
            cell[1] += 1
            if row.get("state") == "Confirmed":
                cell[0] += 1
    columns = [
        {"group": group, "label": label} for group, labels, _ in _SIDE_GROUPS for label in labels
    ]
    return {
        "columns": columns,
        "rows": [
            {
                "strategy": key,
                "cells": [
                    {
                        "confirmed": cells[(key, c["group"], c["label"])][0],
                        "settled": cells[(key, c["group"], c["label"])][1],
                    }
                    for c in columns
                ],
            }
            for key in keys
        ],
    }


def strategy_order(rows: Iterable[Mapping[str, Any]], known: Sequence[str]) -> list[str]:
    """Current strategies in slot order, then any retired key that still has rows."""
    seen = {str(row.get("strategy")) for row in rows if row.get("strategy")}
    return list(known) + sorted(seen - set(known))


def results_insights(
    rows: Sequence[Mapping[str, Any]],
    *,
    window: Window,
    known_keys: Sequence[str],
    selected: Sequence[str] = (),
) -> dict[str, Any]:
    """Everything the Results page draws. `rows` must cover the previous window
    and 14 days of trend before `window.last`."""
    zone = window.tz
    prev = window.previous()
    trend = window.widen_to(14)
    chart = trend if window.days == 1 else window

    def within(w: Window, items: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
        return [row for row in items if w.contains(parse_time(row.get("created_at")))]

    picked = [row for row in rows if not selected or row.get("strategy") in selected]
    cur_all, prev_all = within(window, rows), within(prev, rows)
    cur, previous = within(window, picked), within(prev, picked)
    trend_window = Window(window.last - timedelta(days=13), window.last, zone)
    keys = strategy_order(cur_all, known_keys)

    by_strategy = []
    for key in keys:
        mine = [row for row in cur_all if row.get("strategy") == key]
        theirs_prev = [row for row in prev_all if row.get("strategy") == key]
        trend_rows = within(trend_window, (row for row in rows if row.get("strategy") == key))
        by_strategy.append(
            {
                "strategy": key,
                "current": alert_stats(mine),
                "previous": alert_stats(theirs_prev),
                "trend": [day["hit_rate"] for day in daily_hits(trend_rows, trend_window)],
                "best_slice": best_slice(mine, zone),
            }
        )
    return {
        "window": window.as_dict(),
        "previous_window": prev.as_dict(),
        "chart_window": chart.as_dict(),
        "summary": alert_stats(cur),
        "previous": alert_stats(previous),
        "daily": daily_hits(within(chart, picked), chart),
        "by_strategy": by_strategy,
        "overall_hit_rate": alert_stats(cur_all)["hit_rate"],
        "matrix": clock_matrix(cur_all, keys),
        "side_matrix": side_matrix(cur_all, keys),
        "slices": slices(cur, zone),
    }


# ---------------------------------------------------------------- visitors


def visitor_key(item: Mapping[str, Any]) -> str:
    # Anonymous rows have no id; masked IP + UA is the best stand-in.
    return item.get("visitor_id") or f"anon:{item.get('ip')}:{item.get('user_agent')}"


def _started(item: Mapping[str, Any], zone: tzinfo) -> datetime | None:
    at = parse_time(item.get("first_seen"))
    return at.astimezone(zone) if at else None


def visit_stats(items: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    people: dict[str, dict[str, bool]] = {}
    for item in items:
        p = people.setdefault(
            visitor_key(item),
            {
                "returning": False,
                "engaged": False,
                "match": False,
                "tg": False,
                "paid": False,
                "wl": False,
            },
        )
        p["returning"] |= bool(item.get("returning"))
        p["engaged"] |= int(item.get("duration_seconds") or 0) >= ENGAGED_SECONDS
        p["match"] |= bool(item.get("matches"))
        p["tg"] |= bool(item.get("telegram_free") or item.get("telegram_paid"))
        p["paid"] |= bool(item.get("telegram_paid"))
        p["wl"] |= _opened_watchlist(item)
    n = len(people)
    visits = len(items)

    def count(flag: str) -> int:
        return sum(1 for p in people.values() if p[flag])

    durations = [int(item.get("duration_seconds") or 0) for item in items]
    return {
        "visitors": n,
        "visits": visits,
        "median_seconds": median(durations) if durations else None,
        "returning_share": count("returning") / n if n else None,
        "bounce_rate": sum(1 for d in durations if d < BOUNCE_SECONDS) / visits if visits else None,
        "engaged": count("engaged"),
        "match_viewers": count("match"),
        "telegram_visitors": count("tg"),
        "paid_visitors": count("paid"),
        "telegram_rate": count("tg") / n if n else None,
        "watchlist_visitors": count("wl"),
        "watchlist_rate": count("wl") / n if n else None,
    }


def _opened_watchlist(item: Mapping[str, Any]) -> bool:
    return any(str(e).startswith("in:") for e in item.get("watchlist") or [])


WATCHLIST_WAYS_IN = (
    ("in:hero", "Hero button"),
    ("in:board", "Tag on a board row"),
    ("in:panel", "Match pop-up"),
    ("in:tab", "Mobile Picks tab"),
    ("in:link", "Direct link"),
)
WATCHLIST_INSIDE = (
    ("match", "Opened a match page"),
    ("tomorrow", "Looked at tomorrow"),
    ("past", "Looked at a past day"),
    ("calendar", "Opened the calendar"),
)


def watchlist_usage(
    items: Sequence[Mapping[str, Any]],
    chart_items: Sequence[Mapping[str, Any]],
    chart: Window,
) -> dict[str, Any]:
    """Who opened the watchlist, how they got there, and what they did inside,
    all as unique visitors in `items`. "Inside" shares are of the visitors who
    opened it. `daily` covers the wider `chart` window, for context."""
    events: dict[str, set[str]] = defaultdict(set)
    everyone: set[str] = set()
    for item in items:
        key = visitor_key(item)
        everyone.add(key)
        for event in item.get("watchlist") or []:
            events[str(event)].add(key)
    opened: set[str] = set().union(*(ids for e, ids in events.items() if e.startswith("in:")))
    days: dict[date, dict[str, set[str]]] = {
        day: {"visitors": set(), "opened": set()} for day in chart.each_day()
    }
    for item in chart_items:
        at = _started(item, chart.tz)
        if at is None or at.date() not in days:
            continue
        key = visitor_key(item)
        days[at.date()]["visitors"].add(key)
        if _opened_watchlist(item):
            days[at.date()]["opened"].add(key)
    return {
        "visitors": len(everyone),
        "opened": len(opened),
        "ways_in": [
            {"label": label, "visitors": len(events.get(event, ()))}
            for event, label in WATCHLIST_WAYS_IN
        ],
        "inside": [
            {"label": label, "visitors": len(events.get(event, set()) & opened)}
            for event, label in WATCHLIST_INSIDE
        ],
        "daily": [
            {"date": day.isoformat(), "visitors": len(d["visitors"]), "opened": len(d["opened"])}
            for day, d in days.items()
        ],
    }


def _unique_by(
    items: Sequence[Mapping[str, Any]], getter: Callable[[Mapping[str, Any]], str], top: int
) -> list[dict[str, Any]]:
    groups: dict[str, set[str]] = defaultdict(set)
    for item in items:
        groups[getter(item)].add(visitor_key(item))
    ranked = sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    out = [{"label": label, "visitors": len(ids)} for label, ids in ranked[:top]]
    if len(ranked) > top:
        rest: set[str] = set().union(*(ids for _, ids in ranked[top:]))
        out.append({"label": f"Other ({len(ranked) - top})", "visitors": len(rest), "other": True})
    return out


def _source(item: Mapping[str, Any]) -> str:
    """A tagged link names its channel ("Telegram paid post"); otherwise the
    referring host, or Direct."""
    if item.get("via"):
        return f"{item['via']} post"
    return str(item.get("referrer") or "Direct")


def sources(
    items: Sequence[Mapping[str, Any]], prev_items: Sequence[Mapping[str, Any]] | None
) -> list[dict[str, Any]]:
    groups: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for item in items:
        groups[_source(item)].append(item)
    before: dict[str, set[str]] = defaultdict(set)
    for item in prev_items or []:
        before[_source(item)].add(visitor_key(item))
    out = []
    for name, rows in groups.items():
        stats = visit_stats(rows)
        out.append(
            {
                "source": name,
                "visitors": stats["visitors"],
                "previous": len(before.get(name, ())) if prev_items is not None else None,
                "median_seconds": stats["median_seconds"],
                "telegram_rate": stats["telegram_rate"],
            }
        )
    return sorted(out, key=lambda row: -row["visitors"])


def hourly(items: Sequence[Mapping[str, Any]], zone: tzinfo) -> list[dict[str, int]]:
    hours = [{"hour": h, "new": 0, "returning": 0} for h in range(24)]
    for item in items:
        at = _started(item, zone)
        if at is not None:
            hours[at.hour]["returning" if item.get("returning") else "new"] += 1
    return hours


def week_heatmap(items: Sequence[Mapping[str, Any]], zone: tzinfo) -> list[list[int]]:
    grid = [[0] * 24 for _ in WEEKDAYS]
    for item in items:
        at = _started(item, zone)
        if at is not None:
            grid[at.weekday()][at.hour] += 1
    return grid


def duration_histogram(items: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for label, low, high in DURATION_BUCKETS:
        n = sum(
            1
            for item in items
            if int(item.get("duration_seconds") or 0) >= low
            and (high is None or int(item.get("duration_seconds") or 0) < high)
        )
        out.append({"label": label, "visits": n})
    return out


def top_matches(
    items: Sequence[Mapping[str, Any]], zone: tzinfo = UTC, top: int = 8
) -> list[dict[str, Any]]:
    """The most-viewed matches, each with where its viewers came from.

    ``countries`` counts unique viewers per country code (``""`` = unknown),
    most first; ``date`` is the kick-off day in `zone` when it is known.
    """
    viewers: dict[str, set[str]] = defaultdict(set)
    by_country: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    names: dict[str, Mapping[str, Any]] = {}
    for item in items:
        key = visitor_key(item)
        country = str(item.get("country") or "")
        for match in item.get("matches") or []:
            mid = str(match.get("match_id") if isinstance(match, Mapping) else match)
            viewers[mid].add(key)
            by_country[mid][country].add(key)
            if isinstance(match, Mapping):
                names[mid] = match
    ranked = sorted(viewers.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:top]
    out = []
    for mid, ids in ranked:
        name = names.get(mid) or {}
        kickoff = parse_time(name.get("kickoff"))
        countries = sorted(by_country[mid].items(), key=lambda kv: (-len(kv[1]), kv[0]))
        out.append(
            {
                "match_id": mid,
                "home_team": name.get("home_team"),
                "away_team": name.get("away_team"),
                "league": name.get("league"),
                "date": kickoff.astimezone(zone).date().isoformat() if kickoff else None,
                "viewers": len(ids),
                "countries": [{"label": c, "visitors": len(who)} for c, who in countries],
            }
        )
    return out


def daily_visitors(items: Sequence[Mapping[str, Any]], window: Window) -> list[dict[str, Any]]:
    """Unique visitors per local day, split by whether that visitor was new that day."""
    days: dict[date, dict[str, bool]] = {day: {} for day in window.each_day()}
    for item in items:
        at = _started(item, window.tz)
        if at is None or at.date() not in days:
            continue
        seen = days[at.date()]
        key = visitor_key(item)
        # New on a day = at least one of their visits that day was their first ever.
        seen[key] = seen.get(key, False) or not item.get("returning")
    out = []
    for day, seen in days.items():
        new = sum(1 for is_new in seen.values() if is_new)
        out.append({"date": day.isoformat(), "new": new, "returning": len(seen) - new})
    return out


POST_REACH = timedelta(minutes=30)
"""How long after a post an arrival still counts as "after the post"."""

# Channel names as `kalchas_db.visits.POST_CHANNELS` writes them. Paid ones
# reach people who already subscribe, so they're kept off the timeline by
# default; the public ones are where new visitors can come from.
PUBLIC_CHANNELS = frozenset({"Telegram free", "Discord free", "X"})
PRIVATE_CHANNELS = frozenset({"Telegram paid", "Discord paid"})
POST_KIND_ROWS = {"recap": "Weekly recap", "parlay": "Parlay slip"}
CHANNEL_ORDER = (
    "Telegram free",
    "Discord free",
    "X",
    "Weekly recap",
    "Parlay slip",
    "Telegram paid",
    "Discord paid",
)


def timeline_bucket_minutes(days: int) -> int:
    """Bar width for the visitor timeline: about 24-60 bars whatever the period."""
    if days <= 1:
        return 30
    if days <= 3:
        return 60
    if days <= 7:
        return 180
    return 360


def visitor_timeline(
    items: Sequence[Mapping[str, Any]],
    posts: Sequence[Mapping[str, Any]],
    window: Window,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Arrivals over the period in short bars, with every post marked on them.

    A bar counts unique visitors whose visit *started* in it, split by whether
    that visit was their first, so a post shows up as the bar of people it
    brought in. Bars stop at the one holding `now`. Each post carries the
    visitors who arrived in the `POST_REACH` after it and in the same span
    before it, which is the plain answer to "did that post bring anyone in?".

    `posts` are ``{"at", "kind", "label", "channels", "ref"}``; `items` are
    visits (humans only, the caller's job). A post's ``clicks`` are visitors
    whose visit landed on its own tagged link (``post_ref`` = its ``ref``); a
    channel's are visitors who came in on any of its links.
    """
    size = timedelta(minutes=timeline_bucket_minutes(window.days))
    # Bars follow the local clock, so a clock change makes one bar an hour
    # longer or shorter instead of shifting every bar after it.
    # A local time the spring change skips can map past the next edge, so
    # edges that don't move forward are dropped.
    local0 = window.start.replace(tzinfo=None)
    edges: list[datetime] = []
    step = 0
    while True:
        edge = (local0 + size * step).replace(tzinfo=window.tz).astimezone(UTC)
        step += 1
        if edges and edge <= edges[-1]:
            continue
        edges.append(edge)
        if edge >= window.end or (now is not None and edge > now and len(edges) > 1):
            break
    start, stop = edges[0], edges[-1]
    count = len(edges) - 1
    seen: list[dict[str, bool]] = [{} for _ in range(count)]
    arrivals: list[tuple[datetime, str]] = []

    def bar(at: datetime) -> int:
        return bisect_right(edges, at) - 1

    for item in items:
        at = parse_time(item.get("first_seen"))
        if at is None or not start <= at < stop:
            continue
        key = visitor_key(item)
        arrivals.append((at, key))
        bucket = seen[bar(at)]
        bucket[key] = bucket.get(key, False) or not item.get("returning")

    arrivals.sort()
    times = [at for at, _ in arrivals]
    # Exact clicks: visits that landed on a post's own tagged link.
    by_ref: dict[str, set[str]] = defaultdict(set)
    by_via: dict[str, set[str]] = defaultdict(set)
    for item in items:
        at = parse_time(item.get("first_seen"))
        if at is None or not start <= at < stop:
            continue
        if item.get("post_ref"):
            by_ref[str(item["post_ref"])].add(visitor_key(item))
        if item.get("via"):
            by_via[str(item["via"])].add(visitor_key(item))

    def who(lo: datetime, hi: datetime) -> int:
        return len({key for _, key in arrivals[bisect_left(times, lo) : bisect_left(times, hi)]})

    marked = []
    channels: dict[str, dict[str, int]] = {}
    for post in sorted(posts, key=lambda p: parse_time(p.get("at")) or start):
        at = parse_time(post.get("at"))
        if at is None or not start <= at < stop:
            continue
        kind = post.get("kind") or "alert"
        names = list(post.get("channels") or [])
        after, before = who(at, at + POST_REACH), who(at - POST_REACH, at)
        marked.append(
            {
                "at": at.isoformat(),
                "bucket": bar(at),
                "kind": kind,
                "label": post.get("label") or "",
                "channels": names,
                "public": kind != "alert" or any(c in PUBLIC_CHANNELS for c in names),
                "clicks": len(by_ref.get(str(post.get("ref") or ""), ())),
                "after": after,
                "before": before,
            }
        )
        # Recaps and parlays go out everywhere at once; they get a row of their own.
        for name in names if kind == "alert" else [POST_KIND_ROWS.get(kind, kind)]:
            row = channels.setdefault(name, {"posts": 0, "after": 0, "before": 0})
            row["posts"] += 1
            row["after"] += after
            row["before"] += before
    order = [*CHANNEL_ORDER, *sorted(set(channels) - set(CHANNEL_ORDER))]
    by_channel = [
        {
            "channel": name,
            "public": name not in PRIVATE_CHANNELS,
            "posts": channels[name]["posts"],
            "clicks": len(by_via.get(name, ())),
            "avg_after": channels[name]["after"] / channels[name]["posts"],
            "avg_before": channels[name]["before"] / channels[name]["posts"],
        }
        for name in order
        if name in channels
    ]
    buckets = []
    for i, bucket in enumerate(seen):
        new = sum(1 for is_new in bucket.values() if is_new)
        buckets.append(
            {
                "start": edges[i].isoformat(),
                "new": new,
                "returning": len(bucket) - new,
            }
        )
    return {
        "bucket_minutes": int(size.total_seconds() // 60),
        "reach_minutes": int(POST_REACH.total_seconds() // 60),
        "buckets": buckets,
        "posts": marked,
        "by_channel": by_channel,
    }


def visitors_insights(
    items: Sequence[Mapping[str, Any]],
    *,
    window: Window,
    retained_since: datetime,
    live_now: int | None = None,
    posts: Sequence[Mapping[str, Any]] = (),
    now: datetime | None = None,
) -> dict[str, Any]:
    """Everything the Visitors page draws, likely humans only.

    `items` must cover the previous window and 14 days of chart context.
    The previous period only counts when the visit log still holds all of it.
    """
    zone = window.tz
    humans = [item for item in items if item.get("likely_human")]
    prev = window.previous()
    chart = window.widen_to(14)

    def within(w: Window) -> list[Mapping[str, Any]]:
        return [item for item in humans if w.contains(parse_time(item.get("first_seen")))]

    cur = within(window)
    prev_items = within(prev) if prev.start >= retained_since else None
    countries = _unique_by(cur, lambda item: str(item.get("country") or ""), 7)
    return {
        "window": window.as_dict(),
        "previous_window": prev.as_dict() if prev_items is not None else None,
        "chart_window": chart.as_dict(),
        "live_now": live_now,
        "summary": visit_stats(cur),
        "previous": visit_stats(prev_items) if prev_items is not None else None,
        "daily": daily_visitors(within(chart), chart),
        "hourly": hourly(cur, zone),
        "timeline": visitor_timeline(cur, posts, window, now=now),
        "heatmap": week_heatmap(cur, zone),
        "durations": duration_histogram(cur),
        "sources": sources(cur, prev_items),
        "countries": countries,
        "devices": _unique_by(
            cur, lambda item: str(item.get("device") or "unknown").capitalize(), 3
        ),
        "browsers": _unique_by(cur, lambda item: str(item.get("browser") or "Other"), 5),
        "os": _unique_by(cur, lambda item: str(item.get("os") or "Other"), 5),
        "matches": top_matches(cur, zone),
        "watchlist": watchlist_usage(cur, within(chart), chart),
        "filtered": sum(
            1
            for item in items
            if not item.get("likely_human") and window.contains(parse_time(item.get("first_seen")))
        ),
    }


# ---------------------------------------------------------------- overview


def strategy_drift(
    rows: Sequence[Mapping[str, Any]],
    *,
    today: date,
    zone: tzinfo,
    keys: Sequence[str],
    names: Mapping[str, str],
    min_settled: int = 10,
    drop: float = 0.10,
) -> list[dict[str, Any]]:
    """Strategies whose last 7 days run `drop` or more below their 30 days before."""
    week = Window(today - timedelta(days=6), today, zone)
    base = Window(week.first - timedelta(days=30), week.first - timedelta(days=1), zone)
    out = []
    for key in keys:
        mine = [row for row in rows if row.get("strategy") == key]
        now = alert_stats(row for row in mine if week.contains(parse_time(row.get("created_at"))))
        before = alert_stats(
            row for row in mine if base.contains(parse_time(row.get("created_at")))
        )
        if now["settled"] < min_settled or before["settled"] < min_settled:
            continue
        if now["hit_rate"] is None or before["hit_rate"] is None:
            continue
        if now["hit_rate"] <= before["hit_rate"] - drop:
            gap = round((before["hit_rate"] - now["hit_rate"]) * 100)
            out.append(
                {
                    "level": "warn",
                    "title": f"{names.get(key, key)} is running {gap} pts below its usual rate",
                    "detail": (
                        f"{round(now['hit_rate'] * 100)}% over the last 7 days on "
                        f"{now['settled']} settled vs {round(before['hit_rate'] * 100)}% "
                        "over the 30 days before."
                    ),
                    "go": f"results:{key}",
                }
            )
    return out


def source_spikes(
    items: Sequence[Mapping[str, Any]], *, today: date, zone: tzinfo, min_before: int = 10
) -> list[dict[str, Any]]:
    """Referrers whose visitors this week moved 40%+ either way vs last week."""
    week = Window(today - timedelta(days=6), today, zone)
    last = week.previous()
    humans = [item for item in items if item.get("likely_human")]
    now = {
        row["source"]: row["visitors"]
        for row in sources(
            [i for i in humans if week.contains(parse_time(i.get("first_seen")))], None
        )
    }
    before = {
        row["source"]: row["visitors"]
        for row in sources(
            [i for i in humans if last.contains(parse_time(i.get("first_seen")))], None
        )
    }
    out = []
    for name, prev_n in before.items():
        cur_n = now.get(name, 0)
        if prev_n < min_before:
            continue
        change = (cur_n - prev_n) / prev_n
        if abs(change) >= 0.4:
            out.append(
                {
                    "level": "info",
                    "title": f"{name} traffic is {'up' if change > 0 else 'down'} {abs(round(change * 100))}% this week",
                    "detail": f"{cur_n} visitors over the last 7 days vs {prev_n} the 7 days before.",
                    "go": "visitors",
                }
            )
    return sorted(out, key=lambda item: item["title"])[:3]


def tips_health(
    settings: Mapping[str, Any], *, now: datetime, stale_minutes: int = 60
) -> dict[str, Any]:
    last = parse_time(settings.get("last_polled_at"))
    if last is None:
        return {
            "level": "warn",
            "title": "Tips feed has never been polled",
            "detail": "No poll recorded for /tips.csv.",
            "go": "tips",
        }
    age = (now - last).total_seconds() / 60
    when = f"{round(age)} min ago" if age < 120 else f"{round(age / 60)} h ago"
    if age > stale_minutes:
        return {
            "level": "warn",
            "title": "Tips feed has gone quiet",
            "detail": f"Last polled {when}.",
            "go": "tips",
        }
    return {
        "level": "ok",
        "title": "Tips feed healthy",
        "detail": f"Last polled {when if age >= 1 else 'under a minute ago'}, {int(settings.get('poll_count') or 0):,} polls in total.",
        "go": "tips",
    }
