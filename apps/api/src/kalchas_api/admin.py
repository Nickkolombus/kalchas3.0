"""Password-gated admin API for live strategy tuning."""

from __future__ import annotations

import csv
import io
import logging
import os
from datetime import UTC, datetime, timedelta, tzinfo
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, Response
from kalchas_core.alert_factors import CSV_COLUMNS, csv_row, factors_from_payload, pattern_summary
from kalchas_core.alert_outcomes import DEFAULT_RULES
from kalchas_core.conditions import condition_catalog, prepare_extra_conditions
from kalchas_core.cooldown import DEFAULT_BASE_COOLDOWN, DEFAULT_BYPASS_DELTA
from kalchas_core.runner import DEFAULT_THRESHOLDS
from kalchas_core.weights import BUILTIN_PRESETS, REGISTRY, STRATEGY_INFO, WeightSet, spec_for
from kalchas_db.settings import KEY_BY_SLOT, SLOT_BY_KEY
from pydantic import BaseModel, Field

from kalchas_api.admin_auth import (
    COOKIE_NAME,
    admin_configured,
    clear_session_cookie,
    password_matches,
    require_admin,
    set_session_cookie,
    token_valid,
)

router = APIRouter(prefix="/api/admin", tags=["admin"])
logger = logging.getLogger("kalchas.api.admin")


class OverBetSettingsIn(BaseModel):
    first_half_mode: str = Field(pattern="^(ft_o15|ht_o05)$")


class LoginIn(BaseModel):
    password: str


class ThresholdIn(BaseModel):
    slot: int
    threshold: float
    cooldown_minutes: int = Field(ge=0, le=90)
    cooldown_bypass_delta: float | None = None
    enabled: bool = True
    max_fire_minute: int | None = Field(default=None, ge=1, le=130)
    max_fire_minute_1h: int | None = Field(default=None, ge=1, le=60)
    once_per_half: bool | None = None
    """None keeps the stored setting."""
    post_alerts: bool | None = None
    """False records alerts without posting them. None keeps the stored setting."""
    send_tips: bool | None = None
    """False keeps this strategy's alerts out of the BFbot tips.csv. None keeps it."""
    tips_min_price: float | None = Field(default=None, ge=0, le=100)
    """Lowest live price a BACK tip goes to tips.csv at; 0 (or 1 and below) means any
    price. None keeps the stored setting."""
    board_min_pct: float | None = Field(default=None, ge=0, le=100)
    """1H goal: the board shows its "1H goal" pill from this chance (%); 0 means
    the default (80). None keeps the stored setting."""


class ThresholdsPut(BaseModel):
    items: list[ThresholdIn]


class RuleIn(BaseModel):
    slot: int
    success_window_minutes: int = Field(ge=0, le=999)
    expiration_buffer_minutes: int = Field(ge=0, le=30)
    infinite_ttl: bool
    team_specific: bool
    expire_at_half_end: bool = False
    enabled: bool = True
    market: str | None = Field(default=None, pattern="^(goal|avoid_defeat)$")
    """What alerts settle on. None keeps the stored setting."""


class RulesPut(BaseModel):
    items: list[RuleIn]


class WeightIn(BaseModel):
    strategy: str
    key: str
    value: float


class WeightResetIn(BaseModel):
    strategy: str
    key: str | None = None


class WeightPresetIn(BaseModel):
    strategy: str
    preset: str


class WeightPresetSaveIn(BaseModel):
    strategy: str
    name: str
    weights: dict[str, float] = Field(default_factory=dict)
    conditions: list[dict[str, Any]] = Field(default_factory=list)


class WeightPreviewIn(BaseModel):
    strategy: str
    weights: dict[str, float] = Field(default_factory=dict)
    match_id: str | None = None
    conditions: list[dict[str, Any]] | None = None


class ConditionsPut(BaseModel):
    strategy: str
    conditions: list[dict[str, Any]] = Field(default_factory=list)


class VariousIn(BaseModel):
    ht1_start: int = Field(ge=0, le=130)
    ht1_end: int = Field(ge=0, le=130)
    ht2_start: int = Field(ge=0, le=130)
    ht2_end: int = Field(ge=0, le=130)
    include_injury_time: bool = False
    xg_margin: float = Field(0.0, ge=0, le=3)
    """xG must be at least this far above a team's goals to show in white on the board."""
    min_next_goal_price: float = Field(1.84, ge=0, le=20)
    """Sweet spot: one more goal must pay at least this (0 = clock windows only)."""


class DiscordSettingsIn(BaseModel):
    free_channel_id: str | None = None
    paid_channel_id: str | None = None
    free_enabled: bool = True
    paid_enabled: bool = True


def _dsn() -> str:
    dsn = os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL")
    if not dsn:
        raise HTTPException(status_code=503, detail="DATABASE_URL required")
    return dsn


def _rule_lookup() -> dict[int, Any]:
    return {r.strategy_slot: r for r in DEFAULT_RULES}


