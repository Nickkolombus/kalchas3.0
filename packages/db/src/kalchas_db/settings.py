"""Persisted admin settings: fire thresholds, formula weights, confirmation rules."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from sqlalchemy import Connection, text

from kalchas_db.sync import sync_engine

KEY_BY_SLOT: dict[int, str] = {
    1: "rule_of_three",
    2: "pressure_index",
    3: "delta_goal",
    4: "delta_5min",
    6: "pi1",
    7: "kscore",
    8: "comeback",
    9: "fh_goal",
}
SLOT_BY_KEY: dict[str, int] = {key: slot for slot, key in KEY_BY_SLOT.items()}

INSERT_CONFIG_HISTORY = text(
    """
    INSERT INTO strategy_config_history (strategy_slot, strategy_key, kind, before, after)
    VALUES (:slot, :strategy_key, :kind, CAST(:before AS jsonb), CAST(:after AS jsonb))
    """
)

LIST_CONFIG_HISTORY = text(
    """
    SELECT id, changed_at, strategy_slot, strategy_key, kind, before, after
    FROM strategy_config_history
    WHERE (CAST(:slot AS SMALLINT) IS NULL OR strategy_slot = CAST(:slot AS SMALLINT))
    ORDER BY changed_at DESC, id DESC
    LIMIT :limit
    """
)


def _canonical(value: Any) -> Any:
    """JSON round-trip so before/after compare the way they will be stored."""
    return json.loads(json.dumps(value, sort_keys=True, default=str))


def record_config_change(
    conn: Connection,
    *,
    kind: str,
    before: Any,
    after: Any,
    slot: int | None = None,
    strategy_key: str | None = None,
) -> bool:
    """Append a strategy_config_history row inside the caller's transaction.

    No-op saves (before == after) are skipped so the history only shows real
    changes; admin saves rewrite every slot even when one value moved.
    """
    before_c = _canonical(before)
    after_c = _canonical(after)
    if before_c == after_c:
        return False
    if slot is None and strategy_key is not None:
        slot = SLOT_BY_KEY.get(strategy_key)
    if strategy_key is None and slot is not None:
        strategy_key = KEY_BY_SLOT.get(slot)
    conn.execute(
        INSERT_CONFIG_HISTORY,
        {
            "slot": slot,
            "strategy_key": strategy_key,
            "kind": kind,
            "before": None if before_c is None else json.dumps(before_c, sort_keys=True),
            "after": None if after_c is None else json.dumps(after_c, sort_keys=True),
        },
    )
    return True


def list_config_history(
    dsn: str, *, slot: int | None = None, limit: int = 200
) -> list[dict[str, Any]]:
    eng = sync_engine(dsn)
    with eng.connect() as conn:
        rows = conn.execute(LIST_CONFIG_HISTORY, {"slot": slot, "limit": limit}).mappings().all()
    return [dict(r) for r in rows]


# Settings added after fingerprints existed. At their defaults they change
# nothing, so they stay out of the hash and existing configs keep their version.
_NEW_RULE_DEFAULTS: dict[str, Any] = {
    "market": "goal",
    "post_alerts": True,
    "send_tips": True,
    "tips_min_price": None,
    "board_min_pct": None,
}
_NEW_CONDITION_DEFAULTS: dict[str, Any] = {"offset": 0.0, "applies_to": "any"}


def _without_defaults(row: Any, defaults: dict[str, Any]) -> Any:
    if not isinstance(row, dict):
        return row
    return {k: v for k, v in row.items() if not (k in defaults and v == defaults[k])}


def config_fingerprints(bundle: dict[str, Any]) -> dict[int, str]:
    """Short per-slot hash of the stored config a strategy fires under.

    Stamped on alert payloads so results can be grouped by the config that
    produced them. Per slot, so tuning one strategy does not split another's
    results.
    """
    thresholds = bundle.get("thresholds") or {}
    weights = bundle.get("weights") or {}
    conditions = bundle.get("conditions") or {}
    rules = {int(r["strategy_slot"]): r for r in bundle.get("rules") or []}
    out: dict[int, str] = {}
    for slot, key in KEY_BY_SLOT.items():
        snapshot = {
            "threshold": thresholds.get(slot),
            "rule": _without_defaults(rules.get(slot), _NEW_RULE_DEFAULTS),
            "conditions": [
                _without_defaults(row, _NEW_CONDITION_DEFAULTS)
                for row in conditions.get(slot) or []
            ],
            "weights": weights.get(key) or {},
        }
        raw = json.dumps(snapshot, sort_keys=True, default=str)
        out[slot] = hashlib.sha1(raw.encode(), usedforsecurity=False).hexdigest()[:10]
    return out


LIST_THRESHOLDS = text(
    """
    SELECT strategy_slot, threshold
    FROM strategy_thresholds
    ORDER BY strategy_slot
    """
)

UPSERT_THRESHOLD = text(
    """
    INSERT INTO strategy_thresholds (strategy_slot, threshold, updated_at)
    VALUES (:slot, :threshold, NOW())
    ON CONFLICT (strategy_slot) DO UPDATE SET
        threshold = EXCLUDED.threshold,
        updated_at = NOW()
    """
)

LIST_WEIGHTS = text(
    """
    SELECT strategy_key, coeff_key, value
    FROM strategy_weights
    ORDER BY strategy_key, coeff_key
    """
)

UPSERT_WEIGHT = text(
    """
    INSERT INTO strategy_weights (strategy_key, coeff_key, value, updated_at)
    VALUES (:strategy_key, :coeff_key, :value, NOW())
    ON CONFLICT (strategy_key, coeff_key) DO UPDATE SET
        value = EXCLUDED.value,
        updated_at = NOW()
    """
)

DELETE_WEIGHT = text(
    """
    DELETE FROM strategy_weights
    WHERE strategy_key = :strategy_key
      AND (:coeff_key = '' OR coeff_key = :coeff_key)
    """
)

LIST_STRATEGY_WEIGHTS = text(
    """
    SELECT coeff_key, value
    FROM strategy_weights
    WHERE strategy_key = :strategy_key
    ORDER BY coeff_key
    """
)

LIST_RULES = text(
    """
    SELECT strategy_slot, strategy_name, success_window_minutes,
           expiration_buffer_minutes, infinite_ttl, team_specific, enabled,
           cooldown_minutes, cooldown_bypass_delta, expire_at_half_end,
           max_fire_minute, max_fire_minute_1h, once_per_half, market, post_alerts,
           send_tips, tips_min_price, board_min_pct
    FROM strategy_rules
    ORDER BY strategy_slot
    """
)

GET_RULE_FOR_UPDATE = text(
    """
    SELECT strategy_slot, strategy_name, success_window_minutes,
           expiration_buffer_minutes, infinite_ttl, team_specific, enabled,
           cooldown_minutes, cooldown_bypass_delta, expire_at_half_end,
           max_fire_minute, max_fire_minute_1h, once_per_half, market, post_alerts,
           send_tips, tips_min_price, board_min_pct
    FROM strategy_rules
    WHERE strategy_slot = :slot
    FOR UPDATE
    """
)

UPDATE_RULE = text(
    """
    UPDATE strategy_rules SET
        success_window_minutes = :success_window_minutes,
        expiration_buffer_minutes = :expiration_buffer_minutes,
        infinite_ttl = :infinite_ttl,
        team_specific = :team_specific,
        enabled = :enabled,
        cooldown_minutes = :cooldown_minutes,
        cooldown_bypass_delta = :cooldown_bypass_delta,
        expire_at_half_end = :expire_at_half_end,
        max_fire_minute = :max_fire_minute,
        max_fire_minute_1h = :max_fire_minute_1h,
        once_per_half = :once_per_half,
        market = :market,
        post_alerts = :post_alerts,
        send_tips = :send_tips,
        tips_min_price = :tips_min_price,
        board_min_pct = :board_min_pct,
        updated_at = NOW()
    WHERE strategy_slot = :slot
    RETURNING strategy_slot, strategy_name, success_window_minutes,
              expiration_buffer_minutes, infinite_ttl, team_specific, enabled,
              cooldown_minutes, cooldown_bypass_delta, expire_at_half_end,
              max_fire_minute, max_fire_minute_1h, once_per_half, market, post_alerts,
              send_tips, tips_min_price, board_min_pct
    """
)


def list_thresholds(dsn: str) -> dict[int, float]:
    eng = sync_engine(dsn)
    with eng.connect() as conn:
        rows = conn.execute(LIST_THRESHOLDS).mappings().all()
    return {int(r["strategy_slot"]): float(r["threshold"]) for r in rows}


def upsert_thresholds(dsn: str, values: dict[int, float]) -> None:
    eng = sync_engine(dsn)
    with eng.begin() as conn:
        current = {
            int(r["strategy_slot"]): float(r["threshold"])
            for r in conn.execute(LIST_THRESHOLDS).mappings().all()
        }
        for raw_slot, raw_threshold in values.items():
            slot, threshold = int(raw_slot), float(raw_threshold)
            conn.execute(UPSERT_THRESHOLD, {"slot": slot, "threshold": threshold})
            old = current.get(slot)
            record_config_change(
                conn,
                kind="threshold",
                slot=slot,
                before=None if old is None else {"threshold": old},
                after={"threshold": threshold},
            )


def list_weight_overrides(dsn: str) -> dict[str, dict[str, float]]:
    eng = sync_engine(dsn)
    with eng.connect() as conn:
        rows = conn.execute(LIST_WEIGHTS).mappings().all()
    out: dict[str, dict[str, float]] = {}
    for row in rows:
        out.setdefault(str(row["strategy_key"]), {})[str(row["coeff_key"])] = float(row["value"])
    return out


def _strategy_weights(conn: Connection, strategy_key: str) -> dict[str, float]:
    rows = conn.execute(LIST_STRATEGY_WEIGHTS, {"strategy_key": strategy_key}).mappings().all()
    return {str(r["coeff_key"]): float(r["value"]) for r in rows}


def upsert_weight(dsn: str, strategy_key: str, coeff_key: str, value: float) -> None:
    eng = sync_engine(dsn)
    with eng.begin() as conn:
        before = _strategy_weights(conn, strategy_key)
        conn.execute(
            UPSERT_WEIGHT,
            {
                "strategy_key": strategy_key,
                "coeff_key": coeff_key,
                "value": float(value),
            },
        )
        record_config_change(
            conn,
            kind="weights",
            strategy_key=strategy_key,
            before=before,
            after=_strategy_weights(conn, strategy_key),
        )


def reset_weights(dsn: str, strategy_key: str, coeff_key: str | None = None) -> int:
    eng = sync_engine(dsn)
    with eng.begin() as conn:
        before = _strategy_weights(conn, strategy_key)
        result = conn.execute(
            DELETE_WEIGHT,
            {"strategy_key": strategy_key, "coeff_key": coeff_key or ""},
        )
        record_config_change(
            conn,
            kind="weights",
            strategy_key=strategy_key,
            before=before,
            after=_strategy_weights(conn, strategy_key),
        )
    return int(result.rowcount or 0)


def replace_weights(dsn: str, strategy_key: str, values: dict[str, float]) -> None:
    """Swap a strategy's overrides for ``values`` in one transaction (one history row)."""
    eng = sync_engine(dsn)
    with eng.begin() as conn:
        before = _strategy_weights(conn, strategy_key)
        conn.execute(DELETE_WEIGHT, {"strategy_key": strategy_key, "coeff_key": ""})
        for coeff_key, value in values.items():
            conn.execute(
                UPSERT_WEIGHT,
                {"strategy_key": strategy_key, "coeff_key": coeff_key, "value": float(value)},
            )
        record_config_change(
            conn,
            kind="weights",
            strategy_key=strategy_key,
            before=before,
            after=_strategy_weights(conn, strategy_key),
        )


