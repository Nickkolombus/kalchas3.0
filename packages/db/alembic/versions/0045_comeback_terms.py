"""Comeback's BFbot terms move from extra conditions into its own settings.

Migration 0044 wrote the two BFbot rules as 13 side-marked extra conditions on
slot 8. They are now Comeback's own settings (weights registry, `home_*` and
`away_*`, shown under a "Home to comeback" and a "Visitors to comeback" tab),
with the same values as defaults. So the 13 rows are removed, but only if they
are still the ones 0044 wrote; an admin edit in between is kept, and would then
be checked on top of the new terms.

The old `max_favourite_odds` setting is gone (each side has its own kickoff
cap), so any saved value for it is dropped.

Revision ID: 0045_comeback_terms
Revises: 0044_comeback_home_away
Create Date: 2026-11-29
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0045_comeback_terms"
down_revision: str | None = "0044_comeback_home_away"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SLOT = 8
KEY = "comeback"

# What 0044 wrote: (applies_to, left_scope, left_metric, operator, right_kind,
# right_value, multiplier, offset).
SEED_0044 = (
    ("home", "triggering", "kickoff_odds", "<=", "value", 1.78, 1.0, 0.0),
    ("home", "triggering", "pi1", ">=", "value", 68.0, 1.0, 0.0),
    ("home", "triggering", "dangerous_attacks", ">", "metric", 0.0, 1.0, 0.0),
    ("home", "triggering", "possession", ">", "metric", 0.0, 1.0, 8.0),
    ("home", "opponent", "live_odds", "<=", "value", 2.4, 1.0, 0.0),
    ("away", "triggering", "kickoff_odds", "<=", "value", 1.73, 1.0, 0.0),
    ("away", "triggering", "shots_on_target", ">=", "value", 4.0, 1.0, 0.0),
    ("away", "triggering", "shots_on_target", ">=", "metric", 0.0, 1.0, 2.0),
    ("away", "triggering", "dangerous_attacks", ">", "metric", 0.0, 1.0, 0.0),
    ("away", "triggering", "possession", ">=", "value", 62.0, 1.0, 0.0),
    ("away", "triggering", "pi1", ">=", "value", 68.0, 1.0, 0.0),
    ("away", "triggering", "pi1", ">", "metric", 0.0, 1.0, 30.0),
    ("away", "opponent", "live_odds", "<=", "value", 2.4, 1.0, 0.0),
)

_COLUMNS = (
    "applies_to, left_scope, left_metric, operator, right_kind, right_scope, "
    "right_metric, right_value, multiplier, right_offset, enabled"
)


def _conditions(conn) -> list[dict]:  # type: ignore[no-untyped-def]
    rows = conn.execute(
        text(
            f"SELECT {_COLUMNS} FROM strategy_conditions "  # noqa: S608 - fixed names
            "WHERE strategy_slot = :slot ORDER BY sort_order, id"
        ),
        {"slot": SLOT},
    ).mappings()
    return [
        {
            "applies_to": str(r["applies_to"] or "any"),
            "left_scope": str(r["left_scope"]),
            "left_metric": str(r["left_metric"]),
            "operator": str(r["operator"]),
            "right_kind": str(r["right_kind"] or "value"),
            "right_scope": str(r["right_scope"] or "opponent"),
            "right_metric": str(r["right_metric"] or ""),
            "right_value": float(r["right_value"] or 0),
            "multiplier": float(r["multiplier"] or 1),
            "offset": float(r["right_offset"] or 0),
            "enabled": bool(r["enabled"]),
        }
        for r in rows
    ]


def _signature(rows: list[dict]) -> tuple:
    """Rows as 0044 compares them; a switched-off row counts as an edit."""
    return tuple(
        (
            r["applies_to"] if r["enabled"] else "off",
            r["left_scope"],
            r["left_metric"],
            r["operator"],
            r["right_kind"],
            r["right_value"],
            r["multiplier"],
            r["offset"],
        )
        for r in rows
    )


def _weights(conn) -> dict[str, float]:  # type: ignore[no-untyped-def]
    rows = conn.execute(
        text(
            "SELECT coeff_key, value FROM strategy_weights "
            "WHERE strategy_key = :key ORDER BY coeff_key"
        ),
        {"key": KEY},
    )
    return {str(r[0]): float(r[1]) for r in rows}


def upgrade() -> None:
    from kalchas_db.settings import record_config_change

    conn = op.get_bind()
    before = _conditions(conn)
    if _signature(before) == SEED_0044:
        conn.execute(
            text("DELETE FROM strategy_conditions WHERE strategy_slot = :slot"), {"slot": SLOT}
        )
        record_config_change(
            conn, kind="conditions", slot=SLOT, strategy_key=KEY, before=before, after=[]
        )

    weights_before = _weights(conn)
    if "max_favourite_odds" in weights_before:
        conn.execute(
            text(
                "DELETE FROM strategy_weights "
                "WHERE strategy_key = :key AND coeff_key = 'max_favourite_odds'"
            ),
            {"key": KEY},
        )
        record_config_change(
            conn,
            kind="weights",
            strategy_key=KEY,
            before=weights_before,
            after=_weights(conn),
        )


def downgrade() -> None:
    # The terms live in code now; 0044's rows are not written back.
    pass