@router.post("/login")
def login(body: LoginIn, response: Response) -> dict[str, bool]:
    if not admin_configured():
        raise HTTPException(status_code=503, detail="ADMIN_PASSWORD is not set")
    if not password_matches(body.password):
        raise HTTPException(status_code=401, detail="invalid password")
    set_session_cookie(response)
    return {"ok": True}


@router.post("/logout")
def logout(response: Response) -> dict[str, bool]:
    clear_session_cookie(response)
    return {"ok": True}


@router.get("/session")
def session(request: Request) -> dict[str, bool]:
    if not admin_configured():
        return {"ok": False, "configured": False}
    return {"ok": token_valid(request.cookies.get(COOKIE_NAME)), "configured": True}


@router.get("/config")
def admin_config(request: Request) -> dict[str, Any]:
    require_admin(request)
    from kalchas_core.sweet_spot import SweetSpotWindows
    from kalchas_db.discord_settings import DEFAULTS as DISCORD_DEFAULTS
    from kalchas_db.discord_settings import get_discord_settings
    from kalchas_db.settings import (
        get_board_settings,
        list_admin_rules,
        list_saved_presets,
        list_strategy_conditions,
        list_thresholds,
        list_weight_overrides,
    )

    dsn = _dsn()
    try:
        stored_th = list_thresholds(dsn)
        stored_w = list_weight_overrides(dsn)
        stored_rules = list_admin_rules(dsn)
        list_saved_names = {key: list_saved_presets(dsn, key) for key in KEY_BY_SLOT.values()}
        try:
            stored_conditions = list_strategy_conditions(dsn)
        except Exception:  # noqa: BLE001 — missing table must not block admin
            stored_conditions = {}
        try:
            various = get_board_settings(dsn)
        except Exception:  # noqa: BLE001 — missing table must not block admin
            various = SweetSpotWindows().as_dict()
        try:
            discord = get_discord_settings(dsn)
        except Exception:  # noqa: BLE001 — missing table must not block admin
            discord = dict(DISCORD_DEFAULTS)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"settings unavailable: {exc}") from exc

    weights = WeightSet.from_overrides(stored_w)
    rules_by_slot = {int(r["strategy_slot"]): r for r in stored_rules}
    defaults = _rule_lookup()
    strategies = []
    for slot, key in KEY_BY_SLOT.items():
        info = STRATEGY_INFO.get(key)
        row = rules_by_slot.get(slot)
        fallback = defaults.get(slot)
        strategies.append(
            {
                "slot": slot,
                "key": key,
                "name": info.name if info else key,
                "short": info.short if info else f"S{slot}",
                "equation": info.equation if info else "",
                "blurb": info.blurb if info else "",
                "threshold": float(stored_th.get(slot, DEFAULT_THRESHOLDS.get(slot, 0.0))),
                "cooldown_minutes": int(
                    (row or {}).get("cooldown_minutes") or DEFAULT_BASE_COOLDOWN
                ),
                "cooldown_bypass_delta": (
                    float(row["cooldown_bypass_delta"])
                    if row and row.get("cooldown_bypass_delta") is not None
                    else DEFAULT_BYPASS_DELTA.get(slot)
                ),
                "enabled": bool(row["enabled"]) if row else True,
                "success_window_minutes": int(
                    (row or {}).get("success_window_minutes")
                    or (fallback.success_window_minutes if fallback else 20)
                ),
                "expiration_buffer_minutes": int(
                    (row or {}).get("expiration_buffer_minutes")
                    or (fallback.expiration_buffer_minutes if fallback else 2)
                ),
                "infinite_ttl": bool(
                    row["infinite_ttl"] if row else (fallback.infinite_ttl if fallback else False)
                ),
                "team_specific": bool(
                    row["team_specific"] if row else (fallback.team_specific if fallback else False)
                ),
                "expire_at_half_end": bool(
                    row["expire_at_half_end"]
                    if row and row.get("expire_at_half_end") is not None
                    else False
                ),
                "max_fire_minute": (
                    int(row["max_fire_minute"])
                    if row and row.get("max_fire_minute") is not None
                    else None
                ),
                "max_fire_minute_1h": (
                    int(row["max_fire_minute_1h"])
                    if row and row.get("max_fire_minute_1h") is not None
                    else None
                ),
                "once_per_half": bool((row or {}).get("once_per_half")),
                "market": str(
                    (row or {}).get("market") or (fallback.market if fallback else "goal")
                ),
                "post_alerts": bool((row or {}).get("post_alerts", True)),
                "send_tips": bool((row or {}).get("send_tips", True)),
                "tips_min_price": (row or {}).get("tips_min_price"),
                "board_min_pct": (row or {}).get("board_min_pct"),
                "weights": weights.describe(key),
                "presets": list(BUILTIN_PRESETS.get(key, {}).keys()),
                "saved_presets": list_saved_names.get(key, []),
                "conditions": list(stored_conditions.get(slot) or []),
            }
        )
    return {
        "strategies": strategies,
        "various": various,
        "discord": discord,
        "condition_catalog": condition_catalog(),
    }


