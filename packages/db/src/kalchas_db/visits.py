"""Visitor log: one row per visit, for the admin Visitors tab.

Two writers feed it:

* every HTML page load (server side, no JS needed) -- recorded as an
  anonymous row keyed by masked IP + user agent, ``visitor_id`` NULL;
* every board poll that carries a visitor id (the JS heartbeat the live
  count already uses), and the watchlist pages' own ping.

When a heartbeat arrives, any anonymous page-load rows from the same masked
IP and user agent inside the visit gap are folded into that visitor's visit,
so a human shows up once with their referrer and landing path, and the rows
that stay anonymous are the clients that never ran JS.

A visit ends after `VISIT_GAP_SECONDS` of silence; rows older than
`RETENTION_DAYS` are deleted whenever a new visit starts.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from sqlalchemy import text

from kalchas_db.sync import sync_engine

log = logging.getLogger(__name__)

VISIT_GAP_SECONDS = 1800
"""Silence longer than this starts a new visit (the usual 30-minute rule)."""

RETENTION_DAYS = 30

MAX_MATCHES_PER_VISIT = 50

FIND_ANON_PAGE_LOAD = text(
    """
    SELECT id FROM visitor_sessions
    WHERE visitor_id IS NULL
      AND ip_masked IS NOT DISTINCT FROM :ip_masked
      AND user_agent IS NOT DISTINCT FROM :user_agent
      AND last_seen >= NOW() - (:gap_seconds || ' seconds')::INTERVAL
    ORDER BY last_seen DESC
    LIMIT 1
    """
)

TOUCH_PAGE_LOAD = text(
    """
    UPDATE visitor_sessions SET
        last_seen = NOW(),
        page_loads = page_loads + 1,
        country = COALESCE(:country, country),
        referrer = COALESCE(referrer, :referrer),
        via = COALESCE(via, :via),
        post_ref = COALESCE(post_ref, :post_ref)
    WHERE id = :id
    """
)

INSERT_PAGE_LOAD = text(
    """
    INSERT INTO visitor_sessions (
        visitor_id, ip_masked, country, user_agent, referrer, landing_path, page_loads,
        via, post_ref
    ) VALUES (
        NULL, :ip_masked, :country, :user_agent, :referrer, :landing_path, 1, :via, :post_ref
    )
    """
)

FIND_FOR_HEARTBEAT = text(
    """
    SELECT id, visitor_id, page_loads, referrer, landing_path, first_seen, via, post_ref
    FROM visitor_sessions
    WHERE last_seen >= NOW() - (:gap_seconds || ' seconds')::INTERVAL
      AND (
        visitor_id = :visitor_id
        OR (
          visitor_id IS NULL
          AND ip_masked IS NOT DISTINCT FROM :ip_masked
          AND user_agent IS NOT DISTINCT FROM :user_agent
        )
      )
    ORDER BY (visitor_id IS NULL), last_seen DESC
    """
)

TOUCH_HEARTBEAT = text(
    """
    UPDATE visitor_sessions SET
        visitor_id = :visitor_id,
        last_seen = NOW(),
        first_seen = LEAST(first_seen, :first_seen),
        heartbeats = heartbeats + 1,
        page_loads = page_loads + :absorbed_loads,
        ip_masked = COALESCE(:ip_masked, ip_masked),
        country = COALESCE(:country, country),
        user_agent = COALESCE(:user_agent, user_agent),
        referrer = COALESCE(referrer, :referrer),
        landing_path = COALESCE(landing_path, :landing_path),
        via = COALESCE(via, :via),
        post_ref = COALESCE(post_ref, :post_ref),
        matches_viewed = CASE
            WHEN CAST(:match_id AS TEXT) IS NULL
              OR CAST(:match_id AS TEXT) = ANY(matches_viewed)
              OR cardinality(matches_viewed) >= :max_matches
            THEN matches_viewed
            ELSE array_append(matches_viewed, CAST(:match_id AS TEXT))
        END
    WHERE id = :id
    """
)

INSERT_HEARTBEAT = text(
    """
    INSERT INTO visitor_sessions (
        visitor_id, ip_masked, country, user_agent, referrer, heartbeats, matches_viewed
    ) VALUES (
        :visitor_id, :ip_masked, :country, :user_agent, :referrer, 1,
        CASE WHEN CAST(:match_id AS TEXT) IS NULL THEN '{}'::TEXT[]
             ELSE ARRAY[CAST(:match_id AS TEXT)] END
    )
    """
)

DELETE_IDS = text("DELETE FROM visitor_sessions WHERE id = ANY(:ids)")

MARK_TELEGRAM = {
    "telegram_free": text(
        """
        UPDATE visitor_sessions SET telegram_free = TRUE
        WHERE id = (
            SELECT id FROM visitor_sessions WHERE visitor_id = :visitor_id
            ORDER BY last_seen DESC LIMIT 1
        )
        """
    ),
    "telegram_paid": text(
        """
        UPDATE visitor_sessions SET telegram_paid = TRUE
        WHERE id = (
            SELECT id FROM visitor_sessions WHERE visitor_id = :visitor_id
            ORDER BY last_seen DESC LIMIT 1
        )
        """
    ),
}

MAX_WATCHLIST_EVENTS = 20

MARK_WATCHLIST = text(
    """
    UPDATE visitor_sessions SET
        watchlist = CASE
            WHEN CAST(:event AS TEXT) = ANY(watchlist) OR cardinality(watchlist) >= :max_events
            THEN watchlist
            ELSE array_append(watchlist, CAST(:event AS TEXT))
        END
    WHERE id = (
        SELECT id FROM visitor_sessions WHERE visitor_id = :visitor_id
        ORDER BY last_seen DESC LIMIT 1
    )
    """
)

PRUNE_OLD = text(
    """
    DELETE FROM visitor_sessions
    WHERE last_seen < NOW() - (:retention_days || ' days')::INTERVAL
    """
)

SELECT_VISITS = text(
    """
    SELECT s.id, s.visitor_id, s.ip_masked, s.country, s.user_agent, s.referrer,
           s.landing_path, s.first_seen, s.last_seen, s.page_loads, s.heartbeats,
           s.matches_viewed, s.telegram_free, s.telegram_paid, s.watchlist,
           s.via, s.post_ref, v.first_ever, v.visit_count
    FROM visitor_sessions s
    LEFT JOIN LATERAL (
        SELECT MIN(first_seen) AS first_ever, COUNT(*)::int AS visit_count
        FROM visitor_sessions s2
        WHERE s2.visitor_id = s.visitor_id
    ) v ON s.visitor_id IS NOT NULL
    WHERE s.last_seen >= :since AND s.first_seen < :until
    ORDER BY s.last_seen DESC
    LIMIT :limit
    """
)

# Where a viewed match's name can come from, best first. Live `matches` rows
# are deleted once a game ends, so most viewed matches are only found in the
# archives or in the alerts we sent on them. An alert's own time stands in for
# kick-off when nothing better is known: alerts fire during the game.
MATCH_NAME_SOURCES = (
    text(
        """
        SELECT match_id, home_team, away_team, league_name AS league, kickoff_at AS kickoff
        FROM matches WHERE match_id = ANY(:ids)
        """
    ),
    text(
        """
        SELECT match_id, home_team, away_team, league_name AS league, kickoff_at AS kickoff
        FROM match_history WHERE match_id = ANY(:ids)
        """
    ),
    text(
        """
        SELECT match_id,
               payload->'home'->>'name' AS home_team,
               payload->'away'->>'name' AS away_team,
               payload->'league'->>'name' AS league,
               payload->>'kickoff' AS kickoff
        FROM watchlist_matches WHERE match_id = ANY(:ids)
        """
    ),
    text(
        """
        SELECT match_id, MAX(home_team) AS home_team, MAX(away_team) AS away_team,
               MAX(payload->>'league') AS league, MIN(created_at) AS kickoff
        FROM alerts
        WHERE match_id = ANY(:ids) AND home_team IS NOT NULL AND away_team IS NOT NULL
        GROUP BY match_id
        """
    ),
)

MATCH_FIELDS = ("home_team", "away_team", "league", "kickoff")

# Everything the bot put in front of people, for the visitor timeline. An
# alert's post time is its first channel's: the paid send stamps
# `delivered_at`, the free channel `telegram_free_sent_at`; X and Discord
# leave only an id, so they ride along as channels.
POST_SOURCES = (
    text(
        """
        SELECT LEAST(
                   CASE WHEN delivery_status = 'sent' THEN delivered_at END,
                   telegram_free_sent_at
               ) AS at,
               'alert' AS kind, 'a' || id AS ref, strategy_key, home_team, away_team,
               telegram_message_id IS NOT NULL AS paid,
               telegram_free_message_id IS NOT NULL AS free,
               twitter_tweet_id IS NOT NULL AS x,
               discord_message_id IS NOT NULL AS discord_paid,
               discord_free_message_id IS NOT NULL AS discord_free
        FROM alerts
        WHERE (delivery_status = 'sent' AND delivered_at >= :since AND delivered_at < :until)
           OR (telegram_free_sent_at >= :since AND telegram_free_sent_at < :until)
        """
    ),
    text(
        """
        SELECT posted_at AS at, 'recap' AS kind
        FROM weekly_recaps
        WHERE posted_at >= :since AND posted_at < :until
        """
    ),
    text(
        """
        SELECT posted_at AS at, 'parlay' AS kind
        FROM parlay_slips
        WHERE posted_at >= :since AND posted_at < :until
        """
    ),
)

POST_CHANNELS = (
    ("free", "Telegram free"),
    ("discord_free", "Discord free"),
    ("x", "X"),
    ("paid", "Telegram paid"),
    ("discord_paid", "Discord paid"),
)


def list_posts(dsn: str, *, since: datetime, until: datetime) -> list[dict[str, Any]]:
    """Alert, recap and parlay posts in [since, until), oldest first.

    Rows come back as ``{at, kind, ref, strategy_key, home_team, away_team,
    channels}``; ``ref`` is the ``p`` tag the post's links carry (alerts only:
    recaps and parlays name the site without a link). The recap and parlay rows
    have no teams or strategy. A source
    whose table is missing is skipped, so the timeline still shows the rest.
    """
    out: list[dict[str, Any]] = []
    eng = sync_engine(dsn)
    for query in POST_SOURCES:
        try:
            with eng.connect() as conn:
                rows = conn.execute(query, {"since": since, "until": until}).mappings().all()
        except Exception:
            log.debug("timeline post source failed", exc_info=True)
            continue
        for row in rows:
            if row["at"] is None:
                continue
            out.append(
                {
                    "at": row["at"],
                    "kind": row["kind"],
                    "ref": row.get("ref"),
                    "strategy_key": row.get("strategy_key"),
                    "home_team": row.get("home_team"),
                    "away_team": row.get("away_team"),
                    "channels": [name for col, name in POST_CHANNELS if row.get(col)],
                }
            )
    out.sort(key=lambda post: post["at"])
    return out


def _iso(value: Any) -> str | None:
    if value is None or value == "":
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def match_names(conn: Any, ids: list[str]) -> dict[str, dict[str, Any]]:
    """``{match_id: {match_id, home_team, away_team, league, kickoff}}`` for the
    ids any source knows; each field comes from the best source that has it.
    ``kickoff`` is an ISO string."""
    out: dict[str, dict[str, Any]] = {}
    if not ids:
        return out
    for query in MATCH_NAME_SOURCES:
        for row in conn.execute(query, {"ids": ids}).mappings():
            mid = str(row["match_id"])
            found = out.setdefault(mid, {"match_id": mid, **dict.fromkeys(MATCH_FIELDS)})
            for field in MATCH_FIELDS:
                value = row[field] if field != "kickoff" else _iso(row[field])
                if found[field] is None and value:
                    found[field] = value
    return out


def record_page_load(
    dsn: str,
    *,
    ip_masked: str | None,
    country: str | None,
    user_agent: str | None,
    referrer: str | None,
    landing_path: str | None,
    via: str | None = None,
    post_ref: str | None = None,
) -> None:
    """Log one HTML page load; repeat loads inside the gap extend the same row.

    `via` and `post_ref` are the link's tags (which channel, which post); the
    first ones a visit lands with are kept.
    """
    params = {
        "ip_masked": ip_masked,
        "country": country or None,
        "user_agent": user_agent or None,
        "referrer": referrer,
        "landing_path": landing_path,
        "via": via or None,
        "post_ref": post_ref or None,
        "gap_seconds": VISIT_GAP_SECONDS,
    }
    eng = sync_engine(dsn)
    with eng.begin() as conn:
        found = conn.execute(FIND_ANON_PAGE_LOAD, params).scalar()
        if found is not None:
            conn.execute(TOUCH_PAGE_LOAD, {**params, "id": found})
            return
        conn.execute(INSERT_PAGE_LOAD, params)
        conn.execute(PRUNE_OLD, {"retention_days": RETENTION_DAYS})


def record_heartbeat(
    dsn: str,
    visitor_id: str,
    *,
    ip_masked: str | None,
    country: str | None,
    user_agent: str | None,
    referrer: str | None,
    match_id: str | None,
) -> None:
    """Extend this visitor's open visit, adopting their anonymous page loads.

    The visitor's own open visit wins; failing that, the newest anonymous page
    load from the same masked IP and user agent becomes their visit. Any other
    matching anonymous rows are merged in and deleted, so a refresh doesn't
    leave a "no JS" ghost behind.
    """
    if not visitor_id:
        return
    params = {
        "visitor_id": visitor_id,
        "ip_masked": ip_masked,
        "country": country or None,
        "user_agent": user_agent or None,
        "referrer": referrer,
        "match_id": match_id or None,
        "max_matches": MAX_MATCHES_PER_VISIT,
        "gap_seconds": VISIT_GAP_SECONDS,
        "via": None,
        "post_ref": None,
    }
    eng = sync_engine(dsn)
    with eng.begin() as conn:
        rows = conn.execute(FIND_FOR_HEARTBEAT, params).mappings().all()
        if not rows:
            conn.execute(INSERT_HEARTBEAT, params)
            conn.execute(PRUNE_OLD, {"retention_days": RETENTION_DAYS})
            return
        keep, absorbed = rows[0], [r for r in rows[1:] if r["visitor_id"] is None]
        # The kept row's own values win; absorbed page loads only fill gaps.
        donors = [keep, *absorbed]
        conn.execute(
            TOUCH_HEARTBEAT,
            {
                **params,
                "id": keep["id"],
                "first_seen": min(r["first_seen"] for r in donors),
                "absorbed_loads": sum(int(r["page_loads"]) for r in absorbed),
                "referrer": next((r["referrer"] for r in donors if r["referrer"]), referrer),
                "landing_path": next(
                    (r["landing_path"] for r in donors if r["landing_path"]), None
                ),
                "via": next((r["via"] for r in donors if r.get("via")), None),
                "post_ref": next((r["post_ref"] for r in donors if r.get("post_ref")), None),
            },
        )
        if absorbed:
            conn.execute(DELETE_IDS, {"ids": [int(r["id"]) for r in absorbed]})


def record_telegram_click(dsn: str, visitor_id: str, kind: str) -> None:
    """Flag the visitor's latest visit; `kind` is telegram_free or telegram_paid."""
    query = MARK_TELEGRAM.get(kind)
    if not visitor_id or query is None:
        return
    eng = sync_engine(dsn)
    with eng.begin() as conn:
        conn.execute(query, {"visitor_id": visitor_id})


