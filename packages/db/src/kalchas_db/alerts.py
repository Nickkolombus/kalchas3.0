"""Alert outbox SQL helpers (asyncpg)."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

import asyncpg
from sqlalchemy import text

from kalchas_db.sync import delivery_status_for, sync_engine

# Result state for stats and the admin log. A counter-scored alert is stored
# as 'Expired' (that is what the Telegram reply keys on) but it is a void, not
# a miss: the other side scored first, so it never had a fair chance to land.
# Reading it through `detail.kind` covers every alert settled so far as well.
RESULT_STATE = "CASE WHEN o.detail->>'kind' = 'counter_scored' THEN 'Void' ELSE o.state END"

INSERT_PENDING = """
INSERT INTO alerts (
    match_id, strategy_slot, strategy_key, team, value, minute, score,
    home_team, away_team, payload, delivery_status
) VALUES (
    $1, $2, $3, $4, $5, $6, $7, $8, $9, $10::jsonb, $11
)
RETURNING id
"""

CLAIM_BATCH = """
UPDATE alerts
SET delivery_status = 'reserved', reserved_at = NOW()
WHERE id IN (
    SELECT id FROM alerts
    WHERE delivery_status = 'pending'
    ORDER BY created_at
    LIMIT $1
    FOR UPDATE SKIP LOCKED
)
RETURNING id, match_id, strategy_slot, strategy_key, team, value, minute,
          score, home_team, away_team, payload
"""

MARK_SENT = """
UPDATE alerts
SET delivery_status = 'sent',
    delivered_at = NOW(),
    error = NULL,
    telegram_message_id = COALESCE($2, telegram_message_id)
WHERE id = $1
"""

MARK_FAILED = """
UPDATE alerts
SET delivery_status = 'failed', error = $2
WHERE id = $1
"""

LIST_RECENT = text(
    """
    SELECT a.id, a.match_id, a.strategy_slot, a.strategy_key, a.team, a.value,
           a.minute, a.score, a.home_team, a.away_team, a.payload,
           a.delivery_status, a.created_at,
           o.state AS outcome_state, o.detail AS outcome_detail,
           o.evaluated_at AS outcome_at
    FROM alerts a
    LEFT JOIN alert_outcomes o ON o.alert_id = a.id
    WHERE a.delivery_status IS DISTINCT FROM 'silent'
    ORDER BY a.created_at DESC
    LIMIT :limit
    """
)

LIST_OPEN_FOR_MATCH = text(
    """
    SELECT a.id, a.match_id, a.strategy_slot, a.strategy_key, a.team, a.value,
           a.minute, a.score, a.home_team, a.away_team, a.payload, a.created_at
    FROM alerts a
    LEFT JOIN alert_outcomes o ON o.alert_id = a.id
    WHERE a.match_id = :match_id AND o.alert_id IS NULL
    ORDER BY a.created_at
    """
)

UPSERT_OUTCOME = text(
    """
    INSERT INTO alert_outcomes (alert_id, state, decision, detail, evaluated_at)
    VALUES (:alert_id, :state, :decision, CAST(:detail AS jsonb), NOW())
    ON CONFLICT (alert_id) DO NOTHING
    """
)

CLAIM_OUTCOME_BATCH = """
UPDATE alert_outcomes o
SET telegram_delivery_status = 'reserved'
FROM alerts a
WHERE o.alert_id = a.id
  AND o.alert_id IN (
    SELECT o2.alert_id
    FROM alert_outcomes o2
    INNER JOIN alerts a2 ON a2.id = o2.alert_id
    WHERE o2.telegram_delivery_status = 'pending'
      AND a2.telegram_message_id IS NOT NULL
    ORDER BY o2.evaluated_at
    LIMIT $1
    FOR UPDATE OF o2 SKIP LOCKED
  )
