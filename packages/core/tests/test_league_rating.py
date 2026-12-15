"""League star ratings."""

from __future__ import annotations

from kalchas_core.league_rating import (
    build_ratings,
    league_key,
    rating_for,
    stars_for,
    stars_text,
)


def _rows(country: str, league: str, results: list[tuple[int, int]]) -> list[dict]:
    """One row per match: (landed, settled)."""
    return [
        {
            "country": country,
            "league": league,
            "match_id": f"{league}-{i}",
            "landed": a,
            "settled": b,
        }
        for i, (a, b) in enumerate(results)
    ]


def test_star_steps() -> None:
    assert stars_for(19, 20, 6) == 5  # 95%
    assert stars_for(18, 20, 6) == 4  # 90%
    assert stars_for(16, 20, 6) == 3  # 80%
    assert stars_for(15, 20, 6) == 0  # 75%: nothing shown


def test_needs_eight_alerts_from_four_matches() -> None:
    assert stars_for(7, 7, 7) == 0
    assert stars_for(10, 10, 3) == 0
    assert stars_for(8, 8, 4) == 5


def test_cup_rounds_count_as_one_competition() -> None:
    rows = _rows("Spain", "Copa del Rey - 1/32-finals", [(2, 2), (2, 2)]) + _rows(
        "Spain", "Copa del Rey - 1/16-finals", [(2, 2), (2, 2)]
    )
    ratings = build_ratings(rows)
    rating = rating_for(ratings, "Spain", "Copa del Rey - Quarter-finals")
    assert rating is not None
    assert (rating.stars, rating.landed, rating.settled, rating.matches) == (5, 8, 8, 4)
    assert rating.as_dict()["pct"] == 100


def test_unrated_and_low_leagues_are_left_out() -> None:
    rows = _rows("England", "League One", [(1, 3), (1, 3), (1, 3), (1, 3)])
    rows += _rows("Thailand", "Thai League 1", [(3, 3), (2, 3), (3, 3), (2, 2)])
    ratings = build_ratings(rows)
    assert rating_for(ratings, "England", "League One") is None
    thai = rating_for(ratings, "thailand", "Thai League 1")
    assert thai is not None and thai.stars == 4 and thai.pct == 91


def test_same_league_name_in_two_countries_stays_apart() -> None:
    assert league_key("England", "Premier League") != league_key("Ukraine", "Premier League")


def test_stars_text() -> None:
    assert stars_text(4) == "★★★★"
    assert stars_text(0) == ""


def test_rating_cache_loads_once_and_survives_a_failure() -> None:
    from kalchas_core.league_rating import RatingCache

    calls: list[object] = []

    def load(since):  # type: ignore[no-untyped-def]
        calls.append(since)
        if len(calls) > 1:
            raise RuntimeError("db down")
        return _rows("Saudi Arabia", "Saudi League", [(2, 2), (2, 2), (2, 2), (3, 3)])

    cache = RatingCache(load, refresh_sec=3600)
    assert cache.get("Saudi Arabia", "Saudi League").stars == 5  # type: ignore[union-attr]
    assert cache.get("Saudi Arabia", "Saudi League") is not None
    assert len(calls) == 1
    stale = RatingCache(load, refresh_sec=0)
    stale._ratings = cache.ratings()
    stale._loaded_at = 0.0
    assert stale.get("Saudi Arabia", "Saudi League") is not None  # failed reload keeps the last