BOARD_MIN_PCT = text("SELECT board_min_pct FROM strategy_rules WHERE strategy_slot = 9")


def first_half_board_min(dsn: str) -> float | None:
    """1H goal's "show on the board from" (%), None when blank."""
    with sync_engine(dsn).connect() as conn:
        value = conn.execute(BOARD_MIN_PCT).scalar()
    return board_min_pct(value)


def list_admin_rules(dsn: str) -> list[dict[str, Any]]:
    eng = sync_engine(dsn)
    with eng.connect() as conn:
        rows = conn.execute(LIST_RULES).mappings().all()
    return [dict(r) for r in rows]


def _market(raw: Any) -> str:
    from kalchas_core.alert_outcomes import MARKET_GOAL, MARKETS

    value = str(raw or MARKET_GOAL)
    return value if value in MARKETS else MARKET_GOAL


def tips_min_price(value: Any) -> float | None:
    """The lowest live price a BACK tip may go out at, or None for any price.
    Blank, 0 and anything at or below 1.00 mean no limit."""
    try:
        price = float(value)
    except (TypeError, ValueError):
        return None
    return round(price, 2) if price > 1.0 else None


def board_min_pct(value: Any) -> float | None:
    """1H goal's "show on the board from" (%), or None for the default
    (`kalchas_core.watchlist.first_half.DEFAULT_BOARD_MIN`). Blank and 0 mean
    the default; anything else is held to 1-99."""
    try:
        pct = float(value)
    except (TypeError, ValueError):
        return None
    return round(min(max(pct, 1.0), 99.0), 1) if pct > 0 else None