RETURNING o.alert_id, o.state, o.decision, o.detail, o.evaluated_at, a.match_id,
          a.strategy_key, a.team, a.home_team, a.away_team, a.value, a.payload,
          a.telegram_message_id, a.telegram_free_message_id, a.minute, a.score,
          a.discord_message_id, a.discord_free_message_id, a.twitter_tweet_id
"""

SKIP_UNREPLIABLE_OUTCOMES = """
UPDATE alert_outcomes o
SET telegram_delivery_status = 'skipped'
FROM alerts a
WHERE o.alert_id = a.id
  AND o.telegram_delivery_status = 'pending'
  AND (
    a.delivery_status IN ('failed', 'silent')
    OR (a.delivery_status = 'sent' AND a.telegram_message_id IS NULL)
  )
"""

MARK_OUTCOME_SENT = """
UPDATE alert_outcomes
SET telegram_delivery_status = 'sent'
WHERE alert_id = $1
"""

MARK_OUTCOME_FAILED = """
UPDATE alert_outcomes
SET telegram_delivery_status = 'failed'
WHERE alert_id = $1
"""

MARK_FREE_SENT = """
UPDATE alerts
SET telegram_free_message_id = $2,
    telegram_free_sent_at = NOW()
WHERE id = $1
"""

ATTACH_FREE_MESSAGE = """
UPDATE alerts
SET telegram_free_message_id = $2
WHERE id = $1
"""

MARK_DISCORD_SENT = """
UPDATE alerts
SET discord_message_id = $2
WHERE id = $1
"""

MARK_DISCORD_FREE_SENT = """
UPDATE alerts
SET discord_free_message_id = $2
WHERE id = $1
"""

MARK_TWITTER_SENT = """
UPDATE alerts
SET twitter_tweet_id = $2
WHERE id = $1
"""

FIND_TWEET_ID = """
SELECT twitter_tweet_id
FROM alerts
WHERE twitter_tweet_id IS NOT NULL
  AND (
    id = ANY($1::bigint[])
    OR telegram_free_message_id IN (
        SELECT telegram_free_message_id FROM alerts
        WHERE id = ANY($1::bigint[]) AND telegram_free_message_id IS NOT NULL
    )
  )
ORDER BY id
LIMIT 1
"""

SENT_SAME_MINUTE = """
SELECT id, match_id, strategy_slot, strategy_key, team, value, minute,
       score, home_team, away_team, payload,
       telegram_message_id, telegram_free_message_id,
       discord_message_id, discord_free_message_id, twitter_tweet_id
FROM alerts
WHERE match_id = $1
  AND minute = $2
  AND delivery_status = 'sent'
  AND telegram_message_id IS NOT NULL
