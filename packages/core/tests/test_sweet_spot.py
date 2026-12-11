"""Sweet-spot window membership."""

from __future__ import annotations

from kalchas_core.sweet_spot import (
    SweetSpotWindows,
    in_sweet_spot,
    next_goal_price,
    normalize_windows,
)


def test_defaults_keep_late_first_half_and_late_second_half() -> None:
    windows = SweetSpotWindows()
    assert in_sweet_spot(28, windows=windows)
    assert in_sweet_spot(44, windows=windows)
    assert in_sweet_spot(72, windows=windows)
    assert in_sweet_spot(88, windows=windows)
    assert not in_sweet_spot(12, windows=windows)
    assert not in_sweet_spot(45, windows=windows)
    assert not in_sweet_spot(60, windows=windows)
    assert not in_sweet_spot(90, windows=windows)


def test_injury_time_stays_out_until_the_checkbox_is_on() -> None:
    off = SweetSpotWindows()
    on = SweetSpotWindows(include_injury_time=True)
    assert not in_sweet_spot(47, status_short="1H", minute_display="45+2", windows=off)
    assert in_sweet_spot(47, status_short="1H", minute_display="45+2", windows=on)
    assert not in_sweet_spot(92, status_short="2H", minute_display="90+2", windows=off)
    assert in_sweet_spot(92, status_short="2H", minute_display="90+2", windows=on)


def test_bare_stoppage_mark_counts_as_injury() -> None:
    on = SweetSpotWindows(include_injury_time=True)
    assert in_sweet_spot(45, status_short="1H", minute_display="45+", windows=on)
    assert in_sweet_spot(90, status_short="2H", minute_display="90+", windows=on)


def test_extra_time_is_never_a_sweet_spot() -> None:
    on = SweetSpotWindows(include_injury_time=True)
    assert not in_sweet_spot(91, status_short="ET", minute_display="90+1", windows=on)


def test_normalize_swaps_reversed_bounds() -> None:
    windows = normalize_windows(
        ht1_start=44,
        ht1_end=28,
        ht2_start=88,
        ht2_end=72,
        include_injury_time=True,
    )
    assert windows.ht1_start == 28
    assert windows.ht1_end == 44
    assert windows.ht2_start == 72
    assert windows.ht2_end == 88
    assert windows.include_injury_time is True


def test_next_goal_price_decides_when_there_is_one() -> None:
    windows = SweetSpotWindows()  # min 1.84
    # outside the clock windows, but one more goal pays enough
    assert in_sweet_spot(60, windows=windows, next_goal_price=1.84)
    # inside the clock windows, but the price is too short
    assert not in_sweet_spot(80, windows=windows, next_goal_price=1.6)


def test_no_price_falls_back_to_the_clock() -> None:
    windows = SweetSpotWindows()
    assert in_sweet_spot(80, windows=windows, next_goal_price=None)
    assert not in_sweet_spot(60, windows=windows, next_goal_price=None)


def test_price_rule_off_uses_the_clock_only() -> None:
    windows = SweetSpotWindows(min_next_goal_price=0.0)
    assert not in_sweet_spot(60, windows=windows, next_goal_price=3.0)
    assert in_sweet_spot(80, windows=windows, next_goal_price=1.2)


def test_injury_time_checkbox_still_applies_with_a_price() -> None:
    off = SweetSpotWindows()
    on = SweetSpotWindows(include_injury_time=True)
    assert not in_sweet_spot(
        92, status_short="2H", minute_display="90+2", windows=off, next_goal_price=2.5
    )
    assert in_sweet_spot(
        92, status_short="2H", minute_display="90+2", windows=on, next_goal_price=2.5
    )
    assert not in_sweet_spot(
        92, status_short="2H", minute_display="90+2", windows=on, next_goal_price=1.5
    )


def test_next_goal_price_reads_both_shapes_and_the_right_book() -> None:
    alert = {
        "h1": {"0.5": {"over": 1.9, "under": 1.8}},
        "ft": {"0.5": {"over": 1.3}, "1.5": {"over": 2.1}},
    }
    stored = {"h1": {"1.5": [2.4, 1.5]}, "ft": {"1.5": [1.7, 2.0]}}
    assert next_goal_price(alert, goals=0, first_half=True) == 1.9
    assert next_goal_price(alert, goals=0, first_half=False) == 1.3
    assert next_goal_price(alert, goals=1, first_half=False) == 2.1
    assert next_goal_price(stored, goals=1, first_half=True) == 2.4
    assert next_goal_price(stored, goals=1, first_half=False) == 1.7
    assert next_goal_price(stored, goals=2, first_half=False) is None
    assert next_goal_price(None, goals=0, first_half=True) is None


def test_min_price_is_clamped() -> None:
    assert SweetSpotWindows.from_mapping({"min_next_goal_price": 0}).min_next_goal_price == 0.0
    assert SweetSpotWindows.from_mapping({"min_next_goal_price": 1}).min_next_goal_price == 0.0
    assert SweetSpotWindows.from_mapping({"min_next_goal_price": 99}).min_next_goal_price == 20.0
    assert SweetSpotWindows.from_mapping({}).min_next_goal_price == 1.84


def test_fair_price_takes_the_margin_out() -> None:
    from kalchas_core.sweet_spot import fair_next_goal_price, fair_price

    # U. De Chile v Coquimbo at 74': Over/Under 3.5 at 1.833 / 1.833 on the feed
    assert fair_price(1.833, 1.833) == 2.0
    assert fair_price(1.8, 1.909) == 1.943
    assert fair_price(1.9, None) == 1.9
    assert fair_price(None, 1.9) is None
    stored = {"ft": {"3.5": [1.833, 1.833]}}
    alert = {"ft": {"3.5": {"over": 1.833, "under": 1.833}}}
    assert fair_next_goal_price(stored, goals=3, first_half=False) == 2.0
    assert fair_next_goal_price(alert, goals=3, first_half=False) == 2.0
    # the bookmaker price stays available for bets
    assert next_goal_price(stored, goals=3, first_half=False) == 1.833
    windows = SweetSpotWindows()
    assert not in_sweet_spot(74, windows=windows, next_goal_price=1.833)
    assert in_sweet_spot(74, windows=windows, next_goal_price=2.0)