def update_admin_rule(dsn: str, slot: int, fields: dict[str, Any]) -> dict[str, Any] | None:
    payload = {
        "slot": int(slot),
        "success_window_minutes": int(fields["success_window_minutes"]),
        "expiration_buffer_minutes": int(fields["expiration_buffer_minutes"]),
        "infinite_ttl": bool(fields["infinite_ttl"]),
        "team_specific": bool(fields["team_specific"]),
        "enabled": bool(fields["enabled"]),
        "cooldown_minutes": int(fields["cooldown_minutes"]),
        "cooldown_bypass_delta": (
            None
            if fields.get("cooldown_bypass_delta") is None
            else float(fields["cooldown_bypass_delta"])
        ),
        "expire_at_half_end": bool(fields.get("expire_at_half_end")),
        "max_fire_minute": (
            None if fields.get("max_fire_minute") is None else int(fields["max_fire_minute"])
        ),
        "max_fire_minute_1h": (
            None if fields.get("max_fire_minute_1h") is None else int(fields["max_fire_minute_1h"])
        ),
        "once_per_half": bool(fields.get("once_per_half")),
        "market": _market(fields.get("market")),
        "post_alerts": bool(fields.get("post_alerts", True)),
        "send_tips": bool(fields.get("send_tips", True)),
        "tips_min_price": tips_min_price(fields.get("tips_min_price")),
        "board_min_pct": board_min_pct(fields.get("board_min_pct")),
    }
    eng = sync_engine(dsn)
    with eng.begin() as conn:
        before = conn.execute(GET_RULE_FOR_UPDATE, {"slot": payload["slot"]}).mappings().first()
        row = conn.execute(UPDATE_RULE, payload).mappings().first()
        if row is not None:
            record_config_change(
                conn,
                kind="rule",
                slot=int(slot),
                before=dict(before) if before else None,
                after=dict(row),
            )
    return dict(row) if row else None


