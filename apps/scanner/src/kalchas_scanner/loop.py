"""Scanner poll loop."""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any

from kalchas_core.alert_factors import compact_board, sweet_spot_flag
from kalchas_core.alert_outcomes import (
    MARKET_AVOID_DEFEAT,
    MARKET_GOAL,
    AlertOutcomeEvaluator,
    evaluator_from_rule_rows,
)
from kalchas_core.chance import chance_record, scoring_chance
from kalchas_core.cooldown import (
    DEFAULT_BASE_COOLDOWN,
    DEFAULT_BYPASS_DELTA,
    CooldownBook,
    CooldownRules,
)
from kalchas_core.events import (
    compute_tslg_status,
    convert_ssot_events,
    count_cards_by_side,
    tally_red_cards,
)
from kalchas_core.form import (
    TeamForm,
    calculate_team_form,
    form_cache_key,
    form_cache_payload,
    form_from_cache_payload,
    played_fixtures,
)
from kalchas_core.h2h import (
    DEFAULT_LAST,
    DEFAULT_MIN_SAMPLE,
    build_h2h_payload,
    orient_h2h_payload,
)
from kalchas_core.odds import fresh_live_line, minute_prices
from kalchas_core.over_bet import DEFAULT_FIRST_HALF_MODE, HT_O05, over_bets_for_alert
from kalchas_core.runner import (
    DEFAULT_THRESHOLDS,
    board_snapshot,
    evaluate_match,
    home_away_odds,
    kickoff_draw_odds,
    live_home_away_odds,
)
from kalchas_core.strategies.delta_5min import last_5min_block
from kalchas_core.strategies.delta_goal import FORM_WINDOW
from kalchas_core.strategies.pressure_index import last_10min_block
from kalchas_core.sweet_spot import SweetSpotWindows, fair_next_goal_price, next_goal_price
from kalchas_core.weights import WeightSet
from kalchas_football import (
    FootballAPIClient,
    LiveMatch,
    RateLimitBudgetExceeded,
    advance_stoppage_clock,
    compose_odds_record,
    hold_playing_period,
    https_asset_url,
    lineup_from_event,
    statistics_from_event,
    substitutions_from_event,
)

from kalchas_scanner.enrich import (
    api_events_to_ssot,
    api_statistics_to_list,
    possession_from_stats,
)
from kalchas_scanner.outbox import AlertSink, default_sink
from kalchas_scanner.persist import MatchPersist, default_persist
from kalchas_scanner.store import MinuteStore

logger = logging.getLogger("kalchas.scanner")

TERMINAL_STATUS = frozenset({"FT", "AET", "PEN", "CANC", "PST", "AWD"})
GRADED_STATUS = frozenset({"FT", "AET", "PEN"})
"""Finished on the pitch: Over bets are graded. Cancelled or awarded ones are not."""

TEAM_FORM_CACHE_HOURS = 12
"""A team's form only changes when it plays a new finished fixture, so this
just bounds staleness rather than tracking real freshness -- cheap on the
hourly HTTP budget, and 2.2's equivalent cached for less (30 minutes)."""

TEAM_FORM_RETRY_SEC = 600
"""How long a failed team-form fetch waits before the next try."""


COOLDOWN_SEED_HOURS = 3
"""How far back the cooldown memory is rebuilt after a restart: longer than
any match still being played."""


def _in_first_half(status_short: str | None) -> bool:
    """First half or half-time, for the first-half cut-off. From the status,
    not the minute: first-half stoppage arrives as 46, 47, ..."""
    return (status_short or "").strip().upper() in {"1H", "HT"}


PRICE_TRIGGERED_STRATEGIES = frozenset({"fh_goal"})
"""Strategies whose `tips_min_price` is also their fire trigger: they wait for
the live Over (goals so far + 0.5) price to reach it, then fire."""


def fire_prices_from_rules(
    rules: list[dict[str, Any]], key_by_slot: dict[int, str] | None = None
) -> dict[int, float]:
    """slot -> fire price, for price-triggered strategies with a minimum set."""
    if key_by_slot is None:
        from kalchas_db.settings import KEY_BY_SLOT

        key_by_slot = KEY_BY_SLOT
    out: dict[int, float] = {}
    for row in rules:
        try:
            slot = int(row["strategy_slot"])
            price = float(row.get("tips_min_price") or 0)
        except (KeyError, TypeError, ValueError):
            continue
        if key_by_slot.get(slot) in PRICE_TRIGGERED_STRATEGIES and price > 1.0:
            out[slot] = price
    return out


def line_price(odds: dict | None, *, goals: int, first_half: bool) -> float | None:
    """Live price of Over (goals so far + 0.5) in the current half, from the
    `_live_goal_odds` record (h1 / ft keyed "0.5", "1.5", ...)."""
    return next_goal_price(odds, goals=goals, first_half=first_half)


def _side_counts(block: dict | None, key: str) -> dict[str, int]:
    row = (block or {}).get(key) or {}
    try:
        return {"home": int(row.get("home") or 0), "away": int(row.get("away") or 0)}
    except (TypeError, ValueError):
        return {"home": 0, "away": 0}


def _tally_yellow(
    card_events: list[dict],
    home_team: str,
    away_team: str,
) -> dict[str, int]:
    home_yc = 0
    away_yc = 0
    for card in card_events or []:
        detail = str(card.get("detail", "")).lower()
        if "yellow" not in detail:
            continue
        team_name = card.get("team", "")
        if team_name == home_team:
            home_yc += 1
        elif team_name == away_team:
            away_yc += 1
        else:
            side = str(card.get("side") or "").lower()
            if side == "home":
                home_yc += 1
            elif side == "away":
                away_yc += 1
    return {"home": home_yc, "away": away_yc}


