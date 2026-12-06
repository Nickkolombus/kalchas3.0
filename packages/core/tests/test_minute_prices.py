"""Compact live prices kept beside each stored match minute."""

from __future__ import annotations

from kalchas_core.odds import minute_prices

STAMP = "2026-12-06T20:00:00+00:00"

MARKETS = {
    "fetched_at": STAMP,
    "ft": {
        "0.5": {"over": 1.01, "under": 15.0, "updated_at": "x"},
        "1.5": {"over": 1.4, "under": 2.8, "updated_at": "x"},
        "2.5": {"over": 2.6, "under": 1.45},
    },
    "h1": {"1.5": {"over": 3.2, "under": 1.3}},
    "next_goal": {
        "2": {"home": 1.9, "none": 4.5, "away": 3.1},
        "3": {"home": 2, "none": 2, "away": 2},
    },
    "btts": {"yes": 2.1, "no": 1.66},
}


def test_keeps_open_lines_next_goal_btts_and_1x2() -> None:
    live = {"home": 1.8, "draw": 3.6, "away": 4.5, "fetched_at": STAMP, "minute": 30}
    out = minute_prices(live, MARKETS, goals=1, first_half=True)
    assert out == {
        "x": [1.8, 3.6, 4.5],
        "ft": {"1.5": [1.4, 2.8], "2.5": [2.6, 1.45]},
        "h1": {"1.5": [3.2, 1.3]},
        "ng": [1.9, 4.5, 3.1],
        "bt": [2.1, 1.66],
        "t": STAMP,
    }


def test_second_half_drops_first_half_lines() -> None:
    out = minute_prices(None, MARKETS, goals=1, first_half=False)
    assert out is not None
    assert "h1" not in out and "x" not in out
    assert out["t"] == STAMP


def test_incomplete_or_missing_prices_give_none() -> None:
    assert minute_prices(None, None, goals=0, first_half=True) is None
    assert (
        minute_prices({"home": 2.0, "draw": None, "away": 3.0}, {}, goals=0, first_half=True)
        is None
    )
