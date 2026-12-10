"""Board setting: the sweet spot follows the next-goal price.

``board_settings.sweet_spot_min_price`` (0 or 1.01-20, default 1.84). A live
match is in the sweet spot when one more goal pays at least this much: Over
(goals so far + 0.5) by half-time in the first half, to full time in the
second. Matches with no fresh price fall back to the clock windows. 0 turns
the price rule off (clock windows only).

Revision ID: 0057_sweet_spot_min_price
Revises: 0056_drop_weak_conditions
Create Date: 2026-12-10
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0057_sweet_spot_min_price"
down_revision: str | None = "0056_drop_weak_conditions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE board_settings "
        "ADD COLUMN IF NOT EXISTS sweet_spot_min_price DOUBLE PRECISION NOT NULL DEFAULT 1.84;"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE board_settings DROP COLUMN IF EXISTS sweet_spot_min_price;")
