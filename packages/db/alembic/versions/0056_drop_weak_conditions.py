"""Drop three extra conditions that cut alerts without adding edge.

Removes:
- Δ10′ (slot 2): triggering ``rule_of_three`` >= 0.8
- UrG (slot 1): triggering ``possession`` >= 58
- Δ5′ (slot 4): triggering ``possession`` >= 60

Motivation (review 2026-12-10): every-minute replay of the live strategy code
and weights over 4,444 finished `match_history` matches (19 Nov-10 Dec), team
scores within 15' against the kickoff price. 2nd-half Δ10′ >= 72 beat the price
by 18% without conditions (353 alerts) and by -1% with them (88); "UrG >= 0.8"
alone halved the alerts and took the edge to +1%. UrG's possession gate cut 60%
of alerts (+11% vs +14% without), Δ5′'s cut 70% (+19% vs +23%). Segment later
reviews of slots 1, 2 and 4 at this migration's run time (the config history rows).

Same rows and history entries as an admin save, so the admin page shows the
change and the conditions can be added back there.

Revision ID: 0056_drop_weak_conditions
Revises: 0055_board_min_pct
Create Date: 2026-12-10
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0056_drop_weak_conditions"
down_revision: str | None = "0055_board_min_pct"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (slot, left_metric, value): each a "triggering <metric> >= <value>" row.
DROPPED: tuple[tuple[int, str, float], ...] = (
    (2, "rule_of_three", 0.8),
    (1, "possession", 58.0),
    (4, "possession", 60.0),
)

_MATCH = """
    strategy_slot = :slot AND left_scope = 'triggering' AND left_metric = :metric
    AND operator = '>=' AND right_kind = 'value' AND right_value = :value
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
    for slot, metric, value in DROPPED:
        params = {"slot": slot, "metric": metric, "value": value}
        if not conn.execute(text(f"SELECT 1 FROM strategy_conditions WHERE {_MATCH}"), params).first():
            continue
        before = _conditions_as_of(conn, slot)
        conn.execute(text(f"DELETE FROM strategy_conditions WHERE {_MATCH}"), params)
        after = _conditions_as_of(conn, slot)
        record_config_change(conn, kind="conditions", slot=slot, before=before, after=after)


def downgrade() -> None:
    conn = op.get_bind()
    for slot, metric, value in DROPPED:
        params = {"slot": slot, "metric": metric, "value": value}
        if conn.execute(text(f"SELECT 1 FROM strategy_conditions WHERE {_MATCH}"), params).first():
            continue
        conn.execute(
            text(
                """
                INSERT INTO strategy_conditions (
                    strategy_slot, enabled, left_scope, left_metric, operator,
                    right_kind, right_scope, right_metric, right_value, multiplier, sort_order
                )
                SELECT :slot, TRUE, 'triggering', :metric, '>=',
                       'value', 'opponent', 'corners', :value, 1.0,
                       COALESCE(MAX(sort_order) + 1, 0)
                FROM strategy_conditions WHERE strategy_slot = :slot
                """
            ),
            params,
        )