def record_watchlist_event(dsn: str, visitor_id: str, event: str) -> None:
    """Add one watchlist event (how they got in, or what they opened inside)
    to the visitor's latest visit; repeats are kept once."""
    if not visitor_id or not event:
        return
    eng = sync_engine(dsn)
    with eng.begin() as conn:
        conn.execute(
            MARK_WATCHLIST,
            {"visitor_id": visitor_id, "event": event, "max_events": MAX_WATCHLIST_EVENTS},
        )


def list_visits(
    dsn: str, *, since: datetime, until: datetime, limit: int = 5000
) -> list[dict[str, Any]]:
    """Visits overlapping [since, until), newest first, with per-visitor totals.

    ``first_ever`` and ``visit_count`` look across the whole retained log, not
    just the window, so "returning" means returning within the last 30 days.
    Viewed matches come back as ``{match_id, home_team, away_team, league,
    kickoff}`` dicts; fields no source knows are None.
    """
    eng = sync_engine(dsn)
    with eng.connect() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                SELECT_VISITS, {"since": since, "until": until, "limit": limit}
            ).mappings()
        ]
        ids = sorted({m for r in rows for m in (r.get("matches_viewed") or [])})
        names = match_names(conn, ids)
    for row in rows:
        row["matches_viewed"] = [
            names.get(m) or {"match_id": m, **dict.fromkeys(MATCH_FIELDS)}
            for m in (row.get("matches_viewed") or [])
        ]
    return rows