@router.put("/thresholds")
def put_thresholds(request: Request, body: ThresholdsPut) -> dict[str, bool]:
    require_admin(request)
    from kalchas_db.settings import list_admin_rules, update_admin_rule, upsert_thresholds

    dsn = _dsn()
    stored = {int(r["strategy_slot"]): r for r in list_admin_rules(dsn)}
    defaults = _rule_lookup()
    values: dict[int, float] = {}
    for item in body.items:
        if item.slot not in KEY_BY_SLOT:
            continue
        values[item.slot] = float(item.threshold)
        current = stored.get(item.slot)
        fallback = defaults.get(item.slot)
        update_admin_rule(
            dsn,
            item.slot,
            {
                "success_window_minutes": int(
                    (current or {}).get("success_window_minutes")
                    or (fallback.success_window_minutes if fallback else 20)
                ),
                "expiration_buffer_minutes": int(
                    (current or {}).get("expiration_buffer_minutes")
                    or (fallback.expiration_buffer_minutes if fallback else 2)
                ),
                "infinite_ttl": bool(
                    (current or {}).get("infinite_ttl")
                    if current
                    else (fallback.infinite_ttl if fallback else False)
                ),
                "team_specific": bool(
                    (current or {}).get("team_specific")
                    if current
                    else (fallback.team_specific if fallback else False)
                ),
                "expire_at_half_end": bool(
                    (current or {}).get("expire_at_half_end") if current else False
                ),
                "enabled": item.enabled,
                "cooldown_minutes": item.cooldown_minutes,
                "cooldown_bypass_delta": item.cooldown_bypass_delta,
                "max_fire_minute": item.max_fire_minute,
                "max_fire_minute_1h": item.max_fire_minute_1h,
                "once_per_half": (
                    bool((current or {}).get("once_per_half"))
                    if item.once_per_half is None
                    else item.once_per_half
                ),
                "market": (current or {}).get("market")
                or (fallback.market if fallback else "goal"),
                "post_alerts": (
                    bool((current or {}).get("post_alerts", True))
                    if item.post_alerts is None
                    else item.post_alerts
                ),
                "send_tips": (
                    bool((current or {}).get("send_tips", True))
                    if item.send_tips is None
                    else item.send_tips
                ),
                "tips_min_price": (
                    (current or {}).get("tips_min_price")
                    if item.tips_min_price is None
                    else item.tips_min_price
                ),
                "board_min_pct": (
                    (current or {}).get("board_min_pct")
                    if item.board_min_pct is None
                    else item.board_min_pct
                ),
            },
        )
    upsert_thresholds(dsn, values)
    from kalchas_api.runtime import clear_board_tuning_cache

    clear_board_tuning_cache()
    return {"ok": True}


@router.put("/rules")
def put_rules(request: Request, body: RulesPut) -> dict[str, bool]:
    require_admin(request)
    from kalchas_db.settings import list_admin_rules, update_admin_rule

    dsn = _dsn()
    stored = {int(r["strategy_slot"]): r for r in list_admin_rules(dsn)}
    for item in body.items:
        current = stored.get(item.slot) or {}
        updated = update_admin_rule(
            dsn,
            item.slot,
            {
                "success_window_minutes": item.success_window_minutes,
                "expiration_buffer_minutes": item.expiration_buffer_minutes,
                "infinite_ttl": item.infinite_ttl,
                "team_specific": item.team_specific,
                "expire_at_half_end": item.expire_at_half_end,
                "enabled": item.enabled,
                "cooldown_minutes": int(current.get("cooldown_minutes") or DEFAULT_BASE_COOLDOWN),
                "cooldown_bypass_delta": current.get("cooldown_bypass_delta"),
                "max_fire_minute": current.get("max_fire_minute"),
                "max_fire_minute_1h": current.get("max_fire_minute_1h"),
                "once_per_half": bool(current.get("once_per_half")),
                "market": item.market or current.get("market") or "goal",
                "post_alerts": bool(current.get("post_alerts", True)),
                "send_tips": bool(current.get("send_tips", True)),
                "tips_min_price": current.get("tips_min_price"),
                "board_min_pct": current.get("board_min_pct"),
            },
        )
        if updated is None:
            raise HTTPException(
                status_code=404, detail=f"No strategy_rules row for slot {item.slot}"
            )
    from kalchas_api.runtime import clear_board_tuning_cache

    clear_board_tuning_cache()
    return {"ok": True}


@router.put("/weights")
def put_weight(request: Request, body: WeightIn) -> dict[str, Any]:
    require_admin(request)
    spec = spec_for(body.strategy, body.key)
    if spec is None or body.strategy not in REGISTRY:
        raise HTTPException(status_code=400, detail=f"unknown weight {body.strategy}.{body.key}")
    from kalchas_db.settings import list_weight_overrides, upsert_weight

    dsn = _dsn()
    upsert_weight(dsn, body.strategy, body.key, spec.clamp(body.value))
    from kalchas_api.runtime import clear_board_tuning_cache

    clear_board_tuning_cache()
    weights = WeightSet.from_overrides(list_weight_overrides(dsn))
    return {"ok": True, "weights": weights.describe(body.strategy)}


