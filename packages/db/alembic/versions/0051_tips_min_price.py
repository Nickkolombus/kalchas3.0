"""Per-strategy minimum live price for the BFbot tips feed.

``strategy_rules.tips_min_price``: a BACK tip (Over goals so far + 0.5) goes to
tips.csv only when the live price of that line, recorded on the alert when it
fired, is at least this. NULL means any price (as before). An alert with no
recorded price is held back while a minimum is set. Comeback's Match Odds lay
ignores it.

Why (replay 2026-12-03, 252 matches the kick-off price put at 80%+ for a
first-half goal, 20 Nov-2 Dec): still 0-0 at 5' they had a goal before
half-time 80% of the time, so backing first-half Over 0.5 breaks even at about
1.26 after 5% commission, while the market offered 1.13-1.22 on the 1H goal
alerts of 2 Dec.

Revision ID: 0051_tips_min_price
Revises: 0050_comeback_posts
Create Date: 2026-12-03
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0051_tips_min_price"
down_revision: str | None = "0050_comeback_posts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE strategy_rules ADD COLUMN IF NOT EXISTS tips_min_price DOUBLE PRECISION;"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE strategy_rules DROP COLUMN IF EXISTS tips_min_price;")
