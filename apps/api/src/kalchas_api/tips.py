"""BFbot tips.csv: same 2.2 columns, served from open alerts."""

from __future__ import annotations

import csv
import io
import json
import logging
import os
import re
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from kalchas_api.admin_auth import require_admin
from kalchas_api.betfair_names import Fixture, correlate, get_fixtures, source_status

logger = logging.getLogger("kalchas.api.tips")

CSV_HEADER = ["Provider", "EventName", "MarketType", "SelectionName", "BetType"]
PROVIDER = "Kalchas"
BET_TYPE = "BACK"
LAY = "LAY"
MATCH_ODDS = "MATCH_ODDS"
LAY_STRATEGIES = frozenset({"comeback"})
"""Strategies whose bet is a lay of the leader on Match Odds, not an Over BACK."""
CORRELATION_PASSTHROUGH = "passthrough"

public_router = APIRouter(tags=["tips"])
admin_router = APIRouter(prefix="/api/admin", tags=["admin-tips"])


class TipsWindowIn(BaseModel):
    alert_window_seconds: int = Field(ge=1, le=3600)


def _dsn() -> str | None:
    return os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL")


def _require_dsn() -> str:
    dsn = _dsn()
    if not dsn:
        raise HTTPException(status_code=503, detail="DATABASE_URL required")
    return dsn


def _clean_name(value: Any) -> str:
    text = re.sub(r"<[^>]+>", "", str(value or "")).strip()
    return text


def _int_token(part: str) -> int:
    digits = "".join(ch for ch in part if ch.isdigit())
    return int(digits) if digits else 0


def _goals_from_score(score: Any) -> tuple[int, int]:
    text = str(score or "0-0").replace("–", "-").replace("—", "-")
    parts = [p.strip() for p in text.split("-")]
    home = _int_token(parts[0]) if parts else 0
    away = _int_token(parts[1]) if len(parts) > 1 else 0
    return home, away


FIRST_HALF_STRATEGIES = frozenset({"fh_goal"})
"""Strategies whose bet is always the first-half Over, whatever the clock reads."""

_FIRST_HALF_STATUS = frozenset({"1H"})
_LATER_STATUS = frozenset({"HT", "2H", "ET", "BT", "P", "PEN", "FT", "AET"})


def _is_first_half(minute: int, status: str | None) -> bool:
    """1st half by the match status when the alert has one: the feed numbers
    first-half stoppage 46', 47'..., which the clock alone reads as the 2nd half.
    At half-time the first-half market is already settled, so HT counts as later."""
    st = str(status or "").upper()
    if st in _FIRST_HALF_STATUS:
        return True
    if st in _LATER_STATUS:
        return False
    return int(minute) <= 45


def market_for(
    score: Any,
    minute: int,
    *,
    status: str | None = None,
    first_half: bool | None = None,
) -> tuple[str, str]:
    """Over current total + 0.5: FIRST_HALF_GOALS_xx in the 1st half, else
    OVER_UNDER_xx. ``first_half`` forces the half (1H goal is always 1st half)."""
    home, away = _goals_from_score(score)
    line = home + away + 0.5
    market_value = f"{int(line * 10):02d}"
    selection = f"Over {line:.1f} Goals".replace(".0", "")
    half_one = _is_first_half(minute, status) if first_half is None else first_half
    if half_one:
        return f"FIRST_HALF_GOALS_{market_value}", selection
    return f"OVER_UNDER_{market_value}", selection


def _json_map(raw: Any) -> dict[str, Any]:
    if isinstance(raw, str) and raw.strip():
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    return raw if isinstance(raw, dict) else {}


def _price(raw: Any) -> float | None:
    try:
        price = float(raw)
    except (TypeError, ValueError):
        return None
    return price if price > 1.0 else None


def tip_price(alert: dict[str, Any], *, first_half: bool) -> float | None:
    """The live price of the line a BACK tip backs (Over goals so far + 0.5, in the
    tip's half), as recorded on the alert when it fired; None when it wasn't.

    ``live_goal_odds`` (h1 / ft, keyed by line) first, then the Over bet's own
    record of the same period and line.
    """
    home, away = _goals_from_score(alert.get("score"))
    line = home + away + 0.5
    period = "h1" if first_half else "ft"
    book = _json_map(alert.get("live_goal_odds")).get(period)
    if isinstance(book, dict):
        entry = book.get(f"{line:.1f}")
        if isinstance(entry, dict) and (found := _price(entry.get("over"))) is not None:
            return found
    bets = _json_map(alert.get("over_bet")).get("bets")
    if isinstance(bets, dict):
        for bet in bets.values():
            if not isinstance(bet, dict) or bet.get("period") != period:
                continue
            try:
                same_line = abs(float(bet.get("line")) - line) < 1e-6
            except (TypeError, ValueError):
                continue
            if same_line and (found := _price(bet.get("price"))) is not None:
                return found
    return None


def below_min_price(alert: dict[str, Any], *, first_half: bool) -> bool:
    """True when the strategy has a minimum tip price and this alert's price is
    under it, or wasn't recorded (no price, no tip)."""
    minimum = _price(alert.get("tips_min_price"))
    if minimum is None:
        return False
    price = tip_price(alert, first_half=first_half)
    return price is None or price < minimum - 1e-9


def event_name_for(home: str, away: str) -> str:
    return f"{home} v {away}"


def _lay_side(alert: dict[str, Any]) -> str | None:
    """The side a lay strategy lays: the team leading the alerted (trailing) favourite."""
    team = str(alert.get("team") or "").lower()
    if team == "home":
        return "away"
    if team == "away":
        return "home"
    return None