@router.post("/weights/reset")
def reset_weight(request: Request, body: WeightResetIn) -> dict[str, Any]:
    require_admin(request)
    if body.strategy not in REGISTRY:
        raise HTTPException(status_code=400, detail=f"unknown strategy {body.strategy}")
    from kalchas_db.settings import list_weight_overrides, reset_weights

    dsn = _dsn()
    count = reset_weights(dsn, body.strategy, body.key)
    from kalchas_api.runtime import clear_board_tuning_cache

    clear_board_tuning_cache()
    weights = WeightSet.from_overrides(list_weight_overrides(dsn))
    return {"ok": True, "reset_count": count, "weights": weights.describe(body.strategy)}


@router.post("/weights/preset")
def apply_preset(request: Request, body: WeightPresetIn) -> dict[str, Any]:
    require_admin(request)
    if body.strategy not in REGISTRY:
        raise HTTPException(status_code=400, detail=f"unknown strategy {body.strategy}")
    from kalchas_db.settings import (
        get_saved_preset_bundle,
        list_weight_overrides,
        replace_strategy_conditions,
        replace_weights,
    )

    dsn = _dsn()
    builtin = BUILTIN_PRESETS.get(body.strategy) or {}
    conditions = None
    if body.preset in builtin:
        values = dict(builtin[body.preset])
    else:
        saved = get_saved_preset_bundle(dsn, body.strategy, body.preset)
        if saved is None:
            raise HTTPException(status_code=400, detail=f"unknown preset {body.preset}")
        values, conditions = saved
    replace_weights(dsn, body.strategy, _clamp_weight_map(body.strategy, values))
    if conditions is not None:
        slot = SLOT_BY_KEY.get(body.strategy)
        if slot is not None:
            replace_strategy_conditions(dsn, slot, prepare_extra_conditions(conditions))
    from kalchas_api.runtime import clear_board_tuning_cache

    clear_board_tuning_cache()
    weights = WeightSet.from_overrides(list_weight_overrides(dsn))
    from kalchas_db.settings import list_strategy_conditions

    slot = SLOT_BY_KEY.get(body.strategy)
    return {
        "ok": True,
        "weights": weights.describe(body.strategy),
        "conditions": list(list_strategy_conditions(dsn).get(slot) or []) if slot else [],
    }


def _clamp_weight_map(strategy: str, raw: dict[str, float]) -> dict[str, float]:
    out: dict[str, float] = {}
    for key, value in raw.items():
        spec = spec_for(strategy, key)
        if spec is None:
            continue
        try:
            out[key] = spec.clamp(float(value))
        except (TypeError, ValueError):
            continue
    return out


def _preset_name(name: str) -> str:
    cleaned = " ".join((name or "").split())
    if len(cleaned) < 2 or len(cleaned) > 40:
        raise HTTPException(status_code=400, detail="preset name must be 2-40 characters")
    return cleaned


@router.post("/weights/preset/save")
def save_preset(request: Request, body: WeightPresetSaveIn) -> dict[str, Any]:
    require_admin(request)
    if body.strategy not in REGISTRY:
        raise HTTPException(status_code=400, detail=f"unknown strategy {body.strategy}")
    name = _preset_name(body.name)
    builtin = BUILTIN_PRESETS.get(body.strategy) or {}
    if name.lower() in {item.lower() for item in builtin}:
        raise HTTPException(status_code=400, detail="that name is a built-in preset")
    values = _clamp_weight_map(body.strategy, body.weights)
    if not values:
        raise HTTPException(status_code=400, detail="no valid weights to save")
    try:
        extra = prepare_extra_conditions(body.conditions)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    from kalchas_db.settings import (
        list_saved_presets,
        list_weight_overrides,
        replace_strategy_conditions,
        replace_weights,
        upsert_saved_preset,
    )

    dsn = _dsn()
    upsert_saved_preset(
        dsn,
        body.strategy,
        name,
        {"weights": values, "conditions": extra},
    )
    replace_weights(dsn, body.strategy, values)
    slot = SLOT_BY_KEY.get(body.strategy)
    if slot is not None:
        replace_strategy_conditions(dsn, slot, extra)
    from kalchas_api.runtime import clear_board_tuning_cache

    clear_board_tuning_cache()
    weights = WeightSet.from_overrides(list_weight_overrides(dsn))
    return {
        "ok": True,
        "name": name,
        "weights": weights.describe(body.strategy),
        "saved_presets": list_saved_presets(dsn, body.strategy),
        "conditions": extra,
    }


@router.post("/preview")
def preview_weights(request: Request, body: WeightPreviewIn) -> dict[str, Any]:
    require_admin(request)
    if body.strategy not in REGISTRY:
        raise HTTPException(status_code=400, detail=f"unknown strategy {body.strategy}")
    from kalchas_api.preview import preview_live_matches

    overlay = _clamp_weight_map(body.strategy, body.weights)
    dsn = _dsn()
    extra = None
    if body.conditions is not None:
        try:
            extra = prepare_extra_conditions(body.conditions)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        matches = preview_live_matches(
            dsn,
            strategy_key=body.strategy,
            overlay=overlay,
            match_id=body.match_id,
            conditions_overlay=extra,
        )
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"preview unavailable: {exc}") from exc
    return {"strategy": body.strategy, "matches": matches}