def _alert_h2h(overlay: dict) -> dict | None:
    """The banner's H2H numbers from a match-panel H2H payload, or None under 5 meetings."""
    try:
        summary = overlay.get("summary") or {}
        sample = int(summary.get("sample") or 0)
        patterns = overlay.get("patterns") or {}
        home_goals = float(patterns.get("home_goals"))
        away_goals = float(patterns.get("away_goals"))
        home_wins = int(summary.get("home_wins") or 0)
        draws = int(summary.get("draws") or 0)
        away_wins = int(summary.get("away_wins") or 0)
    except (TypeError, ValueError):
        return None
    if sample < DEFAULT_MIN_SAMPLE:
        return None
    return {
        "sample": sample,
        "home_avg": round(home_goals / sample, 1),
        "away_avg": round(away_goals / sample, 1),
        "home_wins": home_wins,
        "draws": draws,
        "away_wins": away_wins,
    }


@dataclass
class ScannerConfig:
    interval_sec: int = 60
    min_minute: int = 5
    slots: tuple[int, ...] = (1, 2, 4, 7)
    """Slot 3 (Form Bar) is off until an admin enables it."""
    max_matches_per_cycle: int = 400
    max_stats_http_per_cycle: int = 15
    stale_cleanup_minutes: int = 360
    match_history_days: int = 60
    """Days a cleaned-up match's minute-by-minute stats stay in `match_history`."""
    cleanup_every_cycles: int = 30
    odds_refresh_sec: int = 600
    live_odds_refresh_sec: int = 45