def load_runtime_bundle(dsn: str) -> dict[str, Any]:
    """Thresholds, weight overrides, confirmation/cooldown rules, extra conditions."""
    return {
        "thresholds": list_thresholds(dsn),
        "weights": list_weight_overrides(dsn),
        "rules": list_admin_rules(dsn),
        "conditions": list_strategy_conditions(dsn),
    }


LIST_PRESETS = text(
    """
    SELECT name, payload
    FROM strategy_presets
    WHERE strategy_key = :strategy_key
    ORDER BY name
    """
)

GET_PRESET = text(
    """
    SELECT payload
    FROM strategy_presets
    WHERE strategy_key = :strategy_key AND name = :name
    """
)

UPSERT_PRESET = text(
    """
    INSERT INTO strategy_presets (strategy_key, name, payload, updated_at)
    VALUES (:strategy_key, :name, CAST(:payload AS jsonb), NOW())
    ON CONFLICT (strategy_key, name) DO UPDATE SET
        payload = EXCLUDED.payload,
        updated_at = NOW()
    """
)


def list_saved_presets(dsn: str, strategy_key: str) -> list[str]:
    eng = sync_engine(dsn)
    with eng.connect() as conn:
        rows = conn.execute(LIST_PRESETS, {"strategy_key": strategy_key}).mappings().all()
    return [str(row["name"]) for row in rows]