@router.put("/conditions")
def put_conditions(request: Request, body: ConditionsPut) -> dict[str, Any]:
    require_admin(request)
    if body.strategy not in REGISTRY or body.strategy not in SLOT_BY_KEY:
        raise HTTPException(status_code=400, detail=f"unknown strategy {body.strategy}")
    try:
        extra = prepare_extra_conditions(body.conditions)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    from kalchas_db.settings import replace_strategy_conditions

    dsn = _dsn()
    stored = replace_strategy_conditions(dsn, SLOT_BY_KEY[body.strategy], extra)
    from kalchas_api.runtime import clear_board_tuning_cache

    clear_board_tuning_cache()
    return {"ok": True, "conditions": stored}


def _parse_results_window(since: str | None, until: str | None) -> tuple[datetime, datetime]:
    now = datetime.now(UTC)
    if since:
        start = datetime.fromisoformat(since.replace("Z", "+00:00"))
    else:
        start = now - timedelta(days=7)
    if until:
        end = datetime.fromisoformat(until.replace("Z", "+00:00"))
        if len(until) <= 10:
            end = end + timedelta(days=1)
    else:
        end = now + timedelta(days=1)
    if start.tzinfo is None:
        start = start.replace(tzinfo=UTC)
    if end.tzinfo is None:
        end = end.replace(tzinfo=UTC)
    return start, end


def _json_object(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    return {}


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _result_item(row: dict[str, Any]) -> dict[str, Any]:
    payload = _json_object(row.get("payload"))
    detail = _json_object(row.get("detail"))
    return {
        "id": int(row["id"]),
        "match_id": str(row["match_id"]),
        "strategy": str(row["strategy_key"]),
        "slot": int(row["strategy_slot"]),
        "team": str(row["team"]) if row.get("team") else None,
        "value": float(row["value"]),
        "minute": int(row["minute"]),
        "score": str(row["score"]) if row.get("score") else None,
        "home_team": str(row["home_team"]) if row.get("home_team") else None,
        "away_team": str(row["away_team"]) if row.get("away_team") else None,
        "league": payload.get("league") or detail.get("league"),
        "state": str(row["state"]) if row.get("state") else "Monitoring",
        "created_at": _iso(row.get("created_at")),
        "evaluated_at": _iso(row.get("evaluated_at")),
        "settle_score": detail.get("settle_score"),
        "settle_minute": detail.get("settle_minute"),
        "live": bool(row.get("live")),
        "over_bet": _over_item(row, payload),
        "factors": factors_from_payload(
            payload,
            strategy=str(row["strategy_key"]),
            team=str(row["team"]) if row.get("team") else None,
            minute=int(row["minute"]),
            score=str(row["score"]) if row.get("score") else None,
        ),
    }


def _over_item(row: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any] | None:
    """The alert's Over bets: graded at full time when ``alert_over_bets`` has the
    row, else as stamped at fire (``won`` None). ``return`` is a 1-unit stake at
    the stored price, no commission."""
    from kalchas_core.over_bet import VARIANT_LABELS, bet_return

    graded = _json_object(row.get("over_bets"))
    stamped = _json_object(payload.get("over_bet"))
    if graded:
        bets, primary = graded, row.get("over_primary") or stamped.get("primary")
    elif stamped:
        bets, primary = _json_object(stamped.get("bets")), stamped.get("primary")
    else:
        return None
    out: dict[str, dict[str, Any]] = {}
    for variant, bet in bets.items():
        if not isinstance(bet, dict):
            continue
        out[str(variant)] = {
            "name": VARIANT_LABELS.get(str(variant), str(variant)),
            "label": bet.get("label"),
            "price": bet.get("price"),
            "won": bet.get("won"),
            "return": bet_return(bet.get("price"), bet.get("won")),
        }
    chosen = out.get(str(primary)) or {}
    return {"primary": primary, "graded": bool(graded), **chosen, "bets": out}


def _over_summary(**filters: Any) -> list[dict[str, Any]]:
    """Per bet variant over the filtered alerts; empty if the table is not there yet."""
    from kalchas_core.over_bet import VARIANT_LABELS
    from kalchas_db.over_bets import over_bet_summary_sync

    try:
        rows = over_bet_summary_sync(_dsn(), **filters)
    except Exception:
        logger.exception("over-bet summary failed")
        return []
    for row in rows:
        row["name"] = VARIANT_LABELS.get(row["variant"], row["variant"])
        row["hit_rate"] = row["won"] / row["graded"] if row["graded"] else None
        row["roi"] = row["profit"] / row["priced"] if row["priced"] else None
    return rows


@router.get("/over-bet/settings")
def get_over_bet_settings(request: Request) -> dict[str, Any]:
    require_admin(request)
    from kalchas_db.over_bets import get_settings_sync

    try:
        return get_settings_sync(_dsn())
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"settings unavailable: {exc}") from exc