@dataclass
class Scanner:
    client: FootballAPIClient
    store: MinuteStore = field(default_factory=MinuteStore)
    cooldown: CooldownBook = field(default_factory=CooldownBook)
    weights: WeightSet = field(default_factory=WeightSet.defaults)
    config: ScannerConfig = field(default_factory=ScannerConfig)
    sink: AlertSink = field(default_factory=default_sink)
    persist: MatchPersist = field(default_factory=default_persist)
    thresholds: dict[int, float] = field(default_factory=lambda: dict(DEFAULT_THRESHOLDS))
    conditions: dict[int, list] = field(default_factory=dict)
    # Per-slot fingerprint of the stored admin config; stamped on alert payloads.
    config_versions: dict[int, str] = field(default_factory=dict)
    sweet_spot: SweetSpotWindows = field(default_factory=SweetSpotWindows)
    markets: dict[int, str] = field(default_factory=lambda: {8: MARKET_AVOID_DEFEAT})
    """slot -> what its alerts settle on (`strategy_rules.market`); goal if absent."""
    silent_slots: frozenset[int] = frozenset({8})
    """Slots whose alerts are recorded but not posted (`post_alerts` off)."""
    fire_prices: dict[int, float] = field(default_factory=dict)
    """slot -> live price its line must reach before it fires (1H goal's
    `tips_min_price`). Absent = fire as soon as the strategy says so."""
    _first_half_chances: dict[str, float] = field(default_factory=dict)
    """match id -> chance of a goal before half-time (0-1), from the watchlist:
    the board's "1H goal" tag and the 1H goal strategy (slot 9)."""
    _first_half_at: float = 0.0
    _cycles: int = 0
    _tuning_at: float = 0.0
    _cooldown_seeded: bool = False
    """Whether the cooldown memory has been rebuilt from recent alerts since start."""
    _odds_by_match: dict[str, dict[str, float]] = field(default_factory=dict)
    _odds_fetched_at: float = 0.0
    _league_ratings: Any = None
    """`kalchas_core.league_rating.RatingCache`, made on first use: the league's
    stars, stamped on each alert for the Telegram league line."""
    _live_odds_by_match: dict[str, dict] = field(default_factory=dict)
    """match id -> live 1X2 from the latest feed snapshot only, each line
    stamped ``fetched_at`` (UTC ISO) and, when the feed has a clock, ``minute``.
    Replaced on every fetch, so a match that drops out of the feed (market
    closed or suspended) loses its line instead of keeping an old price."""
    _live_goal_odds_by_match: dict[str, dict] = field(default_factory=dict)
    """match id -> live goal markets (``goal_markets_from_live_comments``) from
    the same feed snapshot as the 1X2, stamped ``fetched_at``; replaced the
    same way."""
    _live_odds_fetched_at: float = 0.0
    _comment_elapsed_by_match: dict[str, int] = field(default_factory=dict)
    _full_time_match_ids: set[str] = field(default_factory=set)
    over_first_half_mode: str = DEFAULT_FIRST_HALF_MODE
    """Which Over bet a first-half alert shows (admin `over_bet_settings`)."""
    _status_by_match: dict[str, str] = field(default_factory=dict)
    _stats_http_used: int = 0
    _stats_http_window_at: float = 0.0
    _outcome_evaluator: AlertOutcomeEvaluator = field(default_factory=AlertOutcomeEvaluator)
    _h2h_alert_by_pair: dict[tuple[int, int], dict | None] = field(default_factory=dict)
    _team_form_by_id: dict[int, tuple[float, TeamForm | None]] = field(default_factory=dict)
    """team id -> (monotonic expiry, form). The scanner runs for days, so this
    must expire, not just fill once per process."""

    def _hydrate_if_needed(self, match_id: str) -> None:
        if self.store.has(match_id):
            return
        try:
            history = self.persist.load_history(match_id)
        except Exception:
            logger.exception("failed loading history for %s", match_id)
            return
        if history:
            self.store.seed_history(match_id, history)
            logger.info("hydrated %s with %s minutes from postgres", match_id, len(history))

    def _refresh_odds_cache(self) -> None:
        self._refresh_kickoff_odds_cache()
        self._refresh_live_odds_cache()

    def _league_rating(self, country: str | None, league: str | None) -> dict | None:
        """The league's star rating (last 30 days), or None when unrated."""
        dsn = os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL")
        if not dsn or not league:
            return None
        if self._league_ratings is None:
            from kalchas_core.league_rating import RatingCache
            from kalchas_db.alerts import league_rating_rows_sync

            self._league_ratings = RatingCache(
                lambda since: league_rating_rows_sync(dsn, since=since)
            )
        rating = self._league_ratings.get(country, league)
        return rating.as_dict() if rating is not None else None

    def _refresh_kickoff_odds_cache(self) -> None:
        now = time.monotonic()
        if self._odds_fetched_at and now - self._odds_fetched_at < self.config.odds_refresh_sec:
            return
        fetch = getattr(self.client, "get_odds_1x2_today", None)
        if callable(fetch):
            try:
                fresh = fetch() or {}
                added = 0
                for match_id, odds in fresh.items():
                    key = str(match_id)
                    if key in self._odds_by_match:
                        continue
                    self._odds_by_match[key] = dict(odds)
                    added += 1
                logger.info(
                    "kickoff odds cache: %s matches (%s new)",
                    len(self._odds_by_match),
                    added,
                )
            except Exception:
                logger.exception("kickoff odds cache refresh failed")
        self._odds_fetched_at = now

    def _refresh_live_odds_cache(self) -> None:
        now = time.monotonic()
        if (
            self._live_odds_fetched_at
            and now - self._live_odds_fetched_at < self.config.live_odds_refresh_sec
        ):
            return
        bundle = getattr(self.client, "get_live_odds_comments_bundle", None)
        fetch = getattr(self.client, "get_live_odds_1x2", None)
        if callable(bundle) or callable(fetch):
            try:
                clocks: dict[str, int] = {}
                goal_markets: dict = {}
                if callable(bundle):
                    packed = bundle() or ({}, {})
                    fresh, clocks = packed[0] or {}, packed[1] or {}
                    ended = packed[2] if len(packed) > 2 else set()
                    goal_markets = (packed[3] if len(packed) > 3 else None) or {}
                else:
                    fresh = fetch() or {}
                    ended = set()
                fetched_at = datetime.now(UTC).isoformat(timespec="seconds")
                stamped: dict[str, dict] = {}
                for match_id, odds in (fresh or {}).items():
                    key = str(match_id)
                    line = dict(odds)
                    line["fetched_at"] = fetched_at
                    clock = (clocks or {}).get(match_id, (clocks or {}).get(key))
                    if clock is not None:
                        line["minute"] = int(clock)
                    stamped[key] = line
                dropped = len(self._live_odds_by_match.keys() - stamped.keys())
                self._live_odds_by_match = stamped
                self._live_goal_odds_by_match = {
                    str(match_id): {**markets, "fetched_at": fetched_at}
                    for match_id, markets in goal_markets.items()
                    if isinstance(markets, dict)
                }
                logger.info(
                    "live odds cache: %s matches (%s dropped from feed)",
                    len(stamped),
                    dropped,
                )
                if clocks:
                    self._comment_elapsed_by_match = {
                        str(match_id): int(elapsed) for match_id, elapsed in clocks.items()
                    }
                self._full_time_match_ids = {str(match_id) for match_id in (ended or set())}
            except Exception:
                logger.exception("live odds cache refresh failed")
        self._live_odds_fetched_at = now

    def _previous_status(self, match_id: str) -> str | None:
        cached = self._status_by_match.get(match_id)
        if cached:
            return cached
        try:
            header = self.persist.load_header(match_id)
        except Exception:  # noqa: BLE001 — header lookup must not take down the cycle
            return None
        status = str((header or {}).get("status_short") or "").strip().upper()
        if status:
            self._status_by_match[match_id] = status
            return status
        return None

    def _with_comment_clock(self, match: LiveMatch) -> LiveMatch:
        comment = self._comment_elapsed_by_match.get(match.match_id)
        if comment is None:
            return match
        elapsed, short, display = advance_stoppage_clock(
            match.minute,
            match.status_short,
            match.minute_display,
            comment_elapsed=comment,
        )
        if elapsed == match.minute and display == match.minute_display:
            return match
        return replace(
            match,
            minute=elapsed,
            status_short=short,
            minute_display=display,
        )

    def _with_event_stoppage(self, match: LiveMatch, events: list[dict]) -> LiveMatch:
        display = match.minute_display or ""
        if "+" not in display:
            return match
        base_s = display.split("+", 1)[0]
        if not base_s.isdigit():
            return match
        base = int(base_s)
        added = 0
        for event in events:
            try:
                minute = int(event.get("minute") or 0)
            except (TypeError, ValueError):
                continue
            if base < minute <= base + 15:
                added = max(added, minute - base)
        elapsed, short, filled = advance_stoppage_clock(
            match.minute,
            match.status_short,
            match.minute_display,
            event_added=added,
        )
        if elapsed == match.minute and filled == match.minute_display:
            return match
        return replace(
            match,
            minute=elapsed,
            status_short=short,
            minute_display=filled,
        )

    def _odds_payload(self, match_id: str) -> dict | None:
        """Kickoff 1X2 plus the live line only while it is fresh.

        A failed or skipped live fetch leaves the last snapshot in place; the
        age check keeps it off alerts, match rows and conditions once it is
        a few minutes old.
        """
        live = self._live_odds_by_match.get(match_id)
        if live is not None and fresh_live_line({"live": live}) is None:
            live = None
        return compose_odds_record(kickoff=self._odds_by_match.get(match_id), live=live)

    def _price_reached(
        self,
        match_id: str,
        slot: int,
        *,
        home_goals: int,
        away_goals: int,
        first_half: bool,
    ) -> bool:
        """Whether a price-triggered slot's line is at its fire price now.

        The line is Over goals so far + 0.5 in the current half (1H goal: the
        first-half market). No fresh price means not yet: the strategy keeps
        watching and fires on the cycle the price gets there.
        """
        need = self.fire_prices.get(int(slot))
        if need is None:
            return True
        odds = self._live_goal_odds(
            match_id, home_goals=home_goals, away_goals=away_goals, first_half=first_half
        )
        price = line_price(odds, goals=int(home_goals) + int(away_goals), first_half=first_half)
        return price is not None and price >= need - 1e-9

    def _live_goal_odds(
        self, match_id: str, *, home_goals: int, away_goals: int, first_half: bool
    ) -> dict | None:
        """Live goal-market prices at alert time, for judging alerts at real prices.

        Only while fresh (same age limit as the live 1X2). Keeps every full-time
        x.5 line, the first-half lines while the first half is on, the market
        on the next goal (goal number = goals so far + 1) and BTTS.
        """
        markets = self._live_goal_odds_by_match.get(match_id)
        if not markets or fresh_live_line({"live": markets}) is None:
            return None
        out: dict = {"fetched_at": markets["fetched_at"]}
        if markets.get("ft"):
            out["ft"] = markets["ft"]
        if first_half and markets.get("h1"):
            out["h1"] = markets["h1"]
        next_no = str(int(home_goals) + int(away_goals) + 1)
        nxt = (markets.get("next_goal") or {}).get(next_no)
        if nxt:
            out["next_goal"] = {"goal": int(next_no), **nxt}
        if markets.get("btts"):
            out["btts"] = markets["btts"]
        return out if len(out) > 1 else None

    def _h2h_for_alert(self, match: LiveMatch) -> dict | None:
        """Goals-per-meeting and W/D/L for the Telegram banner. Cache first.

        A miss fetches once and writes the same ``panel_cache`` row the match
        panel's H2H tab reads, so opening H2H on the board after an alert
        costs no second ``get_H2H`` call.
        """
        try:
            home_id = int(match.home_team_id or 0)
            away_id = int(match.away_team_id or 0)
        except (TypeError, ValueError):
            return None
        if home_id <= 0 or away_id <= 0 or home_id == away_id:
            return None
        pair = (min(home_id, away_id), max(home_id, away_id))
        overlay = self._h2h_from_panel_cache(match, home_id, away_id)
        if overlay is not None:
            self._h2h_alert_by_pair[pair] = overlay
            return overlay
        if pair in self._h2h_alert_by_pair:
            return self._h2h_alert_by_pair[pair]
        fetch = getattr(self.client, "get_head_to_head", None)
        if not callable(fetch):
            self._h2h_alert_by_pair[pair] = None
            return None
        try:
            fixtures = fetch(home_id, away_id, last=DEFAULT_LAST)
        except RateLimitBudgetExceeded:
            return None
        except Exception:
            logger.exception("h2h fetch failed for %s", match.match_id)
            return None
        overlay = build_h2h_payload(
            fixtures or [],
            home_team_id=home_id,
            away_team_id=away_id,
            home_team=match.home_team,
            away_team=match.away_team,
        )
        # Same rule as the API route: thin samples are not cached.
        dsn = os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL")
        if dsn and overlay["summary"]["sample"] >= DEFAULT_MIN_SAMPLE:
            try:
                from kalchas_db.panel_cache import pair_cache_key, save_panel_cache

                save_panel_cache(dsn, pair_cache_key("h2h", home_id, away_id), overlay)
            except Exception:
                logger.exception("failed caching h2h for %s", match.match_id)
        snippet = _alert_h2h(overlay)
        self._h2h_alert_by_pair[pair] = snippet
        return snippet

    def _h2h_from_panel_cache(self, match: LiveMatch, home_id: int, away_id: int) -> dict | None:
        dsn = os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL")
        if not dsn:
            return None
        try:
            from kalchas_db.panel_cache import load_panel_cache, pair_cache_key

            cached = load_panel_cache(dsn, pair_cache_key("h2h", home_id, away_id))
        except Exception:  # noqa: BLE001 - missing table must not block alerts
            return None
        if not isinstance(cached, dict):
            return None
        return _alert_h2h(
            orient_h2h_payload(
                cached,
                home_team_id=home_id,
                away_team_id=away_id,
                home_team=match.home_team,
                away_team=match.away_team,
            )
        )

    def _team_form_for(self, team_id: int) -> TeamForm | None:
        """Recent goals scored/conceded for Form Bar. `None` only when nothing
        could be fetched; Form Bar itself decides whether a short history is
        enough to read (`FORM_BAR_MIN_GAMES`). Cached in-process and in `panel_cache`
        (across restarts/replicas), both for `TEAM_FORM_CACHE_HOURS`. A failed
        fetch (budget exhausted, provider error) is only remembered for
        `TEAM_FORM_RETRY_SEC`, so it never sticks as "no form".
        """
        try:
            tid = int(team_id)
        except (TypeError, ValueError):
            return None
        if tid <= 0:
            return None
        now = time.monotonic()
        hit = self._team_form_by_id.get(tid)
        if hit is not None and hit[0] > now:
            return hit[1]

        form = self._team_form_from_cache_or_fetch(tid)
        if form is None:
            self._team_form_by_id[tid] = (now + TEAM_FORM_RETRY_SEC, None)
            return None
        self._team_form_by_id[tid] = (now + TEAM_FORM_CACHE_HOURS * 3600, form)
        return form

    def _team_form_from_cache_or_fetch(self, team_id: int) -> TeamForm | None:
        """`None` only when nothing could be fetched; a team with no played
        fixtures is a real `EMPTY_FORM`, and is cached as one."""
        dsn = os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL")
        cache_key = form_cache_key(team_id)

        if dsn:
            try:
                from kalchas_db.panel_cache import load_panel_cache

                cached = load_panel_cache(dsn, cache_key, ttl_hours=TEAM_FORM_CACHE_HOURS)
            except Exception:  # noqa: BLE001 - missing table must not block alerts
                cached = None
            form = form_from_cache_payload(cached)
            if form is not None:
                return form

        fetch = getattr(self.client, "get_team_fixtures", None)
        if not callable(fetch):
            return None
        try:
            raw_fixtures = fetch(team_id)
        except RateLimitBudgetExceeded:
            return None
        except Exception:
            logger.exception("team fixtures fetch failed for %s", team_id)
            return None

        form = calculate_team_form(played_fixtures(raw_fixtures or []), team_id, window=FORM_WINDOW)

        if dsn:
            try:
                from kalchas_db.panel_cache import save_panel_cache

                save_panel_cache(dsn, cache_key, form_cache_payload(form))
            except Exception:
                logger.exception("failed caching team form for %s", team_id)
        return form

    def _claim_stats_http(self) -> bool:
        now = time.monotonic()
        window = 60.0
        if now - self._stats_http_window_at >= window:
            self._stats_http_window_at = now
            self._stats_http_used = 0
        if self._stats_http_used >= self.config.max_stats_http_per_cycle:
            return False
        self._stats_http_used += 1
        return True

    def _ingest_stats(self, match: LiveMatch, stats_raw: dict) -> tuple[object, dict | None]:
        stats_list = api_statistics_to_list(stats_raw)
        home_poss, away_poss = possession_from_stats(stats_list)
        timeline = self.store.merge_snapshot(
            match.match_id,
            match.minute,
            stats_list,
            home_possession=home_poss,
            away_possession=away_poss,
            home_goals=match.home_score,
            away_goals=match.away_score,
        )
        return timeline, self.store.latest_block(match.match_id, match.minute)

    def _persist_minute(self, match: LiveMatch, block: dict | None) -> None:
        try:
            self.persist.save_minute(
                match_id=match.match_id,
                home_team=match.home_team,
                away_team=match.away_team,
                home_team_id=match.home_team_id,
                away_team_id=match.away_team_id,
                league_name=match.league_name or None,
                league_id=match.league_id or None,
                status_short=match.status_short,
                home_score=match.home_score,
                away_score=match.away_score,
                minute=match.minute,
                minute_display=match.minute_display or None,
                minute_block=block or {},
                lineup=lineup_from_event(match.raw),
                substitutions=substitutions_from_event(match.raw),
                country_name=match.country_name or None,
                country_logo=https_asset_url(match.country_logo) or None,
                home_team_logo=https_asset_url(match.home_team_logo) or None,
                away_team_logo=https_asset_url(match.away_team_logo) or None,
                odds=self._odds_payload(match.match_id),
                prices=self._minute_prices(match),
            )
        except Exception:
            logger.exception("failed persisting minute for %s", match.match_id)

    def _minute_prices(self, match: LiveMatch) -> dict | None:
        """The live prices to keep with this minute's stats (fresh ones only).

        Same feed the alerts read, already fetched every `live_odds_refresh_sec`
        for every live match, so saving it costs no extra API calls.
        """
        try:
            live = self._live_odds_by_match.get(match.match_id)
            if live is not None and fresh_live_line({"live": live}) is None:
                live = None
            markets = self._live_goal_odds_by_match.get(match.match_id)
            if markets and fresh_live_line({"live": markets}) is None:
                markets = None
            if live is None and not markets:
                return None
            first_half = _in_first_half(match.status_short)
            return minute_prices(
                live,
                markets,
                goals=int(match.home_score) + int(match.away_score),
                first_half=first_half,
            )
        except Exception:
            logger.exception("minute prices failed for %s", match.match_id)
            return None

    def _prior_stored_minute(self, match_id: str) -> int:
        header: dict | None = None
        loader = getattr(self.persist, "load_header", None)
        if callable(loader):
            try:
                header = loader(match_id)
            except Exception:
                logger.exception("failed loading header for %s", match_id)
        if header:
            try:
                prior = int(header.get("minute") or 0)
            except (TypeError, ValueError):
                prior = 0
            if prior > 0:
                return prior
        try:
            history = self.persist.load_history(match_id)
            minutes = [int(key) for key in history]
            if minutes:
                return max(minutes)
        except Exception:
            logger.exception("failed loading history clock for %s", match_id)
        return 0

    def process_match(self, match: LiveMatch) -> list[dict]:
        self._refresh_tuning()
        self._refresh_odds_cache()
        self._hydrate_if_needed(match.match_id)
        match = self._with_comment_clock(match)
        if match.match_id in self._full_time_match_ids:
            match = replace(match, status_short="FT")
        match = hold_playing_period(match, previous_status=self._previous_status(match.match_id))
        self._status_by_match[match.match_id] = (match.status_short or "").strip().upper()
        if match.raw:
            match = self._with_event_stoppage(
                match,
                api_events_to_ssot(
                    match.raw,
                    match.home_team_id,
                    match.away_team_id,
                    home_team=match.home_team,
                    away_team=match.away_team,
                ),
            )
        status = (match.status_short or "").strip().upper()
        if status in TERMINAL_STATUS:
            clock = match.minute if match.minute > 0 else self._prior_stored_minute(match.match_id)
            ended = replace(match, minute=clock)
            self._persist_minute(ended, None)
            events = api_events_to_ssot(
                match.raw or {},
                match.home_team_id,
                match.away_team_id,
                home_team=match.home_team,
                away_team=match.away_team,
            )
            self._settle_open_alerts(ended, events)
            self._grade_over_bets(ended)
            return []
        # Live get_events / WS rows already carry statistics, lineup, substitutions,
        # goalscorer, cards, and country. Extra get_statistics / get_lineups /
        # get_events calls are fallbacks only. 1X2 comes from a cached get_odds
        # window, not a per-match request. H2H stays off this cycle.
        stats_raw = statistics_from_event(match.raw)
        timeline = None
        block: dict | None = None
        if stats_raw is not None:
            timeline, block = self._ingest_stats(match, stats_raw)
        # Persist the clock before any stats HTTP. An hour-long rate-limit
        # sleep used to freeze this method and starve /api/live's 15-minute window.
        self._persist_minute(match, block)
        if (
            stats_raw is None
            and match.minute >= self.config.min_minute
            and self._claim_stats_http()
        ):
            try:
                stats_raw = self.client.get_fixture_statistics(match.match_id)
            except RateLimitBudgetExceeded:
                stats_raw = None
            if stats_raw is not None:
                timeline, block = self._ingest_stats(match, stats_raw)
                self._persist_minute(match, block)

        # Prefer events embedded in the live get_events row (saves a free-tier call).
        events_raw: object
        if match.raw:
            events_raw = match.raw
        elif match.minute >= self.config.min_minute:
            try:
                events_raw = self.client.get_fixture_events(match.match_id)
            except RateLimitBudgetExceeded:
                events_raw = {}
        else:
            events_raw = {}
        ssot_events = api_events_to_ssot(
            events_raw,
            match.home_team_id,
            match.away_team_id,
            home_team=match.home_team,
            away_team=match.away_team,
        )
        try:
            self.persist.save_events(match.match_id, ssot_events)
        except Exception:
            logger.exception("failed persisting events for %s", match.match_id)
        self._settle_open_alerts(match, ssot_events)
        if match.minute < self.config.min_minute or timeline is None:
            return []
        goals, cards = convert_ssot_events(
            ssot_events, home_team=match.home_team, away_team=match.away_team
        )
        reds = tally_red_cards(cards, match.home_team, match.away_team)
        tslg = compute_tslg_status(
            {
                "home_team": match.home_team,
                "away_team": match.away_team,
                "home_score": match.home_score,
                "away_score": match.away_score,
                "goal_events": goals,
                "current_minute": match.minute,
            },
            minute=match.minute,
        )

        odds_payload = self._odds_payload(match.match_id)
        home_odds, away_odds = home_away_odds(odds_payload)
        draw_odds = kickoff_draw_odds(odds_payload)
        first_half = _in_first_half(match.status_short)
        live_home, live_away = live_home_away_odds(odds_payload)
        yellow, red = count_cards_by_side(ssot_events)
        candidates = evaluate_match(
            timeline,
            home_goals=match.home_score,
            away_goals=match.away_score,
            weights=self.weights,
            thresholds=self.thresholds,
            slots=self.config.slots,
            league_id=match.league_id,
            league_name=match.league_name or None,
            country_name=match.country_name or None,
            home_team_form=self._team_form_for(match.home_team_id),
            away_team_form=self._team_form_for(match.away_team_id),
            home_odds=home_odds,
            away_odds=away_odds,
            live_home_odds=live_home,
            live_away_odds=live_away,
            yellow_cards=yellow,
            red_cards=red,
            conditions=self.conditions,
            draw_odds=draw_odds,
            first_half=first_half,
            first_half_goal_chance=self._first_half_chances.get(str(match.match_id)),
        )
        candidates = [
            cand
            for cand in candidates
            if self._price_reached(
                match.match_id,
                cand.strategy_slot,
                home_goals=match.home_score,
                away_goals=match.away_score,
                first_half=first_half,
            )
        ]
        pending: list[tuple] = []
        for cand in candidates:
            team = cand.side.value if cand.side else None
            decision = self.cooldown.decide(
                match.match_id,
                cand.strategy_slot,
                match.minute,
                cand.value,
                team=team,
                goal_events=goals,
                last_goal=tslg.get("last_goal") or None,
                red_cards=reds,
                first_half=first_half,
            )
            if not decision.can_send:
                logger.debug(
                    "blocked %s S%s: %s",
                    match.match_id,
                    cand.strategy_slot,
                    decision.blocked_by,
                )
                continue
            pending.append((cand, team, decision))
        board = None
        pi1_reading: dict[str, Any] = {}
        goal_odds = None
        if pending:
            goal_odds = self._live_goal_odds(
                match.match_id,
                home_goals=match.home_score,
                away_goals=match.away_score,
                first_half=first_half,
            )
            raw_board = board_snapshot(
                timeline,
                home_goals=match.home_score,
                away_goals=match.away_score,
                weights=self.weights,
                thresholds=self.thresholds,
                league_id=match.league_id,
                league_name=match.league_name or None,
                country_name=match.country_name or None,
                home_team_form=self._team_form_for(match.home_team_id),
                away_team_form=self._team_form_for(match.away_team_id),
                home_odds=home_odds,
                away_odds=away_odds,
                live_home_odds=live_home,
                live_away_odds=live_away,
                yellow_cards=yellow,
                red_cards=red,
                conditions=self.conditions,
                draw_odds=draw_odds,
                first_half=first_half,
            )
            board = compact_board(raw_board)
            # payload "pi1" is InPlayScanner's PI 1 (Comeback's stat line, BFbot's
            # terms). Since 2026-12-07 that reading is Δ10′, not Strategy 6.
            pi1_teams = (raw_board.get("strategy_status") or {}).get("pressure_index", {}).get(
                "teams"
            ) or {}
            pi1_reading = {
                side: (pi1_teams.get(side) or {}).get("value") for side in ("home", "away")
            }
        emitted: list[dict] = []
        for cand, team, decision in pending:
            detail = cand.detail or {}
            payload = {
                "event": "alert",
                "match_id": match.match_id,
                "home": match.home_team,
                "away": match.away_team,
                "minute": match.minute,
                "score": f"{match.home_score}-{match.away_score}",
                "strategy_slot": cand.strategy_slot,
                "strategy": cand.strategy_key,
                "team": team,
                "value": cand.value,
                "tslg": tslg.get("display"),
                "tslg_home": tslg.get("home_minutes"),
                "tslg_away": tslg.get("away_minutes"),
                "league": match.league_name or None,
                "country": match.country_name or None,
                "sot": _side_counts(block, "shots_on_target"),
                "sofft": _side_counts(block, "shots_off_target"),
                "corners": _side_counts(block, "corners"),
                "attacks": _side_counts(block, "attacks"),
                "da": _side_counts(block, "dangerous_attacks"),
                "possession": _side_counts(block, "possession"),
                "yc": _tally_yellow(cards, match.home_team, match.away_team),
                "rc": {"home": reds.get("home", 0), "away": reds.get("away", 0)},
                "odds": odds_payload,
                "board": board or {},
                "sweet_spot": sweet_spot_flag(
                    match.minute,
                    status_short=match.status_short,
                    minute_display=match.minute_display,
                    windows=self.sweet_spot,
                    next_goal_price=fair_next_goal_price(
                        goal_odds,
                        goals=match.home_score + match.away_score,
                        first_half=first_half,
                    ),
                ),
            }
            if goal_odds:
                payload["live_goal_odds"] = goal_odds
            league_rating = self._league_rating(match.country_name, match.league_name)
            if league_rating:
                payload["league_rating"] = league_rating
            market = self.markets.get(cand.strategy_slot, MARKET_GOAL)
            payload["market"] = market
            if cand.strategy_slot in self.silent_slots:
                payload["post"] = False
            if pi1_reading:
                payload["pi1"] = pi1_reading
            if market == MARKET_GOAL:
                over_bet = over_bets_for_alert(
                    score=payload["score"],
                    first_half=first_half,
                    goal_odds=goal_odds,
                    # 1H goal's bet is Over 0.5 by half-time, whatever the admin
                    # picked for other first-half alerts.
                    first_half_mode=(
                        HT_O05 if cand.strategy_key == "fh_goal" else self.over_first_half_mode
                    ),
                )
                if over_bet:
                    payload["over_bet"] = over_bet
            if cand.strategy_key == "comeback" and cand.side is not None:
                own_live, other_live = (
                    (live_home, live_away) if cand.side.value == "home" else (live_away, live_home)
                )
                own_ko, other_ko = (
                    (home_odds, away_odds) if cand.side.value == "home" else (away_odds, home_odds)
                )
                payload["comeback"] = {
                    "avoid_defeat_chance": detail.get("avoid_defeat_chance"),
                    "favourite_kickoff": own_ko,
                    "leader_kickoff": other_ko,
                    "favourite_live": own_live,
                    "leader_live": other_live,
                    "rule": detail.get("rule"),
                    "terms": detail.get("terms") or [],
                }
            if cand.strategy_key == "fh_goal":
                # The first-half Over 0.5 price is in over_bet (ht_o05) above.
                payload["first_half_goal"] = {
                    "chance": detail.get("first_half_chance"),
                    "chance_left": detail.get("chance_left"),
                }
            if cand.strategy_key == "delta_goal":
                payload["form_bar"] = detail
            if cand.side is not None:
                # Chance the alerted team scores before full time; stamped so
                # results can later be checked against what was said at the time.
                chance = chance_record(
                    scoring_chance(
                        cand.side,
                        minute=match.minute,
                        home_goals=match.home_score,
                        away_goals=match.away_score,
                        home_odds=home_odds,
                        draw_odds=draw_odds,
                        away_odds=away_odds,
                        first_half=first_half,
                    )
                )
                if chance:
                    payload["chance"] = chance
            if timeline is not None:
                last_5 = last_5min_block(timeline)
                last_10 = last_10min_block(timeline)
                if last_5:
                    payload["last_5min"] = last_5
                if last_10:
                    payload["last_10min"] = last_10
            h2h = self._h2h_for_alert(match)
            if h2h:
                payload["h2h"] = h2h
            payload["home_logo"] = https_asset_url(match.home_team_logo) or None
            payload["away_logo"] = https_asset_url(match.away_team_logo) or None
            payload["country_logo"] = https_asset_url(match.country_logo) or None
            payload["status_short"] = match.status_short
            config_version = self.config_versions.get(cand.strategy_slot)
            if config_version:
                payload["config_version"] = config_version
            self.sink.emit(payload)
            self.cooldown.confirm(decision.cooldown_key)
            emitted.append(payload)
        return emitted

    def run_once(self) -> int:
        self._refresh_odds_cache()
        self._refresh_tuning()
        self._refresh_first_half_chances()
        matches = self.client.get_live_fixtures()
        matches.sort(
            key=lambda item: (
                0 if statistics_from_event(item.raw) is not None else 1,
                -int(item.minute or 0),
            )
        )
        total_live = len(matches)
        if total_live > self.config.max_matches_per_cycle:
            logger.warning(
                "live list %s exceeds %s; processing sorted prefix",
                total_live,
                self.config.max_matches_per_cycle,
            )
            matches = matches[: self.config.max_matches_per_cycle]
        logger.info("cycle: %s live matches", len(matches))
        n = 0
        for match in matches:
            try:
                n += len(self.process_match(match))
            except Exception:
                logger.exception("failed processing match %s", match.match_id)
        self._cycles += 1
        if self._cycles % self.config.cleanup_every_cycles == 0:
            self._maybe_cleanup()
        return n

    def _refresh_first_half_chances(self) -> None:
        """Re-read the watchlist's first-half chances every 10 minutes. Days
        either side of today (UTC), so a match after midnight is found."""
        now = time.monotonic()
        if self._first_half_at and now - self._first_half_at < 600:
            return
        self._first_half_at = now
        if 9 not in self.config.slots:
            return
        dsn = os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL")
        if not dsn:
            return
        try:
            from kalchas_db.watchlist import first_half_chances

            today = datetime.now(UTC).date()
            days = [today + timedelta(days=offset) for offset in (-1, 0, 1)]
            self._first_half_chances = first_half_chances(dsn, days)
        except Exception:
            logger.exception("failed loading first-half chances")

    def _refresh_tuning(self) -> None:
        now = time.monotonic()
        if self._tuning_at and now - self._tuning_at < 15:
            return
        dsn = os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL")
        if not dsn:
            self._tuning_at = now
            return
        try:
            from kalchas_db.settings import (
                KEY_BY_SLOT,
                config_fingerprints,
                get_board_settings,
                load_runtime_bundle,
            )

            bundle = load_runtime_bundle(dsn)
            self.config_versions = config_fingerprints(bundle)
            try:
                self.sweet_spot = SweetSpotWindows.from_mapping(get_board_settings(dsn))
            except Exception:
                logger.exception("failed loading sweet-spot windows")
            try:
                from kalchas_db.over_bets import get_settings_sync as get_over_bet_settings

                self.over_first_half_mode = get_over_bet_settings(dsn)["first_half_mode"]
            except Exception:
                logger.exception("failed loading over-bet settings")
            stored_w = bundle.get("weights") or {}
            if stored_w:
                self.weights = WeightSet.from_overrides(stored_w)
            stored_th = bundle.get("thresholds") or {}
            self.thresholds = {**DEFAULT_THRESHOLDS, **stored_th}
            self.conditions = bundle.get("conditions") or {}
            enabled = tuple(
                int(row["strategy_slot"])
                for row in bundle.get("rules") or []
                if row.get("enabled") and int(row["strategy_slot"]) in KEY_BY_SLOT
            )
            if enabled:
                self.config.slots = enabled
            self._outcome_evaluator = evaluator_from_rule_rows(bundle.get("rules") or [])
            self.markets = {
                int(row["strategy_slot"]): str(row.get("market") or MARKET_GOAL)
                for row in bundle.get("rules") or []
            }
            self.silent_slots = frozenset(
                int(row["strategy_slot"])
                for row in bundle.get("rules") or []
                if row.get("post_alerts") is False
            )
            self.fire_prices = fire_prices_from_rules(bundle.get("rules") or [])
            rules: dict[int, CooldownRules] = {}
            for row in bundle.get("rules") or []:
                slot = int(row["strategy_slot"])
                # A result-market alert's moment is usually just after a goal,
                # and it is not the same bet as a goal strategy's alert.
                on_result = str(row.get("market") or MARKET_GOAL) == MARKET_AVOID_DEFEAT
                bypass = row.get("cooldown_bypass_delta")
                if slot == 4 and bypass is not None and float(bypass) <= 1.0:
                    bypass = None
                elif bypass is not None and float(bypass) <= 0:
                    # Admin shows an empty bypass as 0: a rise of 0 would
                    # re-fire every minute, so 0 means off.
                    bypass = None
                elif bypass is not None:
                    bypass = float(bypass)
                else:
                    bypass = DEFAULT_BYPASS_DELTA.get(slot)
                rules[slot] = CooldownRules(
                    strategy_slot=slot,
                    base_cooldown_minutes=int(row.get("cooldown_minutes") or DEFAULT_BASE_COOLDOWN),
                    value_delta_threshold=bypass,
                    rearm_after_drop=slot == 4,
                    max_fire_minute=(
                        int(row["max_fire_minute"])
                        if row.get("max_fire_minute") is not None
                        else None
                    ),
                    max_fire_minute_1h=(
                        int(row["max_fire_minute_1h"])
                        if row.get("max_fire_minute_1h") is not None
                        else None
                    ),
                    once_per_half=bool(row.get("once_per_half")),
                    mute_after_goal=not on_result,
                    team_stack=not on_result,
                )
            if rules:
                self.cooldown.rules = rules
        except Exception:
            logger.exception("failed loading admin settings")
        self._tuning_at = now
        if not self._cooldown_seeded:
            self._seed_cooldown(dsn)

    def _seed_cooldown(self, dsn: str) -> None:
        """Rebuild the cooldown memory from recent alerts, once per process.

        The memory lives in this process, so without this every restart or
        deploy forgets which teams already alerted: a "once per half" strategy
        could fire again in the same half, and cooldowns restart from zero.
        """
        try:
            from kalchas_db.alerts import list_recent_alerts_for_cooldown_sync

            rows = list_recent_alerts_for_cooldown_sync(dsn, hours=COOLDOWN_SEED_HOURS)
        except Exception:
            logger.exception("failed rebuilding cooldown memory; will retry")
            return
        for row in rows:
            if row.get("strategy_slot") is None or row.get("minute") is None:
                continue
            self.cooldown.seed(
                row["match_id"],
                int(row["strategy_slot"]),
                team=row.get("team") or None,
                minute=int(row["minute"]),
                value=float(row.get("value") or 0.0),
                first_half=_in_first_half(row.get("status_short")),
                fired_at=row.get("created_at"),
            )
        self._cooldown_seeded = True
        logger.info("cooldown memory rebuilt from %s recent alerts", len(rows))

    def _settle_open_alerts(self, match: LiveMatch, events: list[dict]) -> None:
        dsn = getattr(self.persist, "dsn", None)
        if not dsn:
            return
        try:
            from kalchas_scanner.settle import persist_settled_alerts

            persist_settled_alerts(
                dsn,
                match_id=match.match_id,
                current_minute=int(match.minute),
                current_score=f"{match.home_score}-{match.away_score}",
                status_short=match.status_short,
                events=events,
                evaluator=self._outcome_evaluator,
            )
        except Exception:
            logger.exception("failed settling alerts for %s", match.match_id)

    def _grade_over_bets(self, match: LiveMatch) -> None:
        """Grade each alert's Over bets once the match is over (90-minute score)."""
        dsn = getattr(self.persist, "dsn", None)
        if not dsn or (match.status_short or "").strip().upper() not in GRADED_STATUS:
            return
        try:
            from kalchas_scanner.settle import persist_graded_over_bets

            persist_graded_over_bets(dsn, match)
        except Exception:
            logger.exception("failed grading over bets for %s", match.match_id)

    def _maybe_cleanup(self) -> None:
        dsn = getattr(self.persist, "dsn", None)
        if not dsn:
            return
        try:
            from kalchas_db.matches import delete_stale_matches_sync

            deleted = delete_stale_matches_sync(
                dsn,
                max_age_minutes=self.config.stale_cleanup_minutes,
                history_days=self.config.match_history_days,
            )
            if deleted:
                logger.info("cleaned %s stale matches", deleted)
        except Exception:
            logger.exception("stale match cleanup failed")

    def run_forever(self) -> None:
        while True:
            started = time.monotonic()
            try:
                self.run_once()
            except Exception:
                logger.exception("scanner cycle failed")
            elapsed = time.monotonic() - started
            sleep_for = max(1.0, self.config.interval_sec - elapsed)
            time.sleep(sleep_for)
