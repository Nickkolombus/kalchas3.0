"""Kalchas API — FastAPI app."""

from __future__ import annotations

import json
import logging
import mimetypes
import os
import re
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from kalchas_core import __version__ as core_version
from kalchas_core.alert_outcomes import DEFAULT_RULES, evaluator_from_rule_rows, match_is_terminal
from kalchas_core.events import count_cards_by_side
from kalchas_core.match import MatchTimeline
from kalchas_core.odds import fresh_live_line, kickoff_home_away
from kalchas_core.runner import (
    BOARD_HIDDEN_KEYS,
    board_snapshot,
    home_away_odds,
    kickoff_draw_odds,
    live_home_away_odds,
)
from kalchas_core.weights import WeightSet, strategy_names
from kalchas_core.xg import match_xg
from kalchas_football import apifootball_badge_url, https_asset_url
from pydantic import BaseModel, Field

from kalchas_api.admin import router as admin_router
from kalchas_api.admin_parlay import router as admin_parlay_router
from kalchas_api.alert_templates import router as alert_templates_router
from kalchas_api.contact import admin_router as contact_admin_router
from kalchas_api.contact import public_router as contact_public_router
from kalchas_api.push import router as push_router
from kalchas_api.recap import router as recap_router
from kalchas_api.signals import (
    confirmed_at,
    goals_from_events,
    public_alert_signal,
    stored_alert_signal,
)
from kalchas_api.team_form import team_form_for_board
from kalchas_api.tips import admin_router as tips_admin_router
from kalchas_api.tips import public_router as tips_public_router
from kalchas_api.visitors import public_router as visit_public_router
from kalchas_api.visitors import record_heartbeat as record_visit_heartbeat
from kalchas_api.visitors import record_page_load as record_visit_page_load
from kalchas_api.watchlist import router as watchlist_router

logger = logging.getLogger("kalchas.api")

app = FastAPI(
    title="Kalchas API",
    version="3.0.0",
    description="Strategy analytics API. OpenAPI is the contract for the web client.",
)


@app.middleware("http")
async def noindex_api(request: Request, call_next):  # type: ignore[no-untyped-def]
    """Crawlers may fetch /api (pages render from it) but must not index the JSON."""
    response = await call_next(request)
    if request.url.path.startswith("/api/"):
        response.headers["X-Robots-Tag"] = "noindex"
    return response


class HealthResponse(BaseModel):
    status: str
    core_version: str
    strategies: list[str]


class ScannerStatusResponse(BaseModel):
    """Public feed health.

    Provider/billing text is deliberately absent: it reaches end users on the
    dashboard. The raw scanner error stays in the scanner logs.
    """

    state: str
    mode: str
    connected: bool
    messages_received: int = 0
    reconnects: int = 0
    last_message_at: str | None = None
    last_http_poll_at: str | None = None
    updated_at: str | None = None


class WeightsSummary(BaseModel):
    strategies: dict[str, dict[str, float]]


class StrategyRuleOut(BaseModel):
    strategy_slot: int
    strategy_name: str
    success_window_minutes: int
    expiration_buffer_minutes: int
    infinite_ttl: bool
    team_specific: bool
    enabled: bool
    source: str = "defaults"


class StrategyRulesResponse(BaseModel):
    rules: list[StrategyRuleOut]


class TeamSpecificPatch(BaseModel):
    team_specific: bool = Field(..., description="True = only trigger team goals count")


class SideValue(BaseModel):
    home: float | int = 0
    away: float | int = 0


class TeamStrategyCell(BaseModel):
    value: float | None
    """`None` = no reading (Form Bar without enough recent games)."""
    triggered: bool = False
    note: str | None = None
    delivered: bool = False


class StrategyBlock(BaseModel):
    teams: dict[str, TeamStrategyCell]
    threshold: float = 0
    match: int | None = None
    goal_soon: int | None = None
    """K block only: chance (0-100) of a goal by either team in the next 20'."""


class MatchEventOut(BaseModel):
    event_type: str
    minute: int
    side: str
    team: str | None = None
    player_name: str | None = None
    detail: str | None = None


class LastGoalOut(BaseModel):
    minute: int
    side: str
    team: str | None = None


class OddsLineOut(BaseModel):
    home: float | None = None
    draw: float | None = None
    away: float | None = None


class OddsOut(BaseModel):
    home: float | None = None
    draw: float | None = None
    away: float | None = None
    kickoff: OddsLineOut | None = None
    live: OddsLineOut | None = None


class LineupPlayerOut(BaseModel):
    player: str
    number: str = ""
    position: str = ""


class TeamLineupOut(BaseModel):
    starting: list[LineupPlayerOut] = Field(default_factory=list)
    substitutes: list[LineupPlayerOut] = Field(default_factory=list)
    coach: str | None = None


class SubstitutionOut(BaseModel):
    minute: int
    side: str
    player_out: str = ""
    player_in: str = ""


class TimelinePointOut(BaseModel):
    minute: int
    dangerous_attacks: SideValue
    attacks: SideValue
    shots_on_target: SideValue
    possession: SideValue
    rule_of_three: SideValue
    kscore: float = 0


class MatchPanelResponse(BaseModel):
    match_id: str
    home_team: str
    away_team: str
    minute: int
    score: str
    league: str | None = None
    status_short: str | None = None
    minute_display: str | None = None
    home_team_id: int | None = None
    away_team_id: int | None = None
    home_team_logo: str | None = None
    away_team_logo: str | None = None
    stat_lines: dict[str, SideValue] = Field(default_factory=dict)
    xg_source: str | None = None
    strategy_status: dict[str, StrategyBlock] = Field(default_factory=dict)
    events: list[MatchEventOut] = Field(default_factory=list)
    substitutions: list[SubstitutionOut] = Field(default_factory=list)
    timeline: list[TimelinePointOut] = Field(default_factory=list)
    lineup: dict[str, TeamLineupOut] = Field(default_factory=dict)
    last_5min: WindowStatsOut | None = None
    last_10min: WindowStatsOut | None = None


class H2HCountOut(BaseModel):
    count: int = 0
    pct: int = 0
    team: str | None = None


class H2HSummaryOut(BaseModel):
    home_wins: int = 0
    draws: int = 0
    away_wins: int = 0
    sample: int = 0


