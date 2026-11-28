"""1H goal (slot 9) and a per-strategy switch for the BFbot tips feed.

* ``strategy_rules.send_tips``: FALSE keeps a strategy's alerts out of
  ``/tips.csv``. TRUE for every existing row except Comeback (slot 8): the feed
  turns every alert into "back Over goals so far + 0.5", which is not
  Comeback's bet (a lay of the leader).
* Slot 9 was "Team Form", a leftover row that never fired. It becomes 1H goal:
  the board's "1H goal" chance as a strategy. Fire threshold 80 (%), no later
  than 10' in the first half, any goal before half-time lands it. It starts
  enabled so results build up, but posts nothing to the channels and sends
  nothing to BFbot until those switches are turned on in the admin.

Revision ID: 0046_fh_goal_send_tips
Revises: 0045_comeback_terms
Create Date: 2026-11-29
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0046_fh_goal_send_tips"
down_revision: str | None = "0045_comeback_terms"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COMEBACK_SLOT = 8
FH_SLOT = 9
FH_KEY = "fh_goal"
FH_THRESHOLD = 80.0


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
    from kalchas_db.settings import record_config_change

    op.execute(
        "ALTER TABLE strategy_rules "
        "ADD COLUMN IF NOT EXISTS send_tips BOOLEAN NOT NULL DEFAULT TRUE;"
    )
    conn = op.get_bind()

    before = _rule_row(conn, COMEBACK_SLOT)
    if before is not None:
        conn.execute(
            text(
                "UPDATE strategy_rules SET send_tips = FALSE, updated_at = NOW() "
                "WHERE strategy_slot = :slot"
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

    before = _rule_row(conn, FH_SLOT)
    conn.execute(
        text(
            """
            INSERT INTO strategy_rules (
                strategy_slot, strategy_name, success_window_minutes,
                expiration_buffer_minutes, infinite_ttl, team_specific, enabled,
                cooldown_minutes, cooldown_bypass_delta, expire_at_half_end,
                max_fire_minute, max_fire_minute_1h, once_per_half, market,
                post_alerts, send_tips
            ) VALUES (
                :slot, '1H goal', 45, 0, FALSE, FALSE, TRUE,
                90, NULL, TRUE, NULL, 10, FALSE, 'goal', FALSE, FALSE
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
                send_tips = EXCLUDED.send_tips,
                updated_at = NOW()
            """
        ),
        {"slot": FH_SLOT},
    )
    record_config_change(
        conn,
        kind="rule",
        slot=FH_SLOT,
        strategy_key=FH_KEY,
        before=before,
        after=_rule_row(conn, FH_SLOT),
    )

    old = conn.execute(
        text("SELECT threshold FROM strategy_thresholds WHERE strategy_slot = :slot"),
        {"slot": FH_SLOT},
    ).first()
    conn.execute(
        text(
            """
            INSERT INTO strategy_thresholds (strategy_slot, threshold, updated_at)
            VALUES (:slot, :value, NOW())
            ON CONFLICT (strategy_slot) DO UPDATE SET
                threshold = EXCLUDED.threshold, updated_at = NOW()
            """
        ),
        {"slot": FH_SLOT, "value": FH_THRESHOLD},
    )
    record_config_change(
        conn,
        kind="threshold",
        slot=FH_SLOT,
        strategy_key=FH_KEY,
        before=None if old is None else {"threshold": float(old[0])},
        after={"threshold": FH_THRESHOLD},
    )
    conn.execute(
        text("DELETE FROM strategy_conditions WHERE strategy_slot = :slot"), {"slot": FH_SLOT}
    )


def downgrade() -> None:
    op.execute(
        """
        UPDATE strategy_rules SET strategy_name = 'Team Form', enabled = TRUE,
            success_window_minutes = 20, expiration_buffer_minutes = 2,
            expire_at_half_end = FALSE, max_fire_minute_1h = NULL, post_alerts = TRUE
        WHERE strategy_slot = 9;
        DELETE FROM strategy_thresholds WHERE strategy_slot = 9;
        ALTER TABLE strategy_rules DROP COLUMN IF EXISTS send_tips;
        """
    )