def rows_from_alerts(
    alerts: list[dict[str, Any]],
    fixtures: list[Fixture] | None = None,
) -> list[dict[str, Any]]:
    """One CSV row per match and bet: earliest open alert in the window.

    Goal strategies share the match's Over BACK row. Comeback gets its own row,
    a Match Odds LAY of the leading team, so both can go out on one match.
    With `fixtures` (the Betfair list) the event and team names are the Betfair
    spelling; without, the API names pass through untouched.
    """
    grouped: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for alert in alerts:
        match_id = str(alert.get("match_id") or "")
        if not match_id:
            continue
        home = _clean_name(alert.get("home_team"))
        away = _clean_name(alert.get("away_team"))
        strategy = str(alert.get("strategy_key") or "")
        lay_side = _lay_side(alert) if strategy in LAY_STRATEGIES else None
        if strategy in LAY_STRATEGIES and lay_side is None:
            continue
        first_half = (
            True
            if strategy in FIRST_HALF_STRATEGIES
            else _is_first_half(int(alert.get("minute") or 0), alert.get("status_short"))
        )
        if not lay_side and below_min_price(alert, first_half=first_half):
            continue
        key = f"{match_id}:lay:{lay_side}" if lay_side else match_id
        if key not in grouped:
            minute = int(alert.get("minute") or 0)
            score = str(alert.get("score") or "0-0")
            if fixtures is None:
                bf_home, bf_away = home, away
                method, fuzzy = CORRELATION_PASSTHROUGH, None
            else:
                found = correlate(home, away, fixtures)
                bf_home, bf_away = found.home, found.away
                method, fuzzy = found.method, found.fuzzy_applied
            if lay_side:
                market = MATCH_ODDS
                selection = bf_home if lay_side == "home" else bf_away
                bet_type = LAY
            else:
                market, selection = market_for(score, minute, first_half=first_half)
                bet_type = BET_TYPE
            grouped[key] = {
                "match_id": match_id,
                "alert_time": str(alert.get("created_at") or ""),
                "api_home": home,
                "api_away": away,
                "event_name": event_name_for(bf_home, bf_away),
                "market_type": market,
                "selection_name": selection,
                "bet_type": bet_type,
                "correlation_method": method,
                "fuzzy_applied": fuzzy,
                "strategies": [strategy] if strategy else [],
                "minute": minute,
                "score": score,
            }
            order.append(key)
        elif strategy and strategy not in grouped[key]["strategies"]:
            grouped[key]["strategies"].append(strategy)
    return [grouped[key] for key in order]


def render_csv(rows: list[dict[str, Any]]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(CSV_HEADER)
    for row in rows:
        writer.writerow(
            [
                PROVIDER,
                row["event_name"],
                row["market_type"],
                row["selection_name"],
                row.get("bet_type") or BET_TYPE,
            ]
        )
    return buf.getvalue()


def _live_rows(dsn: str, window: int) -> list[dict[str, Any]]:
    from kalchas_db.tips_export import list_open_alerts_in_window_sync

    alerts = list_open_alerts_in_window_sync(dsn, window_seconds=window)
    if not alerts:
        return []
    return rows_from_alerts(alerts, get_fixtures())


def csv_response(body: str) -> Response:
    return Response(
        content=body,
        media_type="text/csv; charset=utf-8",
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "Access-Control-Allow-Origin": "*",
        },
    )


@public_router.get("/tips.csv")
def tips_csv(request: Request) -> Response:
    """Public BFbot poll endpoint. Empty header-only CSV when nothing is live."""
    from kalchas_db.tips_export import (
        DEFAULT_WINDOW_SECONDS,
        get_settings_sync,
        record_log_rows_sync,
        record_poll_sync,
    )

    rows: list[dict[str, Any]] = []
    dsn = _dsn()
    if dsn:
        try:
            settings = get_settings_sync(dsn)
            window = int(settings.get("alert_window_seconds") or DEFAULT_WINDOW_SECONDS)
            rows = _live_rows(dsn, window)
            try:
                record_log_rows_sync(dsn, rows)
            except Exception:
                logger.exception("tips export log write failed")
            try:
                record_poll_sync(
                    dsn,
                    row_count=len(rows),
                    user_agent=request.headers.get("user-agent"),
                )
            except Exception:
                logger.exception("tips poll log write failed")
        except Exception:
            logger.exception("tips.csv build failed")
            rows = []
    return csv_response(render_csv(rows))


@admin_router.get("/tips")
def admin_tips(
    request: Request,
    days: int = Query(1, ge=1, le=30),
) -> dict[str, Any]:
    require_admin(request)
    from kalchas_db.tips_export import (
        DEFAULT_WINDOW_SECONDS,
        get_settings_sync,
        list_log_sync,
        list_polls_sync,
    )

    dsn = _require_dsn()
    settings = get_settings_sync(dsn)
    window = int(settings.get("alert_window_seconds") or DEFAULT_WINDOW_SECONDS)
    return {
        "settings": settings,
        "feed_path": "/tips.csv",
        "betfair_source": source_status(),
        "live": _live_rows(dsn, window),
        "history": list_log_sync(dsn, days=days, limit=500),
        "polls": list_polls_sync(dsn, limit=50),
    }


@admin_router.put("/tips/settings")
def admin_tips_settings(request: Request, body: TipsWindowIn) -> dict[str, Any]:
    require_admin(request)
    from kalchas_db.tips_export import set_window_sync

    settings = set_window_sync(_require_dsn(), body.alert_window_seconds)
    return {"ok": True, "settings": settings}