class H2HFixtureOut(BaseModel):
    match_id: str = ""
    home_team: str = ""
    away_team: str = ""
    home_score: int = 0
    away_score: int = 0
    match_date: str = ""
    league_name: str = ""
    home_team_id: int = 0
    away_team_id: int = 0


class H2HTimingOut(BaseModel):
    sample: int = 0
    late_goals: H2HCountOut = Field(default_factory=H2HCountOut)
    final_15: H2HCountOut = Field(default_factory=H2HCountOut)
    stoppage_time_goals: H2HCountOut = Field(default_factory=H2HCountOut)
    early_goals_15: H2HCountOut = Field(default_factory=H2HCountOut)
    fast_start_10: H2HCountOut = Field(default_factory=H2HCountOut)
    first_half_goals: H2HCountOut = Field(default_factory=H2HCountOut)
    btts_first_half: H2HCountOut = Field(default_factory=H2HCountOut)
    first_goal_before_30: H2HCountOut = Field(default_factory=H2HCountOut)


class H2HPatternsOut(BaseModel):
    sample: int = 0
    over_2_5: H2HCountOut = Field(default_factory=H2HCountOut)
    under_2_5: H2HCountOut = Field(default_factory=H2HCountOut)
    btts: H2HCountOut = Field(default_factory=H2HCountOut)
    home_cs: H2HCountOut = Field(default_factory=H2HCountOut)
    away_cs: H2HCountOut = Field(default_factory=H2HCountOut)
    avg_goals: float | None = None
    home_goals: int = 0
    away_goals: int = 0
    timing: H2HTimingOut | None = None


class H2HDataOut(BaseModel):
    home_team: str
    away_team: str
    insufficient: bool = True
    reason: str | None = None
    summary: H2HSummaryOut = Field(default_factory=H2HSummaryOut)
    fixtures: list[H2HFixtureOut] = Field(default_factory=list)
    patterns: H2HPatternsOut = Field(default_factory=H2HPatternsOut)
    home_rank: int | None = None
    away_rank: int | None = None


class H2HResponse(BaseModel):
    source: str
    data: H2HDataOut


class WindowStatsOut(BaseModel):
    start: int | None = None
    end: int | None = None
    sot: SideValue = Field(default_factory=SideValue)
    sofft: SideValue = Field(default_factory=SideValue)
    da: SideValue = Field(default_factory=SideValue)
    corners: SideValue = Field(default_factory=SideValue)


class LeagueRatingOut(BaseModel):
    """How often our alerts landed in this league over the last `days` days.
    Only sent for a league with stars (see kalchas_core.league_rating)."""

    stars: int
    landed: int
    settled: int
    matches: int
    pct: int
    days: int


class ComebackMarkOut(BaseModel):
    """A Comeback alert on this match, for the board's ↺ tag."""

    side: str
    minute: int
    score: str | None = None
    chance: float | None = None
    """The favourite's % chance to avoid defeat when it fired."""
    favourite_kickoff: float | None = None
    leader_live: float | None = None
    """The leader's live price when it fired (the lay price)."""


class LiveMatchRow(BaseModel):
    match_id: str
    home_team: str
    away_team: str
    minute: int
    score: str
    league: str | None = None
    league_id: int | None = None
    status_short: str | None = None
    minute_display: str | None = None
    home_team_id: int | None = None
    away_team_id: int | None = None
    home_team_logo: str | None = None
    away_team_logo: str | None = None
    hot_score: int = 0
    stat_lines: dict[str, SideValue] = Field(default_factory=dict)
    xg_source: str | None = None
    """"box" when xG used shot locations, "shots" for the rough fallback."""
    strategy_status: dict[str, StrategyBlock] = Field(default_factory=dict)
    active_strategies: list[str] = Field(default_factory=list)
    goal_events: list[MatchEventOut] = Field(default_factory=list)
    card_events: list[MatchEventOut] = Field(default_factory=list)
    last_goal: LastGoalOut | None = None
    country_name: str | None = None
    country_logo: str | None = None
    odds: OddsOut | None = None
    last_5min: WindowStatsOut | None = None
    last_10min: WindowStatsOut | None = None
    comeback: ComebackMarkOut | None = None
    next_goal_price: float | None = None
    """Live price of one more goal (Over goals + 0.5: by half-time in the first
    half, to full time after), without the bookmaker's margin: what the sweet
    spot compares. None without a fresh price at the current score."""
    next_goal_book_price: float | None = None
    """The same Over price as the bookmaker quotes it (margin included)."""
    league_rating: LeagueRatingOut | None = None
    """Star rating of the league from our last 30 days; None when unrated."""


class RecentAlertOut(BaseModel):
    id: int
    match_id: str
    strategy: str
    team: str | None = None
    value: float
    minute: int
    score: str | None = None
    home_team: str | None = None
    away_team: str | None = None
    state: str
    kind: str = "monitoring"
    scoring_side: str | None = None
    goal_minute: int | None = None
    opponent_side: str | None = None
    created_at: str
    confirmed_at: str | None = None
    current_score: str | None = None
    current_minute: int | None = None
    current_status: str | None = None
    kickoff_home: float | None = None
    kickoff_away: float | None = None


def _team_logo(persisted: Any, team_id: int | None, team_name: str) -> str | None:
    """Live-row ``team_home_badge`` / ``team_away_badge`` first. Slug URL is last resort."""
    return https_asset_url(persisted) or apifootball_badge_url(team_id, team_name)


class SweetSpotOut(BaseModel):
    ht1_start: int = 28
    ht1_end: int = 44
    ht2_start: int = 72
    ht2_end: int = 88
    include_injury_time: bool = False
    min_next_goal_price: float = 1.84
    """One more goal must pay at least this; 0 = clock windows only.
    Matches without a live price fall back to the windows."""


class BoardDisplayOut(BaseModel):
    xg_margin: float = 0.0
    """xG shows in white only when it is above the team's goals by at least this."""


class PresenceCountryOut(BaseModel):
    code: str
    count: int


class PresenceOut(BaseModel):
    count: int = 0
    countries: list[PresenceCountryOut] = Field(default_factory=list)


