"""Drop the Whop -> Telegram grants table.

Paid access through Whop never took a sale (the table was empty on
2026-12-01) and the webhook, DM client and join tracking are gone. Downgrade
recreates the empty table as 0026 made it.

Revision ID: 0049_drop_whop_grants
Revises: 0048_board_xg_margin
Create Date: 2026-12-02
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0049_drop_whop_grants"
down_revision: str | None = "0048_board_xg_margin"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("DROP TABLE IF EXISTS whop_telegram_grants;")


def downgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS whop_telegram_grants (
            id BIGSERIAL PRIMARY KEY,
            whop_membership_id TEXT NOT NULL UNIQUE,
            whop_user_id TEXT,
            telegram_user_id BIGINT,
            telegram_invite_link TEXT,
            status TEXT NOT NULL DEFAULT 'invited',
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            joined_at TIMESTAMPTZ,
            revoked_at TIMESTAMPTZ
        );
        CREATE INDEX IF NOT EXISTS whop_telegram_grants_invite_link_idx
            ON whop_telegram_grants (telegram_invite_link);
        """
    )
