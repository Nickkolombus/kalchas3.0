"""Score Recent signals from persisted match context (no extra provider HTTP)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from kalchas_core.alert_outcomes import (
    PUBLIC_CONFIRMED,
    PUBLIC_EXPIRED,
    AlertOutcomeEvaluator,
    GoalEvent,
    PublicSignal,
    score_public_signal,
)

_OPPONENT_KINDS = frozenset({"counter_scored", "defeated"})


def public_alert_signal(
    row: dict[str, Any],
    *,
    current_minute: int | None,
    current_score: str | None,
    status_short: str | None,
    goals: list[GoalEvent],
    evaluator: AlertOutcomeEvaluator,
) -> PublicSignal:
    """Match-facing strip fields. Delivery failures stay out of the public strip."""
    slot = row.get("strategy_slot")
    return score_public_signal(
        alert_minute=int(row["minute"]),
        alert_score=str(row["score"]) if row.get("score") else None,
        strategy_slot=int(slot) if slot is not None else None,
        strategy_key=str(row["strategy_key"]) if row.get("strategy_key") else None,
        trigger_team=str(row["team"]) if row.get("team") else None,
        current_minute=current_minute,
        current_score=current_score,
        status_short=status_short,
        goals=goals,
        evaluator=evaluator,
        created_at=row.get("created_at"),
        now=datetime.now(UTC),
    )


def stored_alert_signal(row: dict[str, Any]) -> PublicSignal | None:
    """The scanner's settled result, for an alert whose match left the live tables.

    Finished matches are archived out of ``matches`` a few hours after full time,
    so the strip can no longer rescore them; the outcome written at settle time
    is the same ``score_public_signal`` result, taken while the match was live.
    """
    state = row.get("outcome_state")
    if state not in (PUBLIC_CONFIRMED, PUBLIC_EXPIRED):
        return None
    detail = row.get("outcome_detail")
    if not isinstance(detail, dict):
        detail = {}
    kind = str(detail.get("kind") or ("confirmed" if state == PUBLIC_CONFIRMED else "no_goal"))
    goal_minute = detail.get("goal_minute")
    scoring_side = detail.get("scoring_side")
    team = str(row.get("team") or detail.get("team") or "").lower()
    opponent_side = None
    if kind in _OPPONENT_KINDS and team in ("home", "away"):
        opponent_side = "away" if team == "home" else "home"
    return PublicSignal(
        state,
        kind,
        scoring_side=str(scoring_side) if scoring_side else None,
        goal_minute=int(goal_minute) if goal_minute is not None else None,
        opponent_side=opponent_side,
    )


def public_alert_state(
    row: dict[str, Any],
    *,
    current_minute: int | None,
    current_score: str | None,
    status_short: str | None,
    goals: list[GoalEvent],
    evaluator: AlertOutcomeEvaluator,
) -> str:
    """Match-facing label. Delivery failures stay out of the public strip."""
    return public_alert_signal(
        row,
        current_minute=current_minute,
        current_score=current_score,
        status_short=status_short,
        goals=goals,
        evaluator=evaluator,
    ).state


def goals_from_events(events: list[Any]) -> list[GoalEvent]:
    out: list[GoalEvent] = []
    for event in events:
        if isinstance(event, dict):
            if str(event.get("event_type") or "") != "goal":
                continue
            out.append(
                GoalEvent(
                    minute=int(event.get("minute") or 0),
                    side=str(event.get("side") or ""),
                )
            )
            continue
        if getattr(event, "event_type", None) != "goal":
            continue
        out.append(GoalEvent(minute=int(event.minute), side=str(event.side or "")))
    return out


def confirmed_at(row: dict[str, Any], kind: str) -> str | None:
    """When the scanner settled this signal as a goal, for a signal the strip shows as one.

    ``None`` while the strip already reads it as a goal but the scanner hasn't
    written the settled result yet, and for every other outcome.
    """
    if kind != "confirmed" or row.get("outcome_state") != PUBLIC_CONFIRMED:
        return None
    at = row.get("outcome_at")
    if isinstance(at, datetime):
        return at.isoformat()
    return str(at) if at else None
