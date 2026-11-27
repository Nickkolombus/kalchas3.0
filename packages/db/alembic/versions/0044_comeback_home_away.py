"""Comeback mirrors both BFbot rules: home favourite and away favourite.

Adds ``strategy_conditions.applies_to``: 'any' (every existing row), or 'home' /
'away' to check a row only when the triggering team is on that side. One
strategy can then hold a rule that has a home and an away version.

Comeback (slot 8) had only the user's "Away to comeback (LAY HOME)" filters,
applied to both sides. On 27 Nov his "Home comeback (LAY AWAY)" rule won on
Groningen 1-1 Willem II while Comeback stayed quiet: Groningen were at home and
failed the away rule's 62% possession. Its conditions become two sets:

* home favourite: kickoff price <= 1.78, PI1 >= 68, more dangerous attacks,
  possession > opponent's + 8, leader's live price <= 2.4
* away favourite: kickoff price <= 1.73, SOT >= 4 and >= opponent's + 2, more
  dangerous attacks, possession >= 62, PI1 >= 68 and > opponent's + 30,
  leader's live price <= 2.4

The native price cap stays the widest (1.78, the registry default); each side's
own cap is its first condition. Rows are only replaced if they are still the
ones migration 0043 wrote, so an admin edit in between is kept.

Revision ID: 0044_comeback_home_away
Revises: 0043_pi1_comeback
Create Date: 2026-11-28
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0044_comeback_home_away"
down_revision: str | None = "0043_pi1_comeback"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SLOT = 8

# (applies_to, left_scope, left_metric, operator, right_kind, right_scope,
#  right_metric, right_value, multiplier, offset)
HOME = (
    ("home", "triggering", "kickoff_odds", "<=", "value", "opponent", "kickoff_odds", 1.78, 1, 0),
    ("home", "triggering", "pi1", ">=", "value", "opponent", "pi1", 68, 1, 0),
    (
        "home",
        "triggering",
        "dangerous_attacks",
        ">",
        "metric",
        "opponent",
        "dangerous_attacks",
        0,
        1,
        0,
    ),
    ("home", "triggering", "possession", ">", "metric", "opponent", "possession", 0, 1, 8),
    ("home", "opponent", "live_odds", "<=", "value", "opponent", "live_odds", 2.4, 1, 0),
)
AWAY = (
    ("away", "triggering", "kickoff_odds", "<=", "value", "opponent", "kickoff_odds", 1.73, 1, 0),
    (
        "away",
        "triggering",
        "shots_on_target",
        ">=",
        "value",
        "opponent",
        "shots_on_target",
        4,
        1,
        0,
    ),
    (
        "away",
        "triggering",
        "shots_on_target",
        ">=",
        "metric",
        "opponent",
        "shots_on_target",
        0,
        1,
        2,
    ),
    (
        "away",
        "triggering",
        "dangerous_attacks",
        ">",
        "metric",
        "opponent",
        "dangerous_attacks",
        0,
        1,
        0,
    ),
    ("away", "triggering", "possession", ">=", "value", "opponent", "possession", 62, 1, 0),
    ("away", "triggering", "pi1", ">=", "value", "opponent", "pi1", 68, 1, 0),
    ("away", "triggering", "pi1", ">", "metric", "opponent", "pi1", 0, 1, 30),
    ("away", "opponent", "live_odds", "<=", "value", "opponent", "live_odds", 2.4, 1, 0),
)

# What 0043 wrote, to tell an untouched seed from an admin edit.
SEED_0043 = (
    ("triggering", "shots_on_target", ">=", "value", 4.0, 1.0, 0.0),
    ("triggering", "shots_on_target", ">=", "metric", 0.0, 1.0, 2.0),
    ("triggering", "dangerous_attacks", ">", "metric", 0.0, 1.0, 0.0),
    ("triggering", "possession", ">=", "value", 62.0, 1.0, 0.0),
    ("triggering", "pi1", ">=", "value", 68.0, 1.0, 0.0),
    ("triggering", "pi1", ">", "metric", 0.0, 1.0, 30.0),
    ("opponent", "live_odds", "<=", "value", 2.4, 1.0, 0.0),
)


def _signature(rows: list[dict]) -> tuple:
    return tuple(
        (
            r["left_scope"],
            r["left_metric"],
            r["operator"],
            r["right_kind"],
            float(r["right_value"]),
            float(r["multiplier"]),
            float(r.get("offset") or 0),
        )
        for r in rows
    )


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

    op.execute(
        """
        ALTER TABLE strategy_conditions
            ADD COLUMN IF NOT EXISTS applies_to TEXT NOT NULL DEFAULT 'any';
        """
    )
    conn = op.get_bind()
    before = _conditions_as_of(conn, SLOT, ("right_offset", "applies_to"))
    if _signature(before) != SEED_0043:
        return
    conn.execute(
        text("DELETE FROM strategy_conditions WHERE strategy_slot = :slot"), {"slot": SLOT}
    )
    for index, row in enumerate(HOME + AWAY):
        conn.execute(
            text(
                """
                INSERT INTO strategy_conditions (
                    strategy_slot, enabled, applies_to, left_scope, left_metric, operator,
                    right_kind, right_scope, right_metric, right_value, multiplier,
                    right_offset, sort_order
                ) VALUES (
                    :slot, TRUE, :at, :ls, :lm, :op, :rk, :rs, :rm, :rv, :mult, :off, :sort
                )
                """
            ),
            {
                "slot": SLOT,
                "at": row[0],
                "ls": row[1],
                "lm": row[2],
                "op": row[3],
                "rk": row[4],
                "rs": row[5],
                "rm": row[6],
                "rv": row[7],
                "mult": row[8],
                "off": row[9],
                "sort": index,
            },
        )
    record_config_change(
        conn,
        kind="conditions",
        slot=SLOT,
        strategy_key="comeback",
        before=before,
        after=_conditions_as_of(conn, SLOT, ("right_offset", "applies_to")),
    )


def downgrade() -> None:
    op.execute("ALTER TABLE strategy_conditions DROP COLUMN IF EXISTS applies_to;")
