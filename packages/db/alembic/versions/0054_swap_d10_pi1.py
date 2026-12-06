"""Δ10′ and PI1 swap formulas: saved weights and thresholds follow.

From this release Δ10′ (slot 2, key ``pressure_index``) computes
InPlayScanner's PI 1 (shots x shot_points + possession x possession_points)
and PI1 (slot 6, key ``pi1``) computes the old square-rooted pressure index.
The weight rows saved for each formula move with it:

- ``pressure_index`` sot/sofft/corner/da points -> ``pi1``
- ``pi1`` shot/possession points -> ``pressure_index``

Thresholds, on the new scales: Δ10′ 72 (the owner's pick; on IPT's scale) and
PI1 70, which on the square-rooted scale fires about as often as PI1 82 did on
IPT's (replay of 3,989 matches, 20 Nov-6 Dec). Each change gets a
config-history row like an admin save.

Revision ID: 0054_swap_d10_pi1
Revises: 0053_minute_prices
Create Date: 2026-12-07
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0054_swap_d10_pi1"
down_revision: str | None = "0053_minute_prices"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SQRT_KEYS = ("sot_points", "sofft_points", "corner_points", "da_points")
IPT_KEYS = ("shot_points", "possession_points")

NEW_THRESHOLDS = {2: 72.0, 6: 70.0}
OLD_THRESHOLDS = {2: 70.0, 6: 82.0}


def _weights(conn, key: str) -> dict[str, float]:  # type: ignore[no-untyped-def]
    rows = conn.execute(
        text("SELECT coeff_key, value FROM strategy_weights WHERE strategy_key = :k"),
        {"k": key},
    )
    return {str(r[0]): float(r[1]) for r in rows}


def _threshold(conn, slot: int) -> float | None:  # type: ignore[no-untyped-def]
    row = conn.execute(
        text("SELECT threshold FROM strategy_thresholds WHERE strategy_slot = :s"), {"s": slot}
    ).first()
    return None if row is None else float(row[0])


def _move(conn, keys: tuple[str, ...], src: str, dst: str) -> None:  # type: ignore[no-untyped-def]
    for coeff in keys:
        conn.execute(
            text("DELETE FROM strategy_weights WHERE strategy_key = :dst AND coeff_key = :c"),
            {"dst": dst, "c": coeff},
        )
        conn.execute(
            text(
                "UPDATE strategy_weights SET strategy_key = :dst, updated_at = NOW() "
                "WHERE strategy_key = :src AND coeff_key = :c"
            ),
            {"src": src, "dst": dst, "c": coeff},
        )


def _swap_weights(conn, record) -> None:  # type: ignore[no-untyped-def]
    before = {k: _weights(conn, k) for k in ("pressure_index", "pi1")}
    # Park the square-rooted points under a temporary key so the two moves
    # can't collide.
    _move(conn, SQRT_KEYS, "pressure_index", "__swap_tmp")
    _move(conn, IPT_KEYS, "pi1", "pressure_index")
    _move(conn, SQRT_KEYS, "__swap_tmp", "pi1")
    for key in ("pressure_index", "pi1"):
        if record is not None:
            record(
                conn,
                kind="weights",
                strategy_key=key,
                before=before[key],
                after=_weights(conn, key),
            )


def _set_thresholds(conn, values: dict[int, float], record) -> None:  # type: ignore[no-untyped-def]
    for slot, value in values.items():
        before = _threshold(conn, slot)
        conn.execute(
            text(
                """
                INSERT INTO strategy_thresholds (strategy_slot, threshold, updated_at)
                VALUES (:s, :v, NOW())
                ON CONFLICT (strategy_slot) DO UPDATE
                SET threshold = EXCLUDED.threshold, updated_at = NOW()
                """
            ),
            {"s": slot, "v": value},
        )
        if record is not None:
            record(
                conn,
                kind="threshold",
                slot=slot,
                before=None if before is None else {"threshold": before},
                after={"threshold": value},
            )


def upgrade() -> None:
    from kalchas_db.settings import record_config_change

    conn = op.get_bind()
    _swap_weights(conn, record_config_change)
    _set_thresholds(conn, NEW_THRESHOLDS, record_config_change)


def downgrade() -> None:
    conn = op.get_bind()
    _swap_weights(conn, None)
    _set_thresholds(conn, OLD_THRESHOLDS, None)
