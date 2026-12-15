"""No alert for a team that already leads a game with 3+ goals.

Adds the condition "triggering goals_when_ahead < 3" to UrG (1), Form Bar (3),
Δ5′ (4), PI1 (6) and K-Index (7). It blocks the alerted team when it is ahead
at 2-1, 3-0, 3-1, 4-2 and so on, and lets 1-0 and 2-0 through.

Motivation (review 2026-12-15, alerts 15 Nov-15 Dec, Over bets against the
over/under price with the margin taken out): alerts for the leading team in a
game that already had 3+ goals won 12 bets where the price expected 22.3
(0.54), 0.53 in 15-30 Nov and 0.58 in 1-15 Dec, -18 units over 42 alerts.
At exactly 3-1 with the favourite ahead, 22 of 32 alerts failed since
1 Oct (usual for those strategies 19). Δ10′ (2) is left out: its alerts in
3+ goal games beat the price (1.14). Comeback (8) never fires for a leading
team, and 1H goal (9) has no team, so neither gets the row.

Same rows and history entries as an admin save, so the admin page shows the
change and the condition can be removed there.

Revision ID: 0059_no_leader_open_game
Revises: 0058_pressure_no_bypass
Create Date: 2026-12-15
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0059_no_leader_open_game"
down_revision: str | None = "0058_pressure_no_bypass"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SLOTS: tuple[int, ...] = (1, 3, 4, 6, 7)
METRIC = "goals_when_ahead"
LIMIT = 3.0

_MATCH = """
    strategy_slot = :slot AND left_scope = 'triggering' AND left_metric = :metric
    AND operator = '<' AND right_kind = 'value' AND right_value = :limit
"""


def _conditions_as_of(conn, slot: int):  # type: ignore[no-untyped-def]
    """The slot's condition rows as this migration's schema has them. Not
    `kalchas_db.settings._slot_conditions`, which may read columns added later."""
    rows = conn.execute(
        text(
            "SELECT left_scope, left_metric, operator, right_kind, right_scope, right_metric, "
            "right_value, multiplier, enabled, right_offset, applies_to "
            "FROM strategy_conditions WHERE strategy_slot = :slot ORDER BY sort_order, id"
        ),
        {"slot": slot},
    ).mappings()
    return [
        {
            "left_scope": str(r["left_scope"]),
            "left_metric": str(r["left_metric"]),
            "operator": str(r["operator"]),
            "right_kind": str(r["right_kind"] or "value"),
            "right_scope": str(r["right_scope"] or "opponent"),
            "right_metric": str(r["right_metric"] or ""),
            "right_value": float(r["right_value"] or 0),
            "multiplier": float(r["multiplier"] or 1),
            "enabled": bool(r["enabled"]),
            "offset": float(r["right_offset"] or 0),
            "applies_to": str(r["applies_to"] or "any"),
        }
        for r in rows
    ]


def upgrade() -> None:
    from kalchas_db.settings import record_config_change

    conn = op.get_bind()
    for slot in SLOTS:
        params = {"slot": slot, "metric": METRIC, "limit": LIMIT}
        exists = text(f"SELECT 1 FROM strategy_conditions WHERE {_MATCH}")  # noqa: S608 - fixed names
        if conn.execute(exists, params).first():
            continue
        before = _conditions_as_of(conn, slot)
        conn.execute(
            text(
                """
                INSERT INTO strategy_conditions (
                    strategy_slot, enabled, left_scope, left_metric, operator,
                    right_kind, right_scope, right_metric, right_value, multiplier,
                    right_offset, applies_to, sort_order
                )
                SELECT :slot, TRUE, 'triggering', :metric, '<',
                       'value', 'opponent', :metric, :limit, 1.0,
                       0, 'any', COALESCE(MAX(sort_order) + 1, 0)
                FROM strategy_conditions WHERE strategy_slot = :slot
                """
            ),
            params,
        )
        after = _conditions_as_of(conn, slot)
        record_config_change(conn, kind="conditions", slot=slot, before=before, after=after)


def downgrade() -> None:
    conn = op.get_bind()
    for slot in SLOTS:
        conn.execute(
            text(f"DELETE FROM strategy_conditions WHERE {_MATCH}"),  # noqa: S608 - fixed names
            {"slot": slot, "metric": METRIC, "limit": LIMIT},
        )