@router.put("/over-bet/settings")
def put_over_bet_settings(request: Request, body: OverBetSettingsIn) -> dict[str, Any]:
    """Which Over bet first-half alerts show from now on. Earlier alerts keep theirs."""
    require_admin(request)
    from kalchas_db.over_bets import set_first_half_mode_sync

    return set_first_half_mode_sync(_dsn(), body.first_half_mode)


@router.get("/results")
def admin_results(
    request: Request,
    since: str | None = None,
    until: str | None = None,
    strategy: list[str] | None = Query(default=None),
    state: str | None = None,
    team: str | None = None,
    league: str | None = None,
    limit: int = Query(default=100, ge=1, le=2000),
    offset: int = Query(default=0, ge=0),
    patterns: bool = True,
) -> dict[str, Any]:
    require_admin(request)
    start, end = _parse_results_window(since, until)
    keys = [item for item in (strategy or []) if item]
    try:
        display, summary = _load_results(
            since=start,
            until=end,
            strategies=keys,
            state=state,
            team=team,
            league=league,
            limit=limit,
            offset=offset,
        )
        pattern_src = display
        if patterns and offset == 0 and limit < 2000:
            pattern_src, _ = _load_results(
                since=start,
                until=end,
                strategies=keys,
                state=state,
                team=team,
                league=league,
                limit=2000,
                offset=0,
            )
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"results unavailable: {exc}") from exc
    settled = int(summary["confirmed"]) + int(summary["expired"])
    hit_rate = (int(summary["confirmed"]) / settled) if settled else None
    over = _over_summary(
        since=start,
        until=end,
        strategies=keys or None,
        state=state or None,
        team=team or None,
        league=league or None,
    )
    return {
        "since": start.isoformat(),
        "until": end.isoformat(),
        "summary": {**summary, "hit_rate": hit_rate, "over_bets": over},
        "patterns": pattern_summary(pattern_src) if patterns else [],
        "items": display,
    }


def _load_results(
    *,
    since: datetime,
    until: datetime,
    strategies: list[str],
    state: str | None,
    team: str | None,
    league: str | None,
    limit: int,
    offset: int,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    from kalchas_db.alerts import list_alert_results_sync

    rows, summary = list_alert_results_sync(
        _dsn(),
        since=since,
        until=until,
        strategies=strategies or None,
        state=state or None,
        team=team or None,
        league=league or None,
        limit=limit,
        offset=offset,
    )
    return [_result_item(row) for row in rows], summary


OVER_CSV_COLUMNS: tuple[str, ...] = (
    "over_bet",
    "over_price",
    "over_won",
    "ft_o05_price",
    "ft_o05_won",
    "ft_o15_price",
    "ft_o15_won",
    "ht_o05_price",
    "ht_o05_won",
)


def _over_csv(over: Any) -> dict[str, Any]:
    if not isinstance(over, dict):
        return {}

    def won(value: Any) -> str:
        return "" if value is None else ("1" if value else "0")

    row: dict[str, Any] = {
        "over_bet": over.get("label") or "",
        "over_price": over.get("price") if over.get("price") is not None else "",
        "over_won": won(over.get("won")),
    }
    for variant, bet in (over.get("bets") or {}).items():
        row[f"{variant}_price"] = bet.get("price") if bet.get("price") is not None else ""
        row[f"{variant}_won"] = won(bet.get("won"))
    return row


@router.get("/results.csv")
def admin_results_csv(
    request: Request,
    since: str | None = None,
    until: str | None = None,
    strategy: list[str] | None = Query(default=None),
    state: str | None = None,
    team: str | None = None,
    league: str | None = None,
) -> Response:
    require_admin(request)
    start, end = _parse_results_window(since, until)
    keys = [item for item in (strategy or []) if item]
    try:
        items, _summary = _load_results(
            since=start,
            until=end,
            strategies=keys,
            state=state,
            team=team,
            league=league,
            limit=2000,
            offset=0,
        )
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"results unavailable: {exc}") from exc
    buf = io.StringIO()
    writer = csv.DictWriter(
        buf, fieldnames=[*CSV_COLUMNS, *OVER_CSV_COLUMNS], extrasaction="ignore"
    )
    writer.writeheader()
    for item in items:
        writer.writerow({**csv_row(item), **_over_csv(item.get("over_bet"))})
    return Response(
        content=buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=kalchas-results.csv"},
    )