def get_saved_preset(dsn: str, strategy_key: str, name: str) -> dict[str, float] | None:
    bundle = get_saved_preset_bundle(dsn, strategy_key, name)
    if bundle is None:
        return None
    return bundle[0]


def get_saved_preset_bundle(
    dsn: str, strategy_key: str, name: str
) -> tuple[dict[str, float], list[dict[str, Any]] | None] | None:
    eng = sync_engine(dsn)
    with eng.connect() as conn:
        row = (
            conn.execute(GET_PRESET, {"strategy_key": strategy_key, "name": name})
            .mappings()
            .first()
        )
    if row is None:
        return None
    return parse_preset_payload(row["payload"])


def parse_preset_payload(
    payload: Any,
) -> tuple[dict[str, float], list[dict[str, Any]] | None]:
    """Weights plus optional extra-condition snapshot.

    Legacy payloads were a flat ``{coeff: float}`` map. New snapshots wrap
    ``weights`` and ``conditions``. ``conditions is None`` means the preset
    predates extra conditions and apply should leave the live rows alone.
    """
    if isinstance(payload, str):
        payload = json.loads(payload)
    if not isinstance(payload, dict):
        return {}, None
    conditions: list[dict[str, Any]] | None = None
    raw_weights: Any = payload
    if "weights" in payload or "conditions" in payload:
        raw_weights = payload.get("weights") or {}
        raw_conditions = payload.get("conditions")
        if isinstance(raw_conditions, list):
            conditions = [dict(item) for item in raw_conditions if isinstance(item, dict)]
        else:
            conditions = []
    out: dict[str, float] = {}
    if isinstance(raw_weights, dict):
        for key, value in raw_weights.items():
            try:
                out[str(key)] = float(value)
            except (TypeError, ValueError):
                continue
    return out, conditions


GET_BOARD_SETTINGS = text(
    """
    SELECT sweet_spot_ht1_start, sweet_spot_ht1_end,
           sweet_spot_ht2_start, sweet_spot_ht2_end,
           sweet_spot_include_injury, xg_margin, sweet_spot_min_price
    FROM board_settings
    WHERE id = 1
    """
)

UPSERT_BOARD_SETTINGS = text(
    """
    INSERT INTO board_settings (
        id,
        sweet_spot_ht1_start,
        sweet_spot_ht1_end,
        sweet_spot_ht2_start,
        sweet_spot_ht2_end,
        sweet_spot_include_injury,
        xg_margin,
        sweet_spot_min_price,
        updated_at
    )
    VALUES (
        1,
        :ht1_start,
        :ht1_end,
        :ht2_start,
        :ht2_end,
        :include_injury_time,
        :xg_margin,
        :min_next_goal_price,
        NOW()
    )
    ON CONFLICT (id) DO UPDATE SET
        sweet_spot_ht1_start = EXCLUDED.sweet_spot_ht1_start,
        sweet_spot_ht1_end = EXCLUDED.sweet_spot_ht1_end,
        sweet_spot_ht2_start = EXCLUDED.sweet_spot_ht2_start,
        sweet_spot_ht2_end = EXCLUDED.sweet_spot_ht2_end,
        sweet_spot_include_injury = EXCLUDED.sweet_spot_include_injury,
        xg_margin = EXCLUDED.xg_margin,
        sweet_spot_min_price = EXCLUDED.sweet_spot_min_price,
        updated_at = NOW()
    """
)


