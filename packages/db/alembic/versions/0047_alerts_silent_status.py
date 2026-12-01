"""Let alerts be stored as 'silent' (recorded, not posted).

Since 0043 a strategy with ``post_alerts`` off writes its alerts with
``delivery_status = 'silent'``, but the baseline check on ``alerts`` only
allowed pending/reserved/sent/failed/suppressed, so every such insert failed
and Comeback, PI1 and 1H goal recorded nothing. This widens the check.

Revision ID: 0047_alerts_silent_status
Revises: 0046_fh_goal_send_tips
Create Date: 2026-12-01
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0047_alerts_silent_status"
down_revision: str | None = "0046_fh_goal_send_tips"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE alerts DROP CONSTRAINT IF EXISTS alerts_delivery_status_check;")
    op.execute(
        "ALTER TABLE alerts ADD CONSTRAINT alerts_delivery_status_check "
        "CHECK (delivery_status IN "
        "('pending', 'reserved', 'sent', 'failed', 'suppressed', 'silent'));"
    )


def downgrade() -> None:
    op.execute("UPDATE alerts SET delivery_status = 'suppressed' WHERE delivery_status = 'silent';")
    op.execute("ALTER TABLE alerts DROP CONSTRAINT IF EXISTS alerts_delivery_status_check;")
    op.execute(
        "ALTER TABLE alerts ADD CONSTRAINT alerts_delivery_status_check "
        "CHECK (delivery_status IN ('pending', 'reserved', 'sent', 'failed', 'suppressed'));"
    )