class LiveResponse(BaseModel):
    matches: list[LiveMatchRow]
    source: str
    recent_alerts: list[RecentAlertOut] = Field(default_factory=list)
    sweet_spot: SweetSpotOut = Field(default_factory=SweetSpotOut)
    board: BoardDisplayOut = Field(default_factory=BoardDisplayOut)
    presence: PresenceOut = Field(default_factory=PresenceOut)


_LIVE_CACHE_TTL = 2.0
_live_cache_lock = threading.Lock()
_live_cache: tuple[float, LiveResponse] | None = None


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(
        status="ok",
        core_version=core_version,
        strategies=list(strategy_names()),
    )


def _odds_line_out(block: Any) -> OddsLineOut | None:
    if not isinstance(block, dict):
        return None
    home = block.get("home")
    draw = block.get("draw")
    away = block.get("away")
    if home is None and draw is None and away is None:
        return None
    return OddsLineOut(
        home=float(home) if home is not None else None,
        draw=float(draw) if draw is not None else None,
        away=float(away) if away is not None else None,
    )


def _odds_out(raw: Any) -> OddsOut | None:
    data = _parse_jsonb(raw)
    if not data:
        return None
    kickoff = _odds_line_out(data.get("kickoff"))
    if kickoff is None:
        kickoff = _odds_line_out(
            {"home": data.get("home"), "draw": data.get("draw"), "away": data.get("away")}
        )
    # Old or unstamped live lines are not shown; they are often minutes stale.
    live = _odds_line_out(fresh_live_line(data))
    if kickoff is None and live is None:
        return None
    return OddsOut(
        home=kickoff.home if kickoff else None,
        draw=kickoff.draw if kickoff else None,
        away=kickoff.away if kickoff else None,
        kickoff=kickoff,
        live=live,
    )


def _alert_kickoff_odds(
    row: dict[str, Any], live_match: LiveMatchRow | None
) -> tuple[float | None, float | None]:
    payload = _parse_jsonb(row.get("payload"))
    odds_raw = payload.get("odds") if payload else None
    ko_home, ko_away = kickoff_home_away(odds_raw)
    if ko_home is not None or ko_away is not None:
        return ko_home, ko_away
    if live_match is None or live_match.odds is None:
        return None, None
    return kickoff_home_away(live_match.odds.model_dump())


def _public_feed_state(*, connected: bool, has_error: bool) -> str:
    """Collapse scanner internals into a state the dashboard can phrase safely."""
    if connected:
        return "live"
    return "paused" if has_error else "idle"


@app.get("/api/scanner-status", response_model=ScannerStatusResponse)
def scanner_status() -> ScannerStatusResponse:
    dsn = os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL")
    if not dsn:
        return ScannerStatusResponse(state="unconfigured", mode="unconfigured", connected=False)
    from kalchas_db.scanner_status import get_scanner_status_sync

    try:
        row = get_scanner_status_sync(dsn)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"scanner status unavailable: {exc}") from exc
    if row is None:
        return ScannerStatusResponse(state="starting", mode="starting", connected=False)
    connected = bool(row["connected"])
    return ScannerStatusResponse(
        state=_public_feed_state(connected=connected, has_error=bool(row.get("last_error"))),
        mode=str(row["mode"]),
        connected=connected,
        messages_received=int(row["messages_received"]),
        reconnects=int(row["reconnects"]),
        last_message_at=(
            row["last_message_at"].isoformat() if row.get("last_message_at") else None
        ),
        last_http_poll_at=(
            row["last_http_poll_at"].isoformat() if row.get("last_http_poll_at") else None
        ),
        updated_at=row["updated_at"].isoformat() if row.get("updated_at") else None,
    )


@app.get("/api/weights/defaults", response_model=WeightsSummary)
def default_weights() -> WeightsSummary:
    w = WeightSet.defaults()
    payload: dict[str, dict[str, float]] = {}
    for name in strategy_names():
        payload[name] = {row["key"]: float(row["current"]) for row in w.describe(name)}
    return WeightsSummary(strategies=payload)


def _parse_jsonb(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, str):
        return dict(json.loads(value))
    if isinstance(value, dict):
        return dict(value)
    return {}


