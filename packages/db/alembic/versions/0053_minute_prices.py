"""Live prices beside each stored match minute.

`match_minutes.prices` holds the live 1X2 and goal-market prices the scanner
had at that minute (see `kalchas_core.odds.minute_prices`), and the archive
copies them into `match_history.minutes`, so in-play stats can be tested
against the live market for every match.

Revision ID: 0053_minute_prices
Revises: 0052_visit_via
Create Date: 2026-12-06
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0053_minute_prices"
down_revision: str | None = "0052_visit_via"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE match_minutes ADD COLUMN IF NOT EXISTS prices JSONB;")


def downgrade() -> None:
    op.execute("ALTER TABLE match_minutes DROP COLUMN IF EXISTS prices;")