def _clamp_board_minute(value: Any, default: int) -> int:
    try:
        minute = int(value)
    except (TypeError, ValueError):
        minute = default
    return max(0, min(130, minute))


XG_MARGIN_MAX = 3.0
"""Largest xG margin the board accepts."""


def _clamp_xg_margin(value: Any) -> float:
    try:
        margin = float(value)
    except (TypeError, ValueError):
        margin = 0.0
    if margin != margin:  # NaN
        margin = 0.0
    return round(max(0.0, min(XG_MARGIN_MAX, margin)), 2)


SWEET_SPOT_MIN_PRICE_DEFAULT = 1.84
"""One more goal must pay at least this for a match to be in the sweet spot."""
SWEET_SPOT_MIN_PRICE_MAX = 20.0


def _clamp_min_price(value: Any) -> float:
    """0 (price rule off, clock windows only) or a decimal price 1.01-20.
    Same rule as ``kalchas_core.sweet_spot.clamp_min_price``."""
    try:
        price = float(value)
    except (TypeError, ValueError):
        return SWEET_SPOT_MIN_PRICE_DEFAULT
    if price != price or price <= 1.0:  # NaN, or off
        return 0.0
    return round(min(SWEET_SPOT_MIN_PRICE_MAX, price), 2)


def normalize_board_settings(fields: dict[str, Any] | None = None) -> dict[str, Any]:
    data = fields or {}
    ht1 = sorted(
        (
            _clamp_board_minute(data.get("ht1_start"), 28),
            _clamp_board_minute(data.get("ht1_end"), 44),
        )
    )
    ht2 = sorted(
        (
            _clamp_board_minute(data.get("ht2_start"), 72),
            _clamp_board_minute(data.get("ht2_end"), 88),
        )
    )
    return {
        "ht1_start": ht1[0],
        "ht1_end": ht1[1],
        "ht2_start": ht2[0],
        "ht2_end": ht2[1],
        "include_injury_time": bool(data.get("include_injury_time", False)),
        "xg_margin": _clamp_xg_margin(data.get("xg_margin", 0)),
        "min_next_goal_price": _clamp_min_price(
            data.get("min_next_goal_price", SWEET_SPOT_MIN_PRICE_DEFAULT)
        ),
    }


def get_board_settings(dsn: str) -> dict[str, Any]:
    defaults = normalize_board_settings()
    eng = sync_engine(dsn)
    with eng.connect() as conn:
        row = conn.execute(GET_BOARD_SETTINGS).mappings().first()
    if row is None:
        return defaults
    return normalize_board_settings(
        {
            "ht1_start": row["sweet_spot_ht1_start"],
            "ht1_end": row["sweet_spot_ht1_end"],
            "ht2_start": row["sweet_spot_ht2_start"],
            "ht2_end": row["sweet_spot_ht2_end"],
            "include_injury_time": row["sweet_spot_include_injury"],
            "xg_margin": row["xg_margin"],
            "min_next_goal_price": row["sweet_spot_min_price"],
        }
    )


def upsert_board_settings(dsn: str, fields: dict[str, Any]) -> dict[str, Any]:
    payload = normalize_board_settings(fields)
    eng = sync_engine(dsn)
    with eng.begin() as conn:
        conn.execute(UPSERT_BOARD_SETTINGS, payload)
    return payload


def upsert_saved_preset(
    dsn: str,
    strategy_key: str,
    name: str,
    payload: dict[str, Any],
) -> None:
    eng = sync_engine(dsn)
    with eng.begin() as conn:
        conn.execute(
            UPSERT_PRESET,
            {
                "strategy_key": strategy_key,
                "name": name,
                "payload": json.dumps(payload),
            },
        )


