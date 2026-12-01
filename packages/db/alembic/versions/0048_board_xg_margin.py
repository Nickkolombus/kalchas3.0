"""Board setting: how far xG must be above a team's goals to show in white.

``board_settings.xg_margin`` (0-3). The live board dims each team's xG unless
xG minus that team's goals is above zero and at least this margin. 0 keeps
the first version's rule (any xG above the goals is white).

Revision ID: 0048_board_xg_margin
Revises: 0047_alerts_silent_status
Create Date: 2026-12-01
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0048_board_xg_margin"
down_revision: str | None = "0047_alerts_silent_status"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE board_settings "
        "ADD COLUMN IF NOT EXISTS xg_margin DOUBLE PRECISION NOT NULL DEFAULT 0;"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE board_settings DROP COLUMN IF EXISTS xg_margin;")
