"""Visitor log: which channel and post a visit's link came from.

Revision ID: 0052_visit_via
Revises: 0051_tips_min_price
Create Date: 2026-12-05
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0052_visit_via"
down_revision: str | None = "0051_tips_min_price"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE visitor_sessions
            ADD COLUMN IF NOT EXISTS via TEXT,
            ADD COLUMN IF NOT EXISTS post_ref TEXT;
        """
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE visitor_sessions DROP COLUMN IF EXISTS post_ref, DROP COLUMN IF EXISTS via;"
    )