def _optional_league_id(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed else None


def _window_stats(raw: Any) -> WindowStatsOut | None:
    if not isinstance(raw, dict):
        return None
    start = raw.get("start")
    end = raw.get("end")
    try:
        start_i = int(start) if start is not None and start != "" else None
        end_i = int(end) if end is not None and end != "" else None
    except (TypeError, ValueError):
        start_i, end_i = None, None
    return WindowStatsOut(
        start=start_i,
        end=end_i,
        sot=_side_value(raw.get("sot")),
        sofft=_side_value(raw.get("sofft")),
        da=_side_value(raw.get("da")),
        corners=_side_value(raw.get("corners")),
    )


def _stat_lines_from_sides(
    home_stats: dict[str, Any], away_stats: dict[str, Any]
) -> dict[str, SideValue]:
    keys = (
        "shots_on_target",
        "shots_off_target",
        "attacks",
        "dangerous_attacks",
        "corners",
        "possession",
    )
    out: dict[str, SideValue] = {}
    for key in keys:
        out[key] = SideValue(
            home=home_stats.get(key, 0) or 0,
            away=away_stats.get(key, 0) or 0,
        )
    return out


def _xg_from_sides(home_stats: dict[str, Any], away_stats: dict[str, Any]) -> tuple[SideValue, str]:
    """Shot-quality xG for the board row, from the stored side counters."""
    keys = set(home_stats) | set(away_stats)
    block = {key: {"home": home_stats.get(key), "away": away_stats.get(key)} for key in keys}
    snap = MatchTimeline.from_raw({"0": block}, 0).minutes[0]
    line, source = match_xg(snap.home, snap.away)
    return SideValue(home=line["home"], away=line["away"]), source


def _strategy_blocks(raw: dict[str, Any]) -> dict[str, StrategyBlock]:
    out: dict[str, StrategyBlock] = {}
    for key, block in raw.items():
        if key in BOARD_HIDDEN_KEYS:
            continue
        teams_in = block.get("teams") or {}
        teams: dict[str, TeamStrategyCell] = {}
        for side in ("home", "away"):
            cell = teams_in.get(side) or {}
            value = cell.get("value", 0)
            teams[side] = TeamStrategyCell(
                value=None if value is None else float(value or 0),
                triggered=bool(cell.get("triggered")),
                note=str(cell["note"]) if cell.get("note") else None,
                delivered=bool(cell.get("delivered")),
            )
        out[key] = StrategyBlock(
            teams=teams,
            threshold=float(block.get("threshold", 0) or 0),
            match=block.get("match"),
            goal_soon=block.get("goal_soon"),
        )
    return out


def _enrich_live_row(
    dsn: str,
    row: dict[str, Any],
    *,
    history: dict[str, dict[str, Any]] | None = None,
    events: list[dict[str, Any]] | None = None,
) -> LiveMatchRow:
    from kalchas_db.matches import load_match_events_sync, load_match_history_sync

    match_id = str(row["match_id"])
    home_score = int(row["home_score"])
    away_score = int(row["away_score"])
    minute = int(row["minute"])
    home_stats = _parse_jsonb(row.get("home_stats"))
    away_stats = _parse_jsonb(row.get("away_stats"))
    stat_lines = _stat_lines_from_sides(home_stats, away_stats)
    stat_lines["xg"], xg_source = _xg_from_sides(home_stats, away_stats)

    strategy_status: dict[str, StrategyBlock] = {}
    active: list[str] = []
    hot = 0
    last_5min: WindowStatsOut | None = None
    last_10min: WindowStatsOut | None = None
    if events is None:
        events = load_match_events_sync(dsn, match_id)
    yellow, red = count_cards_by_side(events)
    if history is None:
        history = load_match_history_sync(dsn, match_id)
    if history:
        from kalchas_api.runtime import load_board_tuning

        tuning = load_board_tuning()
        timeline = MatchTimeline.from_raw(history, minute)
        odds_data = _parse_jsonb(row.get("odds"))
        home_odds, away_odds = home_away_odds(odds_data)
        live_home, live_away = live_home_away_odds(odds_data)
        board = board_snapshot(
            timeline,
            home_goals=home_score,
            away_goals=away_score,
            weights=tuning.weights,
            thresholds=tuning.thresholds,
            league_id=_optional_league_id(row.get("league_id")),
            league_name=str(row["league_name"]) if row.get("league_name") else None,
            country_name=str(row["country_name"]) if row.get("country_name") else None,
            home_team_form=team_form_for_board(dsn, row.get("home_team_id")),
            away_team_form=team_form_for_board(dsn, row.get("away_team_id")),
            home_odds=home_odds,
            away_odds=away_odds,
            live_home_odds=live_home,
            live_away_odds=live_away,
            yellow_cards=yellow,
            red_cards=red,
            conditions=tuning.conditions,
            draw_odds=kickoff_draw_odds(odds_data),
        )
        strategy_status = _strategy_blocks(board["strategy_status"])
        active = list(board.get("active_strategies") or [])
        hot = int(board.get("hot_score") or 0)
        if board.get("stat_lines"):
            stat_lines = {
                k: SideValue(home=v["home"], away=v["away"]) for k, v in board["stat_lines"].items()
            }
            xg_source = board.get("xg_source") or xg_source
        last_5min = _window_stats(board.get("last_5min"))
        last_10min = _window_stats(board.get("last_10min"))
    events = [
        MatchEventOut(
            event_type=str(event["event_type"]),
            minute=int(event["minute"]),
            side=str(event["side"]),
            team=str(event["team"]) if event.get("team") else None,
            player_name=str(event["player_name"]) if event.get("player_name") else None,
            detail=str(event["detail"]) if event.get("detail") else None,
        )
        for event in events
    ]
    goals = [event for event in events if event.event_type == "goal"]
    cards = [event for event in events if event.event_type == "card"]
    stat_lines["yellow_cards"] = SideValue(home=yellow["home"], away=yellow["away"])
    stat_lines["red_cards"] = SideValue(home=red["home"], away=red["away"])
    last_goal = max(goals, key=lambda event: event.minute) if goals else None

    home_id = int(row["home_team_id"]) if row.get("home_team_id") is not None else None
    away_id = int(row["away_team_id"]) if row.get("away_team_id") is not None else None
    home_team = str(row["home_team"])
    away_team = str(row["away_team"])

    return LiveMatchRow(
        match_id=match_id,
        home_team=home_team,
        away_team=away_team,
        minute=minute,
        score=f"{home_score}-{away_score}",
        league=str(row["league_name"]) if row.get("league_name") else None,
        league_id=_optional_league_id(row.get("league_id")),
        status_short=str(row["status_short"]) if row.get("status_short") else None,
        minute_display=str(row["minute_display"]) if row.get("minute_display") else None,
        home_team_id=home_id,
        away_team_id=away_id,
        home_team_logo=_team_logo(row.get("home_team_logo"), home_id, home_team),
        away_team_logo=_team_logo(row.get("away_team_logo"), away_id, away_team),
        hot_score=hot,
        stat_lines=stat_lines,
        xg_source=xg_source,
        strategy_status=strategy_status,
        active_strategies=active,
        goal_events=goals,
        card_events=cards,
        last_goal=(
            LastGoalOut(minute=last_goal.minute, side=last_goal.side, team=last_goal.team)
            if last_goal
            else None
        ),
        country_name=str(row["country_name"]) if row.get("country_name") else None,
        country_logo=str(row["country_logo"]) if row.get("country_logo") else None,
        odds=_odds_out(row.get("odds")),
        last_5min=last_5min,
        last_10min=last_10min,
    )


def _float_or_none(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None


def _comeback_mark(row: dict[str, Any]) -> ComebackMarkOut | None:
    side = str(row.get("team") or "")
    if side not in ("home", "away"):
        return None
    payload = _parse_jsonb(row.get("payload"))
    detail = payload.get("comeback") if isinstance(payload.get("comeback"), dict) else {}
    return ComebackMarkOut(
        side=side,
        minute=int(row["minute"]),
        score=str(row["score"]) if row.get("score") else None,
        chance=_float_or_none(row.get("value")),
        favourite_kickoff=_float_or_none(detail.get("favourite_kickoff")),
        leader_live=_float_or_none(detail.get("leader_live")),
    )


def _attach_comeback_marks(dsn: str, matches: list[LiveMatchRow]) -> None:
    """Best-effort: the ↺ tag must never take the board down."""
    if not matches:
        return
    try:
        from kalchas_db.alerts import list_strategy_alerts_for_matches_sync

        rows = list_strategy_alerts_for_matches_sync(dsn, "comeback", [m.match_id for m in matches])
    except Exception:
        logger.exception("comeback marks unavailable")
        return
    first: dict[str, dict[str, Any]] = {}
    for row in rows:
        first.setdefault(str(row["match_id"]), row)
    for match in matches:
        row = first.get(match.match_id)
        if row is not None:
            match.comeback = _comeback_mark(row)


def _record_presence_ping(request: Request, visitor_id: str | None) -> None:
    """Best-effort: a visitor's own poll should never fail on presence trouble."""
    if not visitor_id:
        return
    dsn = os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL")
    if not dsn:
        return
    try:
        from kalchas_db.presence import record_visitor_ping

        country = request.headers.get("CF-IPCountry") or request.headers.get("Cf-Ipcountry")
        record_visitor_ping(dsn, visitor_id, country)
    except Exception:
        logging.getLogger(__name__).debug("presence ping failed", exc_info=True)


def _current_presence() -> PresenceOut:
    dsn = os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL")
    if not dsn:
        return PresenceOut()
    try:
        from kalchas_db.presence import get_live_presence

        summary = get_live_presence(dsn)
        return PresenceOut(
            count=int(summary["count"]),
            countries=[PresenceCountryOut(**row) for row in summary["countries"]],
        )
    except Exception:
        logging.getLogger(__name__).debug("presence read failed", exc_info=True)
        return PresenceOut()


@app.get("/api/live", response_model=LiveResponse)
def live(
    request: Request, vid: str | None = None, m: str | None = None, ref: str | None = None
) -> LiveResponse:
    """Live board rows from scanner persistence + recomputed strategy cells.

    `vid` is a client-generated id (no account) so this same poll can also
    record the caller's own presence -- there is no separate heartbeat.
    The same ping extends their visit in the admin visitor log, with `m` the
    match panel they have open and `ref` the page's referrer (first poll only).
    Presence is read fresh on every call; only the board rows are cached.
    """
    _record_presence_ping(request, vid)
    if vid:
        record_visit_heartbeat(request, vid, m, ref)
    global _live_cache
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        now = time.monotonic()
        cached = _live_cache
        if cached is not None and now - cached[0] < _LIVE_CACHE_TTL:
            payload = cached[1]
        else:
            with _live_cache_lock:
                cached = _live_cache
                if cached is not None and time.monotonic() - cached[0] < _LIVE_CACHE_TTL:
                    payload = cached[1]
                else:
                    payload = _build_live_response()
                    _live_cache = (time.monotonic(), payload)
    else:
        payload = _build_live_response()
    return payload.model_copy(update={"presence": _current_presence()})


_league_ratings: Any = None


def _attach_league_ratings(dsn: str, matches: list[LiveMatchRow]) -> None:
    """Stars over the league flag: rebuilt from the alerts every 15 minutes."""
    global _league_ratings
    from kalchas_core.league_rating import RatingCache
    from kalchas_db.alerts import league_rating_rows_sync

    if _league_ratings is None:
        _league_ratings = RatingCache(lambda since: league_rating_rows_sync(dsn, since=since))
    for match in matches:
        rating = _league_ratings.get(match.country_name, match.league)
        if rating is not None:
            match.league_rating = LeagueRatingOut(**rating.as_dict())


NEXT_GOAL_PRICE_MAX_AGE_SEC = 240
"""Stored minute prices older than this (fetched_at) are not shown as live."""


def _attach_next_goal_prices(dsn: str, matches: list[LiveMatchRow]) -> None:
    """Set each live match's next-goal price from its latest stored minute
    prices, when they are fresh and were saved at the current score."""
    from kalchas_core.sweet_spot import fair_next_goal_price, next_goal_price
    from kalchas_db.matches import latest_minute_prices_sync

    try:
        latest = latest_minute_prices_sync(dsn, [m.match_id for m in matches])
    except Exception:
        logger.exception("latest minute prices unavailable")
        return
    now = datetime.now(UTC)
    for match in matches:
        stored = latest.get(match.match_id)
        if not stored:
            continue
        try:
            fetched = datetime.fromisoformat(str(stored["prices"].get("t")))
        except (TypeError, ValueError):
            continue
        if fetched.tzinfo is None:
            fetched = fetched.replace(tzinfo=UTC)
        if (now - fetched).total_seconds() > NEXT_GOAL_PRICE_MAX_AGE_SEC:
            continue
        try:
            home, away = (int(x) for x in match.score.split("-"))
        except (ValueError, AttributeError):
            continue
        if home + away != stored["goals"]:
            continue
        first_half = (match.status_short or "").upper() in {"1H", "HT"}
        prices, goals = stored["prices"], home + away
        match.next_goal_price = fair_next_goal_price(prices, goals=goals, first_half=first_half)
        match.next_goal_book_price = next_goal_price(prices, goals=goals, first_half=first_half)


def _build_live_response() -> LiveResponse:
    dsn = os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL")
    if not dsn:
        return LiveResponse(matches=[], source="empty", recent_alerts=[], sweet_spot=SweetSpotOut())
    from kalchas_db.alerts import list_recent_alerts_sync
    from kalchas_db.matches import (
        get_archived_match_headers_sync,
        get_matches_sync,
        list_live_matches_sync,
        load_match_events_for_ids_sync,
        load_match_histories_sync,
    )
    from kalchas_db.rules import list_strategy_rules

    try:
        rows = [
            row
            for row in list_live_matches_sync(dsn)
            if not match_is_terminal(str(row.get("status_short") or "") or None)
        ]
        live_ids = [str(row["match_id"]) for row in rows]
        # Alerts from retired strategies (Omega) stay in history, not on the board;
        # Comeback shows as a tag on its match row, not in the alert strip.
        known = set(strategy_names()) - BOARD_HIDDEN_KEYS
        alert_rows = [
            row for row in list_recent_alerts_sync(dsn) if str(row["strategy_key"]) in known
        ]
        alert_ids = [str(row["match_id"]) for row in alert_rows]
        event_ids = list(dict.fromkeys(live_ids + alert_ids))
        histories = load_match_histories_sync(dsn, live_ids)
        events_by_id = load_match_events_for_ids_sync(dsn, event_ids)
        matches = [
            _enrich_live_row(
                dsn,
                row,
                history=histories.get(str(row["match_id"]), {}),
                events=events_by_id.get(str(row["match_id"]), []),
            )
            for row in rows
        ]
        _attach_comeback_marks(dsn, matches)
        _attach_next_goal_prices(dsn, matches)
        _attach_league_ratings(dsn, matches)
        try:
            evaluator = evaluator_from_rule_rows(list_strategy_rules(dsn))
        except Exception:  # noqa: BLE001 — rules table must not take down the board
            evaluator = evaluator_from_rule_rows(None)
        live_by_id = {m.match_id: m for m in matches}
        offboard: dict[str, dict[str, Any]] = {}
        missing_ids = [
            match_id for match_id in dict.fromkeys(alert_ids) if match_id not in live_by_id
        ]
        headers = get_matches_sync(dsn, missing_ids)
        archived_ids = [match_id for match_id in missing_ids if match_id not in headers]
        archived: dict[str, dict[str, Any]] = {}
        if archived_ids:
            try:
                archived = get_archived_match_headers_sync(dsn, archived_ids)
            except Exception:
                logger.exception("archived match headers unavailable")
        for match_id in missing_ids:
            header = headers.get(match_id)
            if header is None:
                old = archived.get(match_id)
                offboard[match_id] = (
                    {
                        "minute": int(old["last_minute"] or 0),
                        "score": f"{int(old['home_score'])}-{int(old['away_score'])}",
                        "status_short": str(old["status_short"])
                        if old.get("status_short")
                        else None,
                        "archived": True,
                    }
                    if old is not None
                    else {"archived": True}
                )
                continue
            offboard[match_id] = {
                "minute": int(header["minute"]),
                "score": f"{int(header['home_score'])}-{int(header['away_score'])}",
                "status_short": str(header["status_short"]) if header.get("status_short") else None,
                "goals": goals_from_events(events_by_id.get(match_id, [])),
            }
        recent_alerts = []
        for row in alert_rows:
            match_id = str(row["match_id"])
            live_match = live_by_id.get(match_id)
            if live_match is not None:
                current_minute = live_match.minute
                current_score = live_match.score
                status_short = live_match.status_short
                goals = goals_from_events(list(live_match.goal_events))
            else:
                ctx = offboard.get(match_id) or {}
                current_minute = ctx.get("minute")
                current_score = ctx.get("score")
                status_short = ctx.get("status_short")
                goals = list(ctx.get("goals") or [])
            # Archived matches have no live context left to rescore against; the
            # scanner's settled result is the answer (it would otherwise read "No goal").
            stored = stored_alert_signal(row) if live_match is None else None
            try:
                signal = (
                    stored
                    if stored is not None
                    else public_alert_signal(
                        row,
                        current_minute=current_minute,
                        current_score=current_score,
                        status_short=status_short,
                        goals=goals,
                        evaluator=evaluator,
                    )
                )
            except Exception:
                logger.exception("public signal failed for alert %s", row.get("id"))
                continue
            kickoff_home, kickoff_away = _alert_kickoff_odds(row, live_match)
            recent_alerts.append(
                RecentAlertOut(
                    id=int(row["id"]),
                    match_id=match_id,
                    strategy=str(row["strategy_key"]),
                    team=str(row["team"]) if row.get("team") else None,
                    value=float(row["value"]),
                    minute=int(row["minute"]),
                    score=str(row["score"]) if row.get("score") else None,
                    home_team=str(row["home_team"]) if row.get("home_team") else None,
                    away_team=str(row["away_team"]) if row.get("away_team") else None,
                    state=signal.state,
                    kind=signal.kind,
                    scoring_side=signal.scoring_side,
                    goal_minute=signal.goal_minute,
                    opponent_side=signal.opponent_side,
                    created_at=(
                        row["created_at"].isoformat()
                        if hasattr(row["created_at"], "isoformat")
                        else str(row["created_at"])
                    ),
                    confirmed_at=confirmed_at(row, signal.kind),
                    current_score=str(current_score) if current_score else None,
                    current_minute=int(current_minute) if current_minute is not None else None,
                    current_status=str(status_short) if status_short else None,
                    kickoff_home=kickoff_home,
                    kickoff_away=kickoff_away,
                )
            )
    except Exception as exc:
        logger.exception("live feed unavailable")
        raise HTTPException(status_code=503, detail=f"live feed unavailable: {exc}") from exc
    sweet_spot = SweetSpotOut()
    board = BoardDisplayOut()
    try:
        from kalchas_db.settings import get_board_settings

        settings = get_board_settings(dsn)
        sweet_spot = SweetSpotOut.model_validate(settings)
        board = BoardDisplayOut(xg_margin=float(settings.get("xg_margin") or 0))
    except Exception:  # noqa: BLE001 — missing board_settings must not take down live
        sweet_spot = SweetSpotOut()
    return LiveResponse(
        matches=matches,
        source="postgres",
        recent_alerts=recent_alerts,
        sweet_spot=sweet_spot,
        board=board,
    )


def _side_value(raw: Any) -> SideValue:
    if not isinstance(raw, dict):
        return SideValue()
    return SideValue(home=raw.get("home", 0) or 0, away=raw.get("away", 0) or 0)


def _lineup_side(raw: Any) -> TeamLineupOut:
    data = raw if isinstance(raw, dict) else {}
    return TeamLineupOut(
        starting=[
            LineupPlayerOut(
                player=str(item.get("player") or ""),
                number=str(item.get("number") or ""),
                position=str(item.get("position") or ""),
            )
            for item in (data.get("starting") or [])
            if isinstance(item, dict)
        ],
        substitutes=[
            LineupPlayerOut(
                player=str(item.get("player") or ""),
                number=str(item.get("number") or ""),
                position=str(item.get("position") or ""),
            )
            for item in (data.get("substitutes") or [])
            if isinstance(item, dict)
        ],
        coach=str(data["coach"]) if data.get("coach") else None,
    )


def _panel_to_response(raw: dict[str, Any]) -> MatchPanelResponse:
    events = [
        MatchEventOut(
            event_type=str(event["event_type"]),
            minute=int(event["minute"]),
            side=str(event["side"]),
            team=str(event["team"]) if event.get("team") else None,
            player_name=str(event["player_name"]) if event.get("player_name") else None,
            detail=str(event["detail"]) if event.get("detail") else None,
        )
        for event in raw.get("events") or []
    ]
    yellow, red = count_cards_by_side(raw.get("events") or [])
    stat_lines = {key: _side_value(value) for key, value in (raw.get("stat_lines") or {}).items()}
    stat_lines["yellow_cards"] = SideValue(home=yellow["home"], away=yellow["away"])
    stat_lines["red_cards"] = SideValue(home=red["home"], away=red["away"])
    home_id = raw.get("home_team_id")
    away_id = raw.get("away_team_id")
    home_team = str(raw["home_team"])
    away_team = str(raw["away_team"])
    timeline = [
        TimelinePointOut(
            minute=int(point["minute"]),
            dangerous_attacks=_side_value(point.get("dangerous_attacks")),
            attacks=_side_value(point.get("attacks")),
            shots_on_target=_side_value(point.get("shots_on_target")),
            possession=_side_value(point.get("possession")),
            rule_of_three=_side_value(point.get("rule_of_three")),
            kscore=float(point.get("kscore") or 0),
        )
        for point in raw.get("timeline") or []
    ]
    lineup_raw = raw.get("lineup") or {}
    return MatchPanelResponse(
        match_id=str(raw["match_id"]),
        home_team=home_team,
        away_team=away_team,
        minute=int(raw["minute"]),
        score=str(raw["score"]),
        league=str(raw["league"]) if raw.get("league") else None,
        status_short=str(raw["status_short"]) if raw.get("status_short") else None,
        minute_display=str(raw["minute_display"]) if raw.get("minute_display") else None,
        home_team_id=int(home_id) if home_id is not None else None,
        away_team_id=int(away_id) if away_id is not None else None,
        home_team_logo=_team_logo(
            raw.get("home_team_logo"),
            int(home_id) if home_id is not None else None,
            home_team,
        ),
        away_team_logo=_team_logo(
            raw.get("away_team_logo"),
            int(away_id) if away_id is not None else None,
            away_team,
        ),
        stat_lines=stat_lines,
        xg_source=str(raw["xg_source"]) if raw.get("xg_source") else None,
        strategy_status=_strategy_blocks(raw.get("strategy_status") or {}),
        events=events,
        substitutions=[
            SubstitutionOut(
                minute=int(item["minute"]),
                side=str(item["side"]),
                player_out=str(item.get("player_out") or ""),
                player_in=str(item.get("player_in") or ""),
            )
            for item in raw.get("substitutions") or []
        ],
        timeline=timeline,
        lineup={
            "home": _lineup_side(lineup_raw.get("home")),
            "away": _lineup_side(lineup_raw.get("away")),
        },
        last_5min=_window_stats(raw.get("last_5min")),
        last_10min=_window_stats(raw.get("last_10min")),
    )


@app.get("/api/match/{match_id}/panel", response_model=MatchPanelResponse)
def match_panel(match_id: str) -> MatchPanelResponse:
    """Overlay payload from persisted live/WS rows — no extra provider HTTP."""
    dsn = os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL")
    if not dsn:
        raise HTTPException(status_code=503, detail="live feed unavailable")
    from kalchas_api.panel import build_match_panel

    try:
        raw = build_match_panel(dsn, match_id)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"match panel unavailable: {exc}") from exc
    if raw is None:
        raise HTTPException(status_code=404, detail="Match not found")
    return _panel_to_response(raw)


@app.get("/api/match/{match_id}/h2h", response_model=H2HResponse)
def match_h2h(match_id: str) -> H2HResponse:
    """Head-to-head overlay. Cached 7 days. One get_H2H call on a miss."""
    dsn = os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL")
    if not dsn:
        raise HTTPException(status_code=503, detail="live feed unavailable")
    from kalchas_core.h2h import (
        DEFAULT_LAST,
        build_h2h_payload,
        empty_h2h_payload,
        orient_h2h_payload,
    )
    from kalchas_db.matches import get_match_sync
    from kalchas_db.panel_cache import load_panel_cache, pair_cache_key, save_panel_cache

    from kalchas_api.standings import attach_league_ranks

    header = get_match_sync(dsn, match_id)
    if header is None:
        raise HTTPException(status_code=404, detail="Match not found")
    home_team = str(header.get("home_team") or "")
    away_team = str(header.get("away_team") or "")
    try:
        home_id = int(header.get("home_team_id") or 0)
        away_id = int(header.get("away_team_id") or 0)
    except (TypeError, ValueError):
        home_id = away_id = 0
    league_id = _optional_league_id(header.get("league_id"))
    if home_id <= 0 or away_id <= 0 or home_id == away_id:
        empty = empty_h2h_payload(
            home_team=home_team, away_team=away_team, reason="missing_team_ids"
        )
        return H2HResponse(
            source="empty",
            data=H2HDataOut.model_validate(
                attach_league_ranks(
                    empty,
                    dsn=dsn,
                    league_id=league_id,
                    home_id=home_id,
                    away_id=away_id,
                )
            ),
        )

    cache_key = pair_cache_key("h2h", home_id, away_id)
    try:
        cached = load_panel_cache(dsn, cache_key)
    except Exception:  # noqa: BLE001 — missing table still serves a live fetch
        cached = None
    if cached:
        cached = orient_h2h_payload(
            cached,
            home_team_id=home_id,
            away_team_id=away_id,
            home_team=home_team or cached.get("home_team") or "",
            away_team=away_team or cached.get("away_team") or "",
        )
        return H2HResponse(
            source="cache",
            data=H2HDataOut.model_validate(
                attach_league_ranks(
                    cached,
                    dsn=dsn,
                    league_id=league_id,
                    home_id=home_id,
                    away_id=away_id,
                )
            ),
        )

    from kalchas_football import FootballAPIClient, RateLimitBudgetExceeded

    try:
        client = FootballAPIClient()
        try:
            fixtures = client.get_head_to_head(home_id, away_id, last=DEFAULT_LAST)
        finally:
            client.close()
    except RateLimitBudgetExceeded:
        raise HTTPException(status_code=503, detail="H2H rate limit") from None
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"H2H unavailable: {exc}") from exc

    payload = build_h2h_payload(
        fixtures,
        home_team_id=home_id,
        away_team_id=away_id,
        home_team=home_team,
        away_team=away_team,
    )
    if payload["summary"]["sample"] >= 5:
        try:
            save_panel_cache(dsn, cache_key, payload)
        except Exception:  # noqa: BLE001,S110 — cache write must not hide a good payload
            pass
    return H2HResponse(
        source="api",
        data=H2HDataOut.model_validate(
            attach_league_ranks(
                payload,
                dsn=dsn,
                league_id=league_id,
                home_id=home_id,
                away_id=away_id,
            )
        ),
    )