LIST_CONDITIONS = text(
    """
    SELECT id, strategy_slot, enabled, left_scope, left_metric, operator,
           right_kind, right_scope, right_metric, right_value, multiplier,
           right_offset, applies_to, sort_order
    FROM strategy_conditions
    ORDER BY strategy_slot, sort_order, id
    """
)

DELETE_SLOT_CONDITIONS = text(
    """
    DELETE FROM strategy_conditions
    WHERE strategy_slot = :slot
    """
)

INSERT_CONDITION = text(
    """
    INSERT INTO strategy_conditions (
        strategy_slot, enabled, left_scope, left_metric, operator,
        right_kind, right_scope, right_metric, right_value, multiplier,
        right_offset, applies_to, sort_order
    )
    VALUES (
        :slot, :enabled, :left_scope, :left_metric, :operator,
        :right_kind, :right_scope, :right_metric, :right_value, :multiplier,
        :right_offset, :applies_to, :sort_order
    )
    """
)


LIST_SLOT_CONDITIONS = text(
    """
    SELECT id, strategy_slot, enabled, left_scope, left_metric, operator,
           right_kind, right_scope, right_metric, right_value, multiplier,
           right_offset, applies_to, sort_order
    FROM strategy_conditions
    WHERE strategy_slot = :slot
    ORDER BY sort_order, id
    """
)


def _condition_out(row: Any) -> dict[str, Any]:
    return {
        "left_scope": str(row["left_scope"]),
        "left_metric": str(row["left_metric"]),
        "operator": str(row["operator"]),
        "right_kind": str(row["right_kind"] or "value"),
        "right_scope": str(row["right_scope"] or "opponent"),
        "right_metric": str(row["right_metric"] or ""),
        "right_value": float(row["right_value"] or 0),
        "multiplier": float(row["multiplier"] or 1),
        "enabled": bool(row["enabled"]),
        "offset": float(row.get("right_offset") or 0),
        "applies_to": str(row.get("applies_to") or "any"),
    }


def _slot_conditions(conn: Connection, slot: int) -> list[dict[str, Any]]:
    rows = conn.execute(LIST_SLOT_CONDITIONS, {"slot": slot}).mappings().all()
    return [_condition_out(r) for r in rows]


def list_strategy_conditions(dsn: str) -> dict[int, list[dict[str, Any]]]:
    eng = sync_engine(dsn)
    try:
        with eng.connect() as conn:
            rows = conn.execute(LIST_CONDITIONS).mappings().all()
    except Exception:  # noqa: BLE001 — table may be missing before migration 0015
        return {}
    out: dict[int, list[dict[str, Any]]] = {slot: [] for slot in KEY_BY_SLOT}
    for row in rows:
        slot = int(row["strategy_slot"])
        if slot not in KEY_BY_SLOT:
            continue
        out.setdefault(slot, []).append(_condition_out(row))
    return out


def replace_strategy_conditions(
    dsn: str, slot: int, rows: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    eng = sync_engine(dsn)
    with eng.begin() as conn:
        before = _slot_conditions(conn, slot)
        conn.execute(DELETE_SLOT_CONDITIONS, {"slot": slot})
        for index, row in enumerate(rows):
            conn.execute(
                INSERT_CONDITION,
                {
                    "slot": slot,
                    "enabled": bool(row.get("enabled", True)),
                    "left_scope": str(row["left_scope"]),
                    "left_metric": str(row["left_metric"]),
                    "operator": str(row["operator"]),
                    "right_kind": str(row.get("right_kind") or "value"),
                    "right_scope": row.get("right_scope"),
                    "right_metric": row.get("right_metric"),
                    "right_value": float(row.get("right_value") or 0),
                    "multiplier": float(row.get("multiplier") or 1),
                    "right_offset": float(row.get("offset") or 0),
                    "applies_to": str(row.get("applies_to") or "any"),
                    "sort_order": index,
                },
            )
        after = _slot_conditions(conn, slot)
        record_config_change(conn, kind="conditions", slot=slot, before=before, after=after)
    return after if slot in KEY_BY_SLOT else []
