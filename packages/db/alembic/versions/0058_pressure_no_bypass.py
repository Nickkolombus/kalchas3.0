"""Turn off InPlay Pressure's (Δ10′, slot 2) cooldown bypass.

Since 0054 Δ10′ is IPT's PI 1, 10 points a shot, so the bypass of 10 let one
more shot re-fire the same team inside its 10' cooldown. Review 2026-12-12:
8 of 31 Δ10′ alerts since the swap were the same team and the same Over bet
1-2 minutes after the first (Köln v Leipzig 66'/68', Estoril v Santa Clara
84'/85'). Δ10′ is the one strategy beating the live price (won 1.34x what the
margin-free price said, 55 bets 21 Nov-12 Dec), so only the duplicates go.

The column goes to NULL, which the scanner now reads as no bypass for slot 2
(its code default is removed in the same commit). One history row, like an
admin save, so later reviews can segment slot 2 at this time.

Revision ID: 0058_pressure_no_bypass
Revises: 0057_sweet_spot_min_price
Create Date: 2026-12-12
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0058_pressure_no_bypass"
down_revision: str | None = "0057_sweet_spot_min_price"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SLOT = 2
OLD_BYPASS = 10.0


def _bypass(conn) -> object:  # type: ignore[no-untyped-def]
    return conn.execute(
        text("SELECT cooldown_bypass_delta FROM strategy_rules WHERE strategy_slot = :slot"),
        {"slot": SLOT},
    ).scalar()


def upgrade() -> None:
    from kalchas_db.settings import record_config_change

    conn = op.get_bind()
    before = _bypass(conn)
    if before is None:
        return
    conn.execute(
        text(
            "UPDATE strategy_rules SET cooldown_bypass_delta = NULL, updated_at = NOW() "
            "WHERE strategy_slot = :slot"
        ),
        {"slot": SLOT},
    )
    record_config_change(
        conn,
        kind="rule",
        slot=SLOT,
        before={"cooldown_bypass_delta": float(before)},  # type: ignore[arg-type]
        after={"cooldown_bypass_delta": None},
    )


def downgrade() -> None:
    op.get_bind().execute(
        text(
            "UPDATE strategy_rules SET cooldown_bypass_delta = :value "
            "WHERE strategy_slot = :slot AND cooldown_bypass_delta IS NULL"
        ),
        {"slot": SLOT, "value": OLD_BYPASS},
    )