ORDER BY id
"""

MESSAGE_ALERT_STATES = """
SELECT a.id, o.state
FROM alerts a
LEFT JOIN alert_outcomes o ON o.alert_id = a.id
WHERE a.telegram_message_id = $1
"""

RELEASE_OUTCOME = """
UPDATE alert_outcomes
SET telegram_delivery_status = 'pending'
WHERE alert_id = $1
"""


async def insert_pending(conn: asyncpg.Connection, alert: dict[str, Any]) -> int:
    row = await conn.fetchrow(
        INSERT_PENDING,
        alert.get("match_id"),
        int(alert["strategy_slot"]),
        alert.get("strategy") or alert.get("strategy_key"),
        alert.get("team"),
        float(alert["value"]),
        int(alert["minute"]),
        alert.get("score"),
        alert.get("home"),
        alert.get("away"),
        json.dumps(alert),
        delivery_status_for(alert),
    )
    if row is None:
        raise RuntimeError("INSERT INTO alerts returned no row")
    return int(row["id"])


async def claim_pending(conn: asyncpg.Connection, limit: int = 20) -> list[asyncpg.Record]:
    async with conn.transaction():
        return await conn.fetch(CLAIM_BATCH, limit)


async def mark_sent(
    conn: asyncpg.Connection,
    alert_id: int,
    telegram_message_id: int | None = None,
) -> None:
    await conn.execute(MARK_SENT, alert_id, telegram_message_id)


async def claim_pending_outcomes(conn: asyncpg.Connection, limit: int = 20) -> list[asyncpg.Record]:
    async with conn.transaction():
        await conn.execute(SKIP_UNREPLIABLE_OUTCOMES)
        return await conn.fetch(CLAIM_OUTCOME_BATCH, limit)


async def mark_outcome_sent(conn: asyncpg.Connection, alert_id: int) -> None:
    await conn.execute(MARK_OUTCOME_SENT, alert_id)


async def mark_outcome_failed(conn: asyncpg.Connection, alert_id: int) -> None:
    await conn.execute(MARK_OUTCOME_FAILED, alert_id)


async def mark_failed(conn: asyncpg.Connection, alert_id: int, error: str) -> None:
    await conn.execute(MARK_FAILED, alert_id, error[:2000])


async def mark_free_sent(
    conn: asyncpg.Connection,
    alert_id: int,
    telegram_free_message_id: int | None,
) -> None:
    await conn.execute(MARK_FREE_SENT, alert_id, telegram_free_message_id)


async def attach_free_message(
    conn: asyncpg.Connection,
    alert_id: int,
    telegram_free_message_id: int,
) -> None:
    """Share an existing free post. Does not move the hourly free clock."""
    await conn.execute(ATTACH_FREE_MESSAGE, alert_id, telegram_free_message_id)


async def mark_discord_sent(
    conn: asyncpg.Connection,
    alert_id: int,
    discord_message_id: int,
) -> None:
    await conn.execute(MARK_DISCORD_SENT, alert_id, discord_message_id)


async def mark_discord_free_sent(
    conn: asyncpg.Connection,
    alert_id: int,
    discord_free_message_id: int,
) -> None:
    """Also used to share an existing Discord free post with a sibling alert."""
    await conn.execute(MARK_DISCORD_FREE_SENT, alert_id, discord_free_message_id)


async def mark_twitter_sent(
    conn: asyncpg.Connection,
    alert_id: int,
    twitter_tweet_id: str,
) -> None:
    """Also used to share an existing alert tweet with a sibling alert."""
    await conn.execute(MARK_TWITTER_SENT, alert_id, twitter_tweet_id)


async def find_tweet_id(conn: asyncpg.Connection, alert_ids: list[int]) -> str | None:
    """The alert tweet for these alerts, or for any alert sharing their free post."""
    value = await conn.fetchval(FIND_TWEET_ID, [int(alert_id) for alert_id in alert_ids])
    return str(value) if value else None


async def sent_same_minute(
    conn: asyncpg.Connection,
    match_id: str,
    minute: int,
) -> list[asyncpg.Record]:
    return await conn.fetch(SENT_SAME_MINUTE, str(match_id), int(minute))


async def message_alert_states(
    conn: asyncpg.Connection,
    telegram_message_id: int,
) -> list[asyncpg.Record]:
    return await conn.fetch(MESSAGE_ALERT_STATES, int(telegram_message_id))


async def release_outcome(conn: asyncpg.Connection, alert_id: int) -> None:
    await conn.execute(RELEASE_OUTCOME, alert_id)


def list_recent_alerts_sync(dsn: str, limit: int = 20) -> list[dict[str, Any]]:
    eng = sync_engine(dsn)
    with eng.connect() as conn:
        rows = conn.execute(LIST_RECENT, {"limit": int(limit)}).mappings().all()
    return [dict(row) for row in rows]


LIST_STRATEGY_ALERTS_FOR_MATCHES = text(
    """
    SELECT id, match_id, team, value, minute, score, payload, created_at
    FROM alerts
    WHERE strategy_key = :strategy_key AND match_id = ANY(:match_ids)
    ORDER BY created_at
    """
)


def list_strategy_alerts_for_matches_sync(
    dsn: str, strategy_key: str, match_ids: list[str]
) -> list[dict[str, Any]]:
    """One strategy's alerts on these matches, oldest first (board tags)."""
    if not match_ids:
        return []
    eng = sync_engine(dsn)
    with eng.connect() as conn:
        rows = (
            conn.execute(
                LIST_STRATEGY_ALERTS_FOR_MATCHES,
                {"strategy_key": strategy_key, "match_ids": list(match_ids)},
            )
            .mappings()
            .all()
        )
    return [dict(row) for row in rows]