@router.get("/visitors")
def admin_visitors(
    request: Request,
    days: int = Query(default=7, ge=1, le=30),
    humans: bool = True,
    tz: str = "UTC",
) -> dict[str, Any]:
    """Visit log plus a per-day rollup over the last `days` local calendar days.

    `tz` is the admin's own IANA zone so "a day" means their day. `humans`
    hides visits the bot filter rejects; the daily rows still count them under
    ``filtered``.
    """
    require_admin(request)
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    from kalchas_api.visitors import daily_summary, visit_item

    zone: tzinfo
    try:
        zone = ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError):
        zone, tz = UTC, "UTC"
    today = datetime.now(zone).date()
    first_day = today - timedelta(days=days - 1)
    start = datetime.combine(first_day, datetime.min.time(), tzinfo=zone)
    end = datetime.now(UTC) + timedelta(minutes=1)
    from kalchas_db.visits import list_visits

    dsn = _dsn()
    try:
        rows = list_visits(dsn, since=start, until=end)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"visitors unavailable: {exc}") from exc
    everything = [visit_item(row) for row in rows]
    shown = [item for item in everything if item["likely_human"] or not humans]
    human_items = [item for item in everything if item["likely_human"]]
    return {
        "since": start.isoformat(),
        "tz": tz,
        "humans_only": humans,
        "summary": {
            "visits": len(everything),
            "human_visits": len(human_items),
            "human_visitors": len({item["visitor_id"] for item in human_items}),
            "filtered": len(everything) - len(human_items),
        },
        "daily": daily_summary(everything, tz=zone, start=first_day, end=today, humans_only=humans),
        "items": shown[:2000],
    }


INSIGHT_ROW_LIMIT = 20000


def _strategy_keys() -> list[str]:
    return [KEY_BY_SLOT[slot] for slot in sorted(KEY_BY_SLOT)]


def _strategy_names(keys: list[str]) -> dict[str, str]:
    names = {}
    for key in keys:
        info = STRATEGY_INFO.get(key)
        names[key] = info.short if info else key
    return names


def _load_insight_alerts(start: datetime, end: datetime) -> list[dict[str, Any]]:
    from kalchas_db.alerts import list_alert_results_sync

    rows, _summary = list_alert_results_sync(
        _dsn(), since=start, until=end, limit=INSIGHT_ROW_LIMIT, offset=0
    )
    return [_result_item(row) for row in rows]


def _load_insight_visits(start: datetime, end: datetime) -> list[dict[str, Any]]:
    from kalchas_db.visits import list_visits

    from kalchas_api.visitors import visit_item

    return [
        visit_item(row)
        for row in list_visits(_dsn(), since=start, until=end, limit=INSIGHT_ROW_LIMIT)
    ]


def _load_posts(start: datetime, end: datetime) -> list[dict[str, Any]]:
    """Posts for the visitor timeline, labelled; empty when they can't be read."""
    from kalchas_api.insights import POST_KIND_ROWS

    try:
        from kalchas_db.visits import list_posts

        rows = list_posts(_dsn(), since=start, until=end)
    except Exception:
        logger.debug("timeline posts unavailable", exc_info=True)
        return []
    # Full names: the short ones are board column symbols ("K", "↺").
    names = {key: info.name for key, info in STRATEGY_INFO.items()}
    out = []
    for row in rows:
        if row["kind"] == "alert":
            teams = (
                f"{row['home_team']} v {row['away_team']}"
                if row.get("home_team") and row.get("away_team")
                else "Alert"
            )
            strategy = names.get(row.get("strategy_key") or "", "")
            label = f"{teams} · {strategy}" if strategy else teams
        else:
            label = POST_KIND_ROWS.get(row["kind"], row["kind"])
        out.append({**row, "label": label})
    return out


def _live_now() -> int | None:
    try:
        from kalchas_db.presence import get_live_presence

        return int(get_live_presence(_dsn())["count"])
    except Exception:  # noqa: BLE001 — a missing count must not break the page
        return None


def _window_or_422(
    days: int | None, since: str | None, until: str | None, zone: tzinfo, max_days: int
):
    from kalchas_api.insights import window_from_params

    try:
        return window_from_params(days=days, since=since, until=until, zone=zone, max_days=max_days)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"bad date: {exc}") from exc


@router.get("/insights/results")
def results_insights_route(
    request: Request,
    days: int | None = Query(default=7, ge=1, le=400),
    since: str | None = None,
    until: str | None = None,
    tz: str = "UTC",
    strategy: list[str] | None = Query(default=None),
) -> dict[str, Any]:
    """Results page: KPIs vs the previous period, scorecard, trend, slices."""
    require_admin(request)
    from kalchas_api.insights import resolve_zone, results_insights

    zone, tz = resolve_zone(tz)
    window = _window_or_422(days, since, until, zone, 400)
    load_from = min(window.previous().start, window.widen_to(14).start)
    try:
        rows = _load_insight_alerts(load_from, window.end)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"results unavailable: {exc}") from exc
    body = results_insights(
        rows,
        window=window,
        known_keys=_strategy_keys(),
        selected=[item for item in (strategy or []) if item],
    )
    body["tz"] = tz
    body["names"] = _strategy_names([row["strategy"] for row in body["by_strategy"]])
    return body