def _default_rule_outs() -> list[StrategyRuleOut]:
    return [
        StrategyRuleOut(
            strategy_slot=r.strategy_slot,
            strategy_name=r.strategy_name,
            success_window_minutes=r.success_window_minutes,
            expiration_buffer_minutes=r.expiration_buffer_minutes,
            infinite_ttl=r.infinite_ttl,
            team_specific=r.team_specific,
            enabled=r.enabled,
            source="defaults",
        )
        for r in DEFAULT_RULES
    ]


@app.get("/api/strategy-rules", response_model=StrategyRulesResponse)
def strategy_rules() -> StrategyRulesResponse:
    """Confirmation rules. Uses Postgres when DATABASE_URL is set, else defaults."""
    dsn = os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL")
    if not dsn:
        return StrategyRulesResponse(rules=_default_rule_outs())
    from kalchas_db.rules import list_strategy_rules

    rows = list_strategy_rules(dsn)
    return StrategyRulesResponse(
        rules=[
            StrategyRuleOut(
                strategy_slot=int(r["strategy_slot"]),
                strategy_name=str(r["strategy_name"]),
                success_window_minutes=int(r["success_window_minutes"]),
                expiration_buffer_minutes=int(r["expiration_buffer_minutes"]),
                infinite_ttl=bool(r["infinite_ttl"]),
                team_specific=bool(r["team_specific"]),
                enabled=bool(r["enabled"]),
                source="database",
            )
            for r in rows
        ]
    )