LIST_RECENT_FOR_COOLDOWN = text(
    """
    SELECT match_id, strategy_slot, team, value, minute,
           payload->>'status_short' AS status_short, created_at
    FROM alerts
    WHERE created_at >= NOW() - make_interval(hours => :hours)
    ORDER BY created_at
    """
)


def list_recent_alerts_for_cooldown_sync(dsn: str, hours: int = 3) -> list[dict[str, Any]]:
    """Alerts fired in the last `hours`, oldest first, to rebuild the scanner's
    cooldown memory after a restart."""
    eng = sync_engine(dsn)
    with eng.connect() as conn:
        rows = conn.execute(LIST_RECENT_FOR_COOLDOWN, {"hours": int(hours)}).mappings().all()
    return [dict(row) for row in rows]


def list_open_alerts_for_match_sync(dsn: str, match_id: str) -> list[dict[str, Any]]:
    eng = sync_engine(dsn)
    with eng.connect() as conn:
        rows = conn.execute(LIST_OPEN_FOR_MATCH, {"match_id": match_id}).mappings().all()
    return [dict(row) for row in rows]


def insert_alert_outcome_sync(
    dsn: str,
    *,
    alert_id: int,
    state: str,
    decision: str,
    detail: dict[str, Any],
) -> None:
    """Write-once settle row. Later rule edits do not overwrite history."""
    eng = sync_engine(dsn)
    with eng.begin() as conn:
        conn.execute(
            UPSERT_OUTCOME,
            {
                "alert_id": int(alert_id),
                "state": state,
                "decision": decision,
                "detail": json.dumps(detail),
            },
        )


def _results_filter(
    *,
    since: datetime,
    until: datetime,
    strategies: list[str] | None,
    state: str | None,
    team: str | None,
    league: str | None,
) -> tuple[str, dict[str, Any]]:
    """WHERE clause and params shared by the results list and its summaries."""
    where = ["a.created_at >= :since", "a.created_at < :until"]
    params: dict[str, Any] = {"since": since, "until": until}
    if strategies:
        where.append("a.strategy_key IN :strategies")
        params["strategies"] = list(strategies)
    if state == "Monitoring":
        where.append("o.state IS NULL")
    elif state:
        where.append(f"{RESULT_STATE} = :state")
        params["state"] = state
    if team:
        where.append("a.team = :team")
        params["team"] = team
    if league:
        where.append("COALESCE(a.payload->>'league', '') ILIKE :league")
        params["league"] = f"%{league.strip()}%"
    return " AND ".join(where), params


