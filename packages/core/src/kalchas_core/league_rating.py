"""League star ratings: how often our alerts landed in a league lately.

Shown above the league flag on the live board and beside the league in
Telegram alerts. Rules the owner set on 2026-12-15:

- last 30 days of sent alerts, settled by the strategy's own rule (voids,
  where the other team scored first, are left out);
- a league is rated only with 8+ settled alerts from 4+ different matches,
  since alerts in one match tend to land or miss together;
- cup rounds count as one competition ("Copa del Rey - 1/32-finals" and
  "Copa del Rey - 1/16-finals" are both "Copa del Rey");
- 5 stars from 95%, 4 from 90%, 3 from 80%; below 80% nothing is shown.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

logger = logging.getLogger(__name__)

RATING_DAYS = 30
REFRESH_SEC = 15 * 60
MIN_ALERTS = 8
MIN_MATCHES = 4
# (landed % at least, stars), best first.
STAR_STEPS: tuple[tuple[float, int], ...] = ((95.0, 5), (90.0, 4), (80.0, 3))

LeagueKey = tuple[str, str]


@dataclass(frozen=True, slots=True)
class LeagueRating:
    stars: int
    landed: int
    settled: int
    matches: int

    @property
    def pct(self) -> int:
        return round(100 * self.landed / self.settled) if self.settled else 0

    def as_dict(self) -> dict[str, int]:
        return {
            "stars": self.stars,
            "landed": self.landed,
            "settled": self.settled,
            "matches": self.matches,
            "pct": self.pct,
            "days": RATING_DAYS,
        }


def league_key(country: Any, league: Any) -> LeagueKey:
    """(country, competition) with any round or stage after " - " dropped."""
    name = str(league or "").split(" - ")[0].strip()
    return str(country or "").strip().casefold(), name.casefold()


def stars_for(landed: int, settled: int, matches: int) -> int:
    """0 when the league is unrated or below the lowest step."""
    if settled < MIN_ALERTS or matches < MIN_MATCHES:
        return 0
    pct = 100 * landed / settled
    for floor, stars in STAR_STEPS:
        if pct >= floor:
            return stars
    return 0


def build_ratings(rows: Iterable[Mapping[str, Any]]) -> dict[LeagueKey, LeagueRating]:
    """Star-rated leagues from per-match rows of ``country``, ``league``,
    ``match_id``, ``landed`` and ``settled``. Leagues without stars are left out."""
    totals: dict[LeagueKey, list[Any]] = {}
    for row in rows:
        settled = int(row.get("settled") or 0)
        if settled <= 0:
            continue
        key = league_key(row.get("country"), row.get("league"))
        entry = totals.setdefault(key, [0, 0, set()])
        entry[0] += int(row.get("landed") or 0)
        entry[1] += settled
        entry[2].add(str(row.get("match_id")))
    out: dict[LeagueKey, LeagueRating] = {}
    for key, (landed, settled, match_ids) in totals.items():
        stars = stars_for(landed, settled, len(match_ids))
        if stars:
            out[key] = LeagueRating(stars, landed, settled, len(match_ids))
    return out


def rating_for(
    ratings: Mapping[LeagueKey, LeagueRating], country: Any, league: Any
) -> LeagueRating | None:
    return ratings.get(league_key(country, league))


def stars_text(stars: int) -> str:
    """ "★★★★" for 4 stars, "" for none."""
    return "★" * max(0, min(5, int(stars or 0)))


class RatingCache:
    """Ratings rebuilt at most every ``REFRESH_SEC``. ``load(since)`` returns the
    per-match rows (`kalchas_db.alerts.league_rating_rows_sync`). A failed load
    keeps the last ratings, so the board and alerts never break over it."""

    def __init__(
        self,
        load: Callable[[datetime], list[dict[str, Any]]],
        refresh_sec: float = REFRESH_SEC,
    ) -> None:
        self._load = load
        self._refresh_sec = refresh_sec
        self._ratings: dict[LeagueKey, LeagueRating] = {}
        self._loaded_at: float | None = None
        self._lock = threading.Lock()

    def ratings(self) -> dict[LeagueKey, LeagueRating]:
        now = time.monotonic()
        if self._loaded_at is not None and now - self._loaded_at < self._refresh_sec:
            return self._ratings
        with self._lock:
            if (
                self._loaded_at is not None
                and time.monotonic() - self._loaded_at < self._refresh_sec
            ):
                return self._ratings
            try:
                since = datetime.now(UTC) - timedelta(days=RATING_DAYS)
                self._ratings = build_ratings(self._load(since))
            except Exception:
                logger.exception("league ratings unavailable")
            self._loaded_at = time.monotonic()
        return self._ratings

    def get(self, country: Any, league: Any) -> LeagueRating | None:
        return rating_for(self.ratings(), country, league)
