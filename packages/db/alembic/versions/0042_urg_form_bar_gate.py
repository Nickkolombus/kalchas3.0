"""UrG (slot 1) alerts only when the team is at least 0.8 goals behind its Form Bar pace.

Adds one extra condition to Rule of 3: triggering ``delta_goal`` >= 0.8. A team
with no Form Bar reading (fewer than 5 recent games) is then blocked, and so is
one already ahead of its pace or done.

Motivation (review 2026-11-24, UrG alerts 12-23 Nov against the stamped
``payload.chance``): UrG alerts where the team was 1+ goal behind its form
scored 5% above the price (80 alerts), the rest 20% below (129 alerts); same
direction in both halves of the period. Neither beats the price clearly, so
segment later reviews at this migration's run time (the config history row).

Same row and history entry as an admin save, so the admin page shows it and
can remove it.

Revision ID: 0042_urg_form_bar_gate
Revises: 0041_once_per_half
Create Date: 2026-11-24
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0042_urg_form_bar_gate"
down_revision: str | None = "0041_once_per_half"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SLOT = 1
GAP = 0.8

_MATCH = """
    strategy_slot = :slot AND left_scope = 'triggering' AND left_metric = 'delta_goal'
    AND operator = '>=' AND right_kind = 'value' AND right_value = :gap
"""


def _conditions_as_of(conn, slot: int, columns: tuple[str, ...] = ()):  # type: ignore[no-untyped-def]
    """The slot's condition rows as this migration's schema has them. Not
    `kalchas_db.settings._slot_conditions`, which reads columns added later."""
    base = (
        "left_scope, left_metric, operator, right_kind, right_scope, right_metric, "
        "right_value, multiplier, enabled"
    )
    extra = "".join(f", {c}" for c in columns)
    rows = conn.execute(
        text(
            f"SELECT {base}{extra} FROM strategy_conditions "  # noqa: S608 - fixed names
            "WHERE strategy_slot = :slot ORDER BY sort_order, id"
        ),
        {"slot": slot},
    ).mappings()
    out = []
    for r in rows:
        item = {
            "left_scope": str(r["left_scope"]),
            "left_metric": str(r["left_metric"]),
            "operator": str(r["operator"]),
            "right_kind": str(r["right_kind"] or "value"),
            "right_scope": str(r["right_scope"] or "opponent"),
            "right_metric": str(r["right_metric"] or ""),
            "right_value": float(r["right_value"] or 0),
            "multiplier": float(r["multiplier"] or 1),
            "enabled": bool(r["enabled"]),
        }
        if "right_offset" in columns:
            item["offset"] = float(r["right_offset"] or 0)
        if "applies_to" in columns:
            item["applies_to"] = str(r["applies_to"] or "any")
        out.append(item)
    return out


def upgrade() -> None:
    from kalchas_db.settings import record_config_change

    conn = op.get_bind()
    params = {"slot": SLOT, "gap": GAP}
    if conn.execute(text(f"SELECT 1 FROM strategy_conditions WHERE {_MATCH}"), params).first():
        return
    before = _conditions_as_of(conn, SLOT)
    conn.execute(
        text(
            """
            INSERT INTO strategy_conditions (
                strategy_slot, enabled, left_scope, left_metric, operator,
                right_kind, right_scope, right_metric, right_value, multiplier, sort_order
            )
            SELECT :slot, TRUE, 'triggering', 'delta_goal', '>=',
                   'value', 'opponent', 'delta_goal', :gap, 1.0,
                   COALESCE(MAX(sort_order) + 1, 0)
            FROM strategy_conditions WHERE strategy_slot = :slot
            """
        ),
        params,
    )
    after = _conditions_as_of(conn, SLOT)
    record_config_change(conn, kind="conditions", slot=SLOT, before=before, after=after)


def downgrade() -> None:
    op.execute(
        text(f"DELETE FROM strategy_conditions WHERE {_MATCH}").bindparams(slot=SLOT, gap=GAP)
    )