@router.get("/insights/visitors")
def visitors_insights_route(
    request: Request,
    days: int | None = Query(default=7, ge=1, le=30),
    since: str | None = None,
    until: str | None = None,
    tz: str = "UTC",
) -> dict[str, Any]:
    """Visitors page: KPIs vs the previous period, traffic, funnel, sources."""
    require_admin(request)
    from kalchas_db.visits import RETENTION_DAYS

    from kalchas_api.insights import parse_time, resolve_zone, visitors_insights

    zone, tz = resolve_zone(tz)
    window = _window_or_422(days, since, until, zone, RETENTION_DAYS)
    load_from = min(window.previous().start, window.widen_to(14).start)
    try:
        items = _load_insight_visits(load_from, window.end)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"visitors unavailable: {exc}") from exc
    now = datetime.now(UTC)
    body = visitors_insights(
        items,
        window=window,
        retained_since=now - timedelta(days=RETENTION_DAYS),
        live_now=_live_now(),
        posts=_load_posts(window.start, window.end),
        now=now,
    )
    from kalchas_api.match_names import fill_missing_names

    fill_missing_names(body["matches"], zone, dsn=_dsn())
    log = [item for item in items if window.contains(parse_time(item["first_seen"]))]
    log.sort(key=lambda item: item["last_seen"], reverse=True)
    body["log"] = log[:400]
    body["tz"] = tz
    return body


@router.get("/insights/overview")
def overview_insights_route(request: Request, tz: str = "UTC") -> dict[str, Any]:
    """Overview page: today vs yesterday, per-strategy today, and what needs a look."""
    require_admin(request)
    from kalchas_api.insights import (
        Window,
        alert_stats,
        daily_hits,
        daily_visitors,
        parse_time,
        resolve_zone,
        source_spikes,
        strategy_drift,
        tips_health,
        visit_stats,
    )

    zone, tz = resolve_zone(tz)
    today = datetime.now(zone).date()
    day = Window(today, today, zone)
    yday = day.previous()
    fortnight = day.widen_to(14)
    month = day.widen_to(30)
    try:
        rows = _load_insight_alerts(day.widen_to(37).start, day.end)
        visits = _load_insight_visits(fortnight.start, day.end)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"overview unavailable: {exc}") from exc

    def alerts_in(w: Window, key: str | None = None) -> list[dict[str, Any]]:
        return [
            row
            for row in rows
            if (key is None or row["strategy"] == key) and w.contains(parse_time(row["created_at"]))
        ]

    def humans_in(w: Window) -> list[dict[str, Any]]:
        return [
            item
            for item in visits
            if item["likely_human"] and w.contains(parse_time(item["first_seen"]))
        ]

    keys = _strategy_keys()
    names = _strategy_names(keys)
    attention = strategy_drift(rows, today=today, zone=zone, keys=keys, names=names)
    attention += source_spikes(visits, today=today, zone=zone)
    try:
        from kalchas_db.tips_export import get_settings_sync

        attention.append(tips_health(get_settings_sync(_dsn()), now=datetime.now(UTC)))
    except Exception:  # tips table missing must not break the page
        logging.getLogger(__name__).debug("tips health unavailable", exc_info=True)
    return {
        "tz": tz,
        "date": today.isoformat(),
        "names": names,
        "results": {
            "today": alert_stats(alerts_in(day)),
            "yesterday": alert_stats(alerts_in(yday)),
        },
        "visitors": {
            "today": visit_stats(humans_in(day)),
            "yesterday": visit_stats(humans_in(yday)),
        },
        "live_now": _live_now(),
        "strategies": [
            {
                "strategy": key,
                "today": alert_stats(alerts_in(day, key)),
                "month": alert_stats(alerts_in(month, key)),
            }
            for key in keys
        ],
        "hit_daily": daily_hits(alerts_in(fortnight), fortnight),
        "visitor_daily": daily_visitors(
            [item for item in visits if item["likely_human"]], fortnight
        ),
        "attention": attention,
    }


@router.get("/various")
def get_various(request: Request) -> dict[str, Any]:
    require_admin(request)
    from kalchas_core.sweet_spot import SweetSpotWindows
    from kalchas_db.settings import get_board_settings

    try:
        return {"various": get_board_settings(_dsn())}
    except Exception:  # noqa: BLE001 — missing table falls back to defaults
        return {"various": {**SweetSpotWindows().as_dict(), "xg_margin": 0.0}}


@router.put("/various")
def put_various(request: Request, body: VariousIn) -> dict[str, Any]:
    require_admin(request)
    from kalchas_db.settings import upsert_board_settings

    try:
        saved = upsert_board_settings(_dsn(), body.model_dump())
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"settings unavailable: {exc}") from exc
    return {"ok": True, "various": saved}


@router.get("/discord")
def get_discord(request: Request) -> dict[str, Any]:
    require_admin(request)
    from kalchas_db.discord_settings import get_discord_settings

    try:
        return {"discord": get_discord_settings(_dsn())}
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"settings unavailable: {exc}") from exc


@router.put("/discord")
def put_discord(request: Request, body: DiscordSettingsIn) -> dict[str, Any]:
    require_admin(request)
    from kalchas_db.discord_settings import upsert_discord_settings

    try:
        saved = upsert_discord_settings(_dsn(), body.model_dump())
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"settings unavailable: {exc}") from exc
    return {"ok": True, "discord": saved}
