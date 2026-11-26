"""PI1 (slot 6) and Comeback ↺ (slot 8), plus the settings they need.

New columns, usable by every strategy:

* ``strategy_rules.market``: what an alert settles on. ``goal`` (every
  existing row) keeps the goal window rules; ``avoid_defeat`` settles at full
  time and lands when the alerted team draws or wins.
* ``strategy_rules.post_alerts``: FALSE records the alert (results, board)
  without sending it to Telegram, Discord or X. TRUE for every existing row.
* ``strategy_conditions.right_offset``: added after the multiplier on a
  metric right side, for rows like "opponent SOT + 2". 0 for every existing
  row, so no saved condition changes meaning.

Slot 6 was Omega's (retired 2026-10-31); its rule, threshold and conditions are
rewritten for PI1, which starts with alerts off. Slot 8 is new: Comeback, with
the user's BFbot "Away to comeback (LAY HOME)" filters as its conditions, and
its alerts kept off the channels. Old Omega alerts keep their own strategy key.

Revision ID: 0043_pi1_comeback
Revises: 0042_urg_form_bar_gate
Create Date: 2026-11-27
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0043_pi1_comeback"
down_revision: str | None = "0042_urg_form_bar_gate"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PI1_SLOT = 6
COMEBACK_SLOT = 8

# (left_scope, left_metric, operator, right_kind, right_scope, right_metric,
#  right_value, multiplier, right_offset): BFbot's rule, the favourite being
# the triggering team and the leader the opponent.
COMEBACK_CONDITIONS: tuple[tuple[str, str, str, str, str, str, float, float, float], ...] = (
    ("triggering", "shots_on_target", ">=", "value", "opponent", "shots_on_target", 4, 1, 0),
    ("triggering", "shots_on_target", ">=", "metric", "opponent", "shots_on_target", 0, 1, 2),
    ("triggering", "dangerous_attacks", ">", "metric", "opponent", "dangerous_attacks", 0, 1, 0),
    ("triggering", "possession", ">=", "value", "opponent", "possession", 62, 1, 0),
    ("triggering", "pi1", ">=", "value", "opponent", "pi1", 68, 1, 0),
    ("triggering", "pi1", ">", "metric", "opponent", "pi1", 0, 1, 30),
    ("opponent", "live_odds", "<=", "value", "opponent", "live_odds", 2.4, 1, 0),
)


def _rule_row(conn, slot: int):  # type: ignore[no-untyped-def]
    row = (
        conn.execute(
            text("SELECT * FROM strategy_rules WHERE strategy_slot = :slot"), {"slot": slot}
        )
        .mappings()
        .first()
    )
    return dict(row) if row else None


def upgrade() -> None:
    from kalchas_db.settings import _slot_conditions, record_config_change

    op.execute(
        """
        ALTER TABLE strategy_rules
            ADD COLUMN IF NOT EXISTS market TEXT NOT NULL DEFAULT 'goal',
            ADD COLUMN IF NOT EXISTS post_alerts BOOLEAN NOT NULL DEFAULT TRUE;
        ALTER TABLE strategy_conditions
            ADD COLUMN IF NOT EXISTS right_offset DOUBLE PRECISION NOT NULL DEFAULT 0;
        """
    )
    conn = op.get_bind()

    # --- PI1 in slot 6 (was Omega) -------------------------------------
    before = _rule_row(conn, PI1_SLOT)
    conn.execute(
        text(
            """
            INSERT INTO strategy_rules (
                strategy_slot, strategy_name, success_window_minutes,
                expiration_buffer_minutes, infinite_ttl, team_specific, enabled,
                cooldown_minutes, cooldown_bypass_delta, expire_at_half_end,
                max_fire_minute, max_fire_minute_1h, once_per_half, market, post_alerts
            ) VALUES (
                :slot, 'PI1', 15, 2, FALSE, TRUE, FALSE,
                10, NULL, FALSE, NULL, NULL, FALSE, 'goal', TRUE
            )
            ON CONFLICT (strategy_slot) DO UPDATE SET
                strategy_name = EXCLUDED.strategy_name,
                success_window_minutes = EXCLUDED.success_window_minutes,
                expiration_buffer_minutes = EXCLUDED.expiration_buffer_minutes,
                infinite_ttl = EXCLUDED.infinite_ttl,
                team_specific = EXCLUDED.team_specific,
                enabled = EXCLUDED.enabled,
                cooldown_minutes = EXCLUDED.cooldown_minutes,
                cooldown_bypass_delta = EXCLUDED.cooldown_bypass_delta,
                expire_at_half_end = EXCLUDED.expire_at_half_end,
                max_fire_minute = EXCLUDED.max_fire_minute,
                max_fire_minute_1h = EXCLUDED.max_fire_minute_1h,
                once_per_half = EXCLUDED.once_per_half,
                market = EXCLUDED.market,
                post_alerts = EXCLUDED.post_alerts,
                updated_at = NOW()
            """
        ),
        {"slot": PI1_SLOT},
    )
    record_config_change(
        conn,
        kind="rule",
        slot=PI1_SLOT,
        strategy_key="pi1",
        before=before,
        after=_rule_row(conn, PI1_SLOT),
    )
    cond_before = _slot_conditions(conn, PI1_SLOT)
    conn.execute(
        text("DELETE FROM strategy_conditions WHERE strategy_slot = :slot"), {"slot": PI1_SLOT}
    )
    record_config_change(
        conn, kind="conditions", slot=PI1_SLOT, strategy_key="pi1", before=cond_before, after=[]
    )

    # --- Comeback in slot 8 ---------------------------------------------
    before = _rule_row(conn, COMEBACK_SLOT)
    conn.execute(
        text(
            """
            INSERT INTO strategy_rules (
                strategy_slot, strategy_name, success_window_minutes,
                expiration_buffer_minutes, infinite_ttl, team_specific, enabled,
                cooldown_minutes, cooldown_bypass_delta, expire_at_half_end,
                max_fire_minute, max_fire_minute_1h, once_per_half, market, post_alerts
            ) VALUES (
                :slot, 'Comeback', 999, 0, TRUE, TRUE, TRUE,
                90, NULL, FALSE, NULL, NULL, FALSE, 'avoid_defeat', FALSE
            )
            ON CONFLICT (strategy_slot) DO NOTHING
            """
        ),
        {"slot": COMEBACK_SLOT},
    )
    record_config_change(
        conn,
        kind="rule",
        slot=COMEBACK_SLOT,
        strategy_key="comeback",
        before=before,
        after=_rule_row(conn, COMEBACK_SLOT),
    )
    cond_before = _slot_conditions(conn, COMEBACK_SLOT)
    if not cond_before:
        for index, row in enumerate(COMEBACK_CONDITIONS):
            conn.execute(
                text(
                    """
                    INSERT INTO strategy_conditions (
                        strategy_slot, enabled, left_scope, left_metric, operator,
                        right_kind, right_scope, right_metric, right_value, multiplier,
                        right_offset, sort_order
                    ) VALUES (
                        :slot, TRUE, :ls, :lm, :op, :rk, :rs, :rm, :rv, :mult, :off, :sort
                    )
                    """
                ),
                {
                    "slot": COMEBACK_SLOT,
                    "ls": row[0],
                    "lm": row[1],
                    "op": row[2],
                    "rk": row[3],
                    "rs": row[4],
                    "rm": row[5],
                    "rv": row[6],
                    "mult": row[7],
                    "off": row[8],
                    "sort": index,
                },
            )
        record_config_change(
            conn,
            kind="conditions",
            slot=COMEBACK_SLOT,
            strategy_key="comeback",
            before=[],
            after=_slot_conditions(conn, COMEBACK_SLOT),
        )

    # --- Thresholds -----------------------------------------------------
    for slot, key, value in ((PI1_SLOT, "pi1", 68.0), (COMEBACK_SLOT, "comeback", 0.0)):
        old = conn.execute(
            text("SELECT threshold FROM strategy_thresholds WHERE strategy_slot = :slot"),
            {"slot": slot},
        ).first()
        if slot == COMEBACK_SLOT and old is not None:
            continue
        conn.execute(
            text(
                """
                INSERT INTO strategy_thresholds (strategy_slot, threshold, updated_at)
                VALUES (:slot, :value, NOW())
                ON CONFLICT (strategy_slot) DO UPDATE SET
                    threshold = EXCLUDED.threshold, updated_at = NOW()
                """
            ),
            {"slot": slot, "value": value},
        )
        record_config_change(
            conn,
            kind="threshold",
            slot=slot,
            strategy_key=key,
            before=None if old is None else {"threshold": float(old[0])},
            after={"threshold": value},
        )


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM strategy_conditions WHERE strategy_slot = 8;
        DELETE FROM strategy_thresholds WHERE strategy_slot = 8;
        DELETE FROM strategy_rules WHERE strategy_slot = 8;
        ALTER TABLE strategy_conditions DROP COLUMN IF EXISTS right_offset;
        ALTER TABLE strategy_rules DROP COLUMN IF EXISTS post_alerts;
        ALTER TABLE strategy_rules DROP COLUMN IF EXISTS market;
        """
    )