@app.patch("/api/strategy-rules/{slot}", response_model=StrategyRuleOut)
def patch_team_specific(slot: int, body: TeamSpecificPatch, request: Request) -> StrategyRuleOut:
    """Toggle team_specific for a slot. Requires ADMIN_PASSWORD session."""
    from kalchas_api.admin_auth import require_admin
    from kalchas_api.runtime import clear_board_tuning_cache

    require_admin(request)
    dsn = os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL")
    if not dsn:
        raise HTTPException(status_code=503, detail="DATABASE_URL required to change settings")
    from kalchas_db.rules import set_team_specific

    row = set_team_specific(dsn, slot, body.team_specific)
    if row is None:
        raise HTTPException(status_code=404, detail=f"No strategy_rules row for slot {slot}")
    clear_board_tuning_cache()
    return StrategyRuleOut(
        strategy_slot=int(row["strategy_slot"]),
        strategy_name=str(row["strategy_name"]),
        success_window_minutes=int(row["success_window_minutes"]),
        expiration_buffer_minutes=int(row["expiration_buffer_minutes"]),
        infinite_ttl=bool(row["infinite_ttl"]),
        team_specific=bool(row["team_specific"]),
        enabled=bool(row["enabled"]),
        source="database",
    )


# Pages the web app renders. Keep in step with main.tsx and isWatchlistPath
# in Watchlist.tsx. Anything else still gets the app, but with a 404 status,
# so search engines don't index made-up URLs as copies of the homepage.
_SPA_ROUTES = (
    re.compile(r"^admin/?$"),
    re.compile(r"^(today|tomorrow|\d{4}-\d{2}-\d{2})(/\d+)?/?$"),
    re.compile(r"^calendar(/\d{4}-\d{2})?/?$"),
    re.compile(r"^parlay(/(today|tomorrow|\d{4}-\d{2}-\d{2}))?/?$"),
)


