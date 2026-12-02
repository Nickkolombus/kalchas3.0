"""Comeback (slot 8) alerts go out to Telegram, Discord and X.

Since 0043 Comeback was record-only (``post_alerts`` FALSE): its alerts were
stored as 'silent' and only shown in results. On 2026-12-03 the user asked for
it to post, now that it has its own message (story, stats, lay and double
chance) and its own full-time reply.

Only ``post_alerts`` changes. ``send_tips`` (the BFbot tips feed) is left as
it is. Same history entry as an admin save, so the admin page shows it and the
switch can be turned off there.

Revision ID: 0050_comeback_posts
Revises: 0049_drop_whop_grants
Create Date: 2026-12-03
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0050_comeback_posts"
down_revision: str | None = "0049_drop_whop_grants"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SLOT = 8


def _set_post_alerts(value: bool) -> None:
    from kalchas_db.settings import record_config_change

    conn = op.get_bind()
    row = conn.execute(
        text("SELECT post_alerts FROM strategy_rules WHERE strategy_slot = :slot"),
        {"slot": SLOT},
    ).first()
    if row is None or bool(row[0]) is value:
        return
    conn.execute(
        text(
            "UPDATE strategy_rules SET post_alerts = :value, updated_at = NOW() "
            "WHERE strategy_slot = :slot"
        ),
        {"slot": SLOT, "value": value},
    )
    record_config_change(
        conn,
        kind="rule",
        slot=SLOT,
        before={"post_alerts": bool(row[0])},
        after={"post_alerts": value},
    )


def upgrade() -> None:
    _set_post_alerts(True)


def downgrade() -> None:
    _set_post_alerts(False)