def list_alert_results_sync(
    dsn: str,
    *,
    since: datetime,
    until: datetime,
    strategies: list[str] | None = None,
    state: str | None = None,
    team: str | None = None,
    league: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Filter alert history. `state` is Confirmed / Expired / Void / Monitoring."""
    from sqlalchemy import bindparam

    clause, params = _results_filter(
        since=since,
        until=until,
        strategies=strategies,
        state=state,
        team=team,
        league=league,
    )
    params.update({"limit": int(limit), "offset": int(offset)})
    list_sql = text(
        f"""
        SELECT a.id, a.match_id, a.strategy_slot, a.strategy_key, a.team, a.value,
               a.minute, a.score, a.home_team, a.away_team, a.created_at,
               a.payload, {RESULT_STATE} AS state, o.decision, o.detail, o.evaluated_at,
               (m.match_id IS NOT NULL) AS live,
               ob.primary_variant AS over_primary, ob.bets AS over_bets
        FROM alerts a
        LEFT JOIN alert_outcomes o ON o.alert_id = a.id
        LEFT JOIN matches m ON m.match_id = a.match_id
        LEFT JOIN alert_over_bets ob ON ob.alert_id = a.id
        WHERE {clause}
        ORDER BY a.created_at DESC
        LIMIT :limit OFFSET :offset
        """  # noqa: S608
    )
    summary_sql = text(
        f"""
        SELECT
            count(*)::int AS total,
            count(*) FILTER (WHERE {RESULT_STATE} = 'Confirmed')::int AS confirmed,
            count(*) FILTER (WHERE {RESULT_STATE} = 'Expired')::int AS expired,
            count(*) FILTER (WHERE {RESULT_STATE} = 'Void')::int AS void,
            count(*) FILTER (WHERE o.state IS NULL)::int AS monitoring
        FROM alerts a
        LEFT JOIN alert_outcomes o ON o.alert_id = a.id
        WHERE {clause}
        """  # noqa: S608
    )
    if strategies:
        list_sql = list_sql.bindparams(bindparam("strategies", expanding=True))
        summary_sql = summary_sql.bindparams(bindparam("strategies", expanding=True))

    summary_params = {k: v for k, v in params.items() if k not in {"limit", "offset"}}
    eng = sync_engine(dsn)
    with eng.connect() as conn:
        rows = conn.execute(list_sql, params).mappings().all()
        summary = dict(conn.execute(summary_sql, summary_params).mappings().one())
    return [dict(row) for row in rows], {
        "total": int(summary.get("total") or 0),
        "confirmed": int(summary.get("confirmed") or 0),
        "expired": int(summary.get("expired") or 0),
        "void": int(summary.get("void") or 0),
        "monitoring": int(summary.get("monitoring") or 0),
    }


ALERT_RECORD_BY_LEAGUE = text(
    f"""
    SELECT COALESCE(a.payload->>'country', '') AS country,
           COALESCE(a.payload->>'league', '') AS league,
           count(*) FILTER (WHERE {RESULT_STATE} = 'Confirmed')::int AS confirmed,
           count(*) FILTER (WHERE {RESULT_STATE} IN ('Confirmed', 'Expired'))::int AS settled
    FROM alerts a
    JOIN alert_outcomes o ON o.alert_id = a.id
    WHERE a.created_at >= :since
    GROUP BY 1, 2
    """  # noqa: S608
)


def alert_record_by_league_sync(dsn: str, *, since: datetime) -> list[dict[str, Any]]:
    """Settled alerts per (country, league) since `since`: how often ours landed.

    Keyed on the provider's names as the scanner stored them in the payload,
    the same names the pre-match fixture feed uses.
    """
    eng = sync_engine(dsn)
    with eng.connect() as conn:
        rows = conn.execute(ALERT_RECORD_BY_LEAGUE, {"since": since}).mappings().all()
    return [dict(row) for row in rows]


LEAGUE_RATING_ROWS = text(
    f"""
    SELECT COALESCE(a.payload->>'country', '') AS country,
           COALESCE(a.payload->>'league', '') AS league,
           a.match_id,
           count(*) FILTER (WHERE {RESULT_STATE} = 'Confirmed')::int AS landed,
           count(*) FILTER (WHERE {RESULT_STATE} IN ('Confirmed', 'Expired'))::int AS settled
    FROM alerts a
    JOIN alert_outcomes o ON o.alert_id = a.id
    WHERE a.created_at >= :since
      AND a.delivery_status IS DISTINCT FROM 'silent'
    GROUP BY 1, 2, 3
    """  # noqa: S608
)


def league_rating_rows_sync(dsn: str, *, since: datetime) -> list[dict[str, Any]]:
    """Sent alerts since `since`, landed and settled per (country, league, match):
    the input of `kalchas_core.league_rating.build_ratings`. Voids are left out
    of both counts; silent alerts were never shown, so they don't count."""
    eng = sync_engine(dsn)
    with eng.connect() as conn:
        rows = conn.execute(LEAGUE_RATING_ROWS, {"since": since}).mappings().all()
    return [dict(row) for row in rows]