def _is_spa_route(full_path: str) -> bool:
    return any(pattern.match(full_path) for pattern in _SPA_ROUTES)


def _web_dist() -> Path:
    return Path(os.environ.get("WEB_DIST", "/app/apps/web/dist"))


def _mount_web_ui() -> None:
    """Serve the Vite build from the same origin as /api (production)."""
    dist = _web_dist()
    index = dist / "index.html"
    if not index.is_file():
        return
    # The home-screen manifest (iPhone push needs the site installed).
    mimetypes.add_type("application/manifest+json", ".webmanifest")

    assets = dist / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets), name="web-assets")

    @app.get("/", include_in_schema=False)
    def spa_index(request: Request) -> FileResponse:
        record_visit_page_load(request, "/")
        return FileResponse(index)

    @app.get("/og.png", include_in_schema=False)
    def og_png() -> FileResponse:
        path = dist / "og.png"
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Not Found")
        return FileResponse(path, media_type="image/png")

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa_fallback(request: Request, full_path: str) -> FileResponse:
        reserved = {"api", "health", "docs", "redoc", "openapi.json", "assets", "tips.csv"}
        head = full_path.split("/", 1)[0]
        if head in reserved or full_path in reserved:
            raise HTTPException(status_code=404, detail="Not Found")
        candidate = (dist / full_path).resolve()
        try:
            candidate.relative_to(dist.resolve())
        except ValueError:
            return FileResponse(index, status_code=404)
        if candidate.is_file():
            return FileResponse(candidate)
        if Path(full_path).suffix.lower() in {".png", ".ico", ".svg", ".jpg", ".jpeg", ".webp"}:
            raise HTTPException(status_code=404, detail="Not Found")
        if not _is_spa_route(full_path):
            return FileResponse(index, status_code=404)
        record_visit_page_load(request, full_path)
        return FileResponse(index)


app.include_router(admin_router)
app.include_router(admin_parlay_router)
app.include_router(alert_templates_router)
app.include_router(contact_admin_router)
app.include_router(contact_public_router)
app.include_router(push_router)
app.include_router(recap_router)
app.include_router(tips_admin_router)
app.include_router(tips_public_router)
app.include_router(visit_public_router)
app.include_router(watchlist_router)
_mount_web_ui()
