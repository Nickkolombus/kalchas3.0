"""1H goal: its own threshold for the board's "1H goal" pill.

``strategy_rules.board_min_pct``: the live board shows the "1H goal" pill on
matches whose first-half goal chance (%) is at least this. It is apart from
the fire threshold, so the board can mark more matches (say 75%+) than
Strategy 9 alerts on (say 82%+). NULL means 80, the board's mark before this
setting. Only slot 9 reads it.

Same release: the chance comes from the teams', league's and meetings'
first-half records instead of the kick-off Over 2.5 price
(`kalchas_core.watchlist.first_half`).

Revision ID: 0055_board_min_pct
Revises: 0054_swap_d10_pi1
Create Date: 2026-12-07
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0055_board_min_pct"
down_revision: str | None = "0054_swap_d10_pi1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE strategy_rules ADD COLUMN IF NOT EXISTS board_min_pct DOUBLE PRECISION;"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE strategy_rules DROP COLUMN IF EXISTS board_min_pct;")
