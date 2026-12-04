"""Versus JPEG used by sendPhoto."""

from __future__ import annotations

import threading
from io import BytesIO

import pytest
from kalchas_bot import banner
from kalchas_bot.banner import (
    BAND,
    CREST,
    HEIGHT,
    NAME_W,
    PAPER,
    WATERMARK_OPACITY,
    WIDTH,
    _Card,
    _clock,
    _country_label,
    _ellipsize,
    _fit_logo,
    _h2h,
    _initials,
    _pitch,
    _team_colour,
    _watermark,
    render_alert_photo,
)
from PIL import Image, ImageDraw, ImageFont


@pytest.fixture(autouse=True)
def _fresh_caches():
    banner._raw.clear()
    banner._flag_cache.clear()
    yield
    banner._raw.clear()
    banner._flag_cache.clear()


def _open(buf):
    assert buf is not None
    return Image.open(BytesIO(buf.getvalue())).convert("RGB")


def test_banner_is_800_by_405():
    buf = render_alert_photo(
        {
            "home_team": "Vizela",
            "away_team": "Sporting CP B",
            "minute": 69,
            "score": "0-2",
            "payload": {"league": "Segunda Liga", "status_short": "2H"},
        }
    )
    assert buf is not None
    assert buf.getvalue()[:2] == b"\xff\xd8"
    assert buf.name == "alert.jpg"
    img = Image.open(BytesIO(buf.getvalue()))
    assert img.size == (WIDTH, HEIGHT)
    assert img.size == (800, 405)  # 10% under 16:9
    assert CREST == 180


def test_fit_logo_fills_crest_from_a_small_raster():
    src = Image.new("RGBA", (48, 48), (0, 0, 0, 0))
    draw = ImageDraw.Draw(src)
    draw.ellipse((4, 4, 43, 43), fill=(180, 40, 40, 255))
    fitted = _fit_logo(src, CREST)
    assert fitted.size == (CREST, CREST)
    assert fitted.getbbox() is not None


def test_banner_renders_with_country_and_league():
    buf = render_alert_photo(
        {
            "home_team": "Kastamonuspor",
            "away_team": "Elazigspor",
            "minute": 16,
            "score": "0-0",
            "payload": {
                "league": "2. Lig - 2. Lig White Group",
                "country": "Turkey",
                "status_short": "1H",
            },
        }
    )
    assert buf is not None
    assert Image.open(BytesIO(buf.getvalue())).size == (WIDTH, HEIGHT)


def test_country_label_skips_international_and_repeats():
    assert _country_label("Turkey", "2. Lig") == "Turkey"
    assert _country_label("intl", "UEFA Champions League") == ""
    assert _country_label("World", "Friendlies") == ""
    assert _country_label("Argentina", "Liga Profesional Argentina") == ""
    assert _country_label(None, "Serie B") == ""


def test_fit_logo_clears_a_white_jpeg_square():
    src = Image.new("RGB", (60, 60), (255, 255, 255))
    ImageDraw.Draw(src).ellipse((10, 10, 49, 49), fill=(200, 30, 30))
    fitted = _fit_logo(src, CREST)
    assert fitted.getpixel((2, 2))[3] == 0
    assert fitted.getpixel((CREST // 2, CREST // 2))[3] == 255


def test_fit_logo_keeps_a_coloured_square():
    src = Image.new("RGB", (60, 60), (20, 60, 160))
    fitted = _fit_logo(src, CREST)
    assert fitted.getpixel((2, 2))[3] == 255


def test_team_colour_reads_the_crest_and_skips_monochrome():
    red = Image.new("RGBA", (CREST, CREST), (0, 0, 0, 0))
    ImageDraw.Draw(red).ellipse((20, 20, 160, 160), fill=(210, 30, 40, 255))
    r, g, b = _team_colour(red) or (0, 0, 0)
    assert r > 150 and g < 80 and b < 80
    grey = Image.new("RGBA", (CREST, CREST), (128, 128, 128, 255))
    assert _team_colour(grey) is None


H2H = {"sample": 8, "home_avg": 2.5, "away_avg": 0.0, "home_wins": 8, "draws": 0, "away_wins": 0}


def test_banner_renders_the_h2h_strip():
    buf = render_alert_photo(
        {
            "home_team": "OL Lyonnes W",
            "away_team": "Montpellier W",
            "minute": 40,
            "score": "1-0",
            "payload": {"league": "Première Ligue", "country": "France", "h2h": H2H},
        }
    )
    assert buf is not None
    assert Image.open(BytesIO(buf.getvalue())).size == (WIDTH, HEIGHT)


def test_h2h_needs_the_same_sample_as_the_caption_rule():
    assert _h2h({"h2h": H2H}) is not None
    assert _h2h({"h2h": {**H2H, "sample": 4}}) is None
    assert _h2h({"h2h": {**H2H, "draws": None}}) is None
    assert _h2h({}) is None


def test_long_names_ellipsize_to_the_column():
    draw = ImageDraw.Draw(Image.new("RGB", (800, 450)))
    font = ImageFont.load_default()
    label = _ellipsize(draw, "Universitario de Vinto", font, 40)
    assert label.endswith("...")
    assert draw.textbbox((0, 0), label, font=font)[2] <= 40


def test_card_renders_without_crests_league_or_minute():
    img = _open(
        render_alert_photo(
            {"home_team": "Universitario de Vinto", "away_team": "Club Always Ready"}
        )
    )
    assert img.size == (WIDTH, HEIGHT)
    # navy band on top, patterned paper below it
    assert max(img.getpixel((WIDTH // 2, BAND // 2))) < 40
    corner = img.crop((0, HEIGHT - 60, 60, HEIGHT)).convert("L")
    assert 225 < sum(corner.get_flattened_data()) / (60 * 60) < 246


def test_card_survives_odd_scores_and_payloads():
    for row in (
        {"home_team": "Burgan", "away_team": "Sporty", "score": "10-2", "minute": "90+3"},
        {"home_team": "A", "away_team": "B", "score": "abandoned", "payload": "not json {"},
        {"home_team": "A", "away_team": "B", "score": "1–1", "payload": ["not", "a", "map"]},
    ):
        img = _open(render_alert_photo(row))
        assert img.size == (WIDTH, HEIGHT)


def test_crest_from_the_feed_is_drawn(monkeypatch):
    red = Image.new("RGBA", (120, 120), (0, 0, 0, 0))
    ImageDraw.Draw(red).ellipse((10, 10, 110, 110), fill=(210, 30, 40, 255))
    raw = BytesIO()
    red.save(raw, format="PNG")
    monkeypatch.setattr(banner, "_fetch", lambda url: raw.getvalue())
    img = _open(
        render_alert_photo(
            {
                "home_team": "Jaen",
                "away_team": "Valencia",
                "payload": {"home_logo": "https://x/1.png", "away_logo": "https://x/2.png"},
            }
        )
    )
    # the home crest sits on its column, left of the centre circle
    r, g, b = img.getpixel((banner.TEAM_X, (BAND + HEIGHT) // 2 - 40))
    assert r > 150 and g < 90 and b < 90


def test_clock_reads_in_words():
    assert _clock(62, "2H") == "62' · 2nd half"
    assert _clock(12, "1H") == "12' · 1st half"
    assert _clock(45, "HT") == "Half-time"
    assert _clock("90+3", "2H") == "90+3' · 2nd half"
    assert _clock(None, "") == ""
    assert _clock(70, "") == "70'"
    assert _clock(105, "XYZ") == "105' · XYZ"


def test_initials_skip_club_words():
    assert _initials("Universitario de Vinto") == "UV"
    assert _initials("Club Always Ready") == "AR"
    assert _initials("FC") == "F"
    assert _initials("") == "?"


def test_names_share_one_size_and_wrap_to_two_lines():
    card = _Card()
    names, size = card.name_layout("Jaen", "Valencia")
    assert names == [["Jaen"], ["Valencia"]] and size == 34
    names, size = card.name_layout("Universitario de Vinto", "Club Always Ready")
    assert names[0] == ["Universitario", "de Vinto"]
    for lines in names:
        assert 1 <= len(lines) <= 2
        assert all(card.width(line, size, 750) <= NAME_W for line in lines)
    names, _ = card.name_layout("Borussia Mönchengladbachersportverein", "B")
    assert all(card.width(line, 24, 750) <= NAME_W for line in names[0])


def test_paper_background_matches_the_recap_cards():
    from kalchas_bot import recap_cards

    assert PAPER == recap_cards.BG


def test_score_ink_is_centred_whatever_the_digits():
    for score in ("1-0", "0-1", "10-2", "1-11", "7-1"):
        img = _open(render_alert_photo({"home_team": "A", "away_team": "B", "score": score}))
        xs = [
            x
            for x in range(300, 500)
            for y in range(BAND, HEIGHT)
            if max(img.getpixel((x, y))) < 90  # score ink; pill, lines and paper are lighter
        ]
        assert xs, score
        assert abs((min(xs) + max(xs)) / 2 - WIDTH / 2) <= 1.5, score


def test_league_sits_in_the_middle_of_the_band():
    img = _open(
        render_alert_photo(
            {
                "home_team": "Jaen",
                "away_team": "Valencia",
                "payload": {"league": "Copa del Rey - 1/32-finals", "country": "Spain"},
            }
        )
    )
    xs = [x for x in range(WIDTH) for y in range(8, BAND - 8) if min(img.getpixel((x, y))) > 120]
    assert xs
    assert abs((min(xs) + max(xs)) / 2 - WIDTH / 2) <= 2


def test_watermark_covers_the_paper_at_its_opacity():
    mark = _watermark()
    assert mark.size == (WIDTH * banner.SCALE, (HEIGHT - BAND) * banner.SCALE)
    alpha = mark.getchannel("A")
    assert alpha.getextrema()[1] == round(255 * WATERMARK_OPACITY)
    # dense: every corner of the paper carries some of the pattern
    w, h = mark.size
    for box in (
        (0, 0, 120, 120),
        (w - 120, 0, w, 120),
        (0, h - 120, 120, h),
        (w - 120, h - 120, w, h),
    ):
        assert alpha.crop(box).getbbox() is not None


def test_centre_circle_splits_the_halfway_line_evenly():
    for with_h2h in (False, True):
        end, cy = _pitch(with_h2h)
        assert cy - BAND == end - cy
    assert _pitch(False) == (HEIGHT, (BAND + HEIGHT) / 2)


def test_names_and_h2h_fit_on_the_card():
    card = _Card()
    _, size = card.name_layout("Universitario de Vinto", "Club Always Ready")
    names_h = banner._cap_height(size, 750) + size * 1.18  # two lines
    for with_h2h in (False, True):
        end, cy = _pitch(with_h2h)
        crest, crest_y, names_top = banner._team_block(end, cy, names_h)
        assert crest_y - crest / 2 >= BAND + 12, with_h2h
        assert names_top + names_h <= end - 12, with_h2h


def test_crests_stay_full_size_beside_the_h2h_bar():
    card = _Card()
    for home, away in (("Jaen", "Valencia"), ("Universitario de Vinto", "Club Always Ready")):
        names, size = card.name_layout(home, away)
        lines = max(len(n) for n in names)
        names_h = banner._cap_height(size, 750) + (lines - 1) * size * 1.18
        end, cy = _pitch(True)
        assert banner._team_block(end, cy, names_h)[0] == banner.CARD_CREST


def test_crest_shrinks_only_when_the_block_would_overlap():
    end, cy = _pitch(True)
    crest, crest_y, names_top = banner._team_block(end, cy, 120)  # implausibly tall names
    assert crest < banner.CARD_CREST
    assert crest_y - crest / 2 >= BAND + banner.BLOCK_MARGIN - 0.5
    assert names_top + 120 <= end - banner.BLOCK_MARGIN + 0.5


def _png(colour, size=(120, 80)) -> bytes:
    raw = BytesIO()
    Image.new("RGB", size, colour).save(raw, format="PNG")
    return raw.getvalue()


def _band_ink(img) -> list[int]:
    """x positions of anything drawn in the band (flag or light text)."""
    return [
        x
        for x in range(WIDTH)
        for y in range(10, BAND - 10)
        if max(abs(a - b) for a, b in zip(img.getpixel((x, y)), (12, 21, 32), strict=True)) > 60
    ]


def test_flag_sits_before_the_country_and_the_line_stays_centred(monkeypatch):
    banner._flag_cache.clear()
    monkeypatch.setattr(
        banner, "_fetch", lambda url: _png((200, 30, 40)) if "flag" in url else None
    )
    row = {
        "home_team": "Jaen",
        "away_team": "Valencia",
        "payload": {
            "league": "Copa del Rey",
            "country": "Spain",
            "country_logo": "https://x/flag/6_spain.png",
        },
    }
    img = _open(render_alert_photo(row))
    xs = _band_ink(img)
    assert abs((min(xs) + max(xs)) / 2 - WIDTH / 2) <= 2
    r, g, _ = img.getpixel((min(xs) + 6, BAND // 2))  # the flag leads the line
    assert r > 150 and g < 90


def test_flag_shows_when_the_league_already_names_the_country(monkeypatch):
    banner._flag_cache.clear()
    monkeypatch.setattr(
        banner, "_fetch", lambda url: _png((200, 30, 40)) if "flag" in url else None
    )
    row = {
        "home_team": "Coquimbo",
        "away_team": "U. De Chile",
        "payload": {
            "league": "Copa Chile",
            "country": "Chile",
            "country_logo": "https://x/flag/31_chile.png",
        },
    }
    img = _open(render_alert_photo(row))
    xs = _band_ink(img)
    r, g, _ = img.getpixel((min(xs) + 6, BAND // 2))
    assert r > 150 and g < 90


def test_broken_or_missing_flag_is_left_out(monkeypatch):
    banner._flag_cache.clear()
    monkeypatch.setattr(banner, "_fetch", lambda url: b'{"error":404}')
    base = {"league": "League", "country": "Jordan"}
    without = _open(render_alert_photo({"home_team": "A", "away_team": "B", "payload": base}))
    broken = _open(
        render_alert_photo(
            {
                "home_team": "A",
                "away_team": "B",
                "payload": {**base, "country_logo": "https://x/flag/63_jordan.png"},
            }
        )
    )
    assert _band_ink(without) == _band_ink(broken)
    assert banner._flag_cache == {}


def _badge_green(img, cx: int) -> int:
    """Badge-green pixels in one team's column (shield crests have none of their own)."""
    return sum(
        1
        for x in range(cx - 110, cx + 110, 2)
        for y in range(BAND + 2, HEIGHT - 2, 2)
        if (lambda p: p[1] > 110 and p[0] < 80 and p[2] < 130)(img.getpixel((x, y)))
    )


def test_badge_marks_the_backed_side_only():
    home_x, away_x = banner.TEAM_X, WIDTH - banner.TEAM_X
    base = {"home_team": "Jaen", "away_team": "Valencia", "score": "0-1"}
    home = _open(render_alert_photo({**base, "team": "home"}))
    assert _badge_green(home, home_x) > 40
    assert _badge_green(home, away_x) == 0
    both = _open(render_alert_photo(base, sides=["home", "away"]))
    assert _badge_green(both, home_x) > 40 and _badge_green(both, away_x) > 40
    match_level = _open(render_alert_photo({**base, "team": None}))
    assert _badge_green(match_level, home_x) == 0
    assert _badge_green(match_level, away_x) == 0


def test_badge_keeps_its_size_beside_h2h():
    base = {"home_team": "Jaen", "away_team": "Valencia", "team": "away"}
    plain = _badge_green(_open(render_alert_photo(base)), WIDTH - banner.TEAM_X)
    row = {**base, "payload": {"league": "Copa del Rey", "country": "Spain", "h2h": H2H}}
    small = _badge_green(_open(render_alert_photo(row)), WIDTH - banner.TEAM_X)
    assert small > 0 and abs(small - plain) <= plain * 0.1


def test_badge_hugs_the_crest_ink_not_its_square():
    card = _Card()
    narrow = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
    ImageDraw.Draw(narrow).rectangle((70, 20, 130, 180), fill=(200, 0, 0, 255))
    card.backed_badge(narrow, 200, 200)
    img = card.img
    green = [
        x
        for x in range(0, img.width)
        for y in range(0, img.height, 2)
        if (lambda p: p[1] > 110 and p[0] < 80 and p[2] < 130)(img.getpixel((x, y)))
    ]
    # The tile spans x 150-250 and its ink ends at 215: the badge sits just
    # inside the ink edge, not out at the square's corner (~245).
    centre = (min(green) + max(green)) / 2 / banner.SCALE
    assert 205 < centre < 216


def test_team_block_is_centred_on_the_circle_line():
    """Crest top to name bottom, centred on the circle's centre."""
    img = _open(render_alert_photo({"home_team": "Jaen", "away_team": "Valencia"}))
    _, cy = _pitch(False)
    rows = [
        y
        for y in range(BAND + 2, HEIGHT - 2)
        if any(
            sum(img.getpixel((x, y))) < 600
            for x in range(banner.TEAM_X - 80, banner.TEAM_X + 80, 2)
        )
    ]
    assert abs((rows[0] + rows[-1]) / 2 - cy) < 6


def test_crests_are_fetched_once_and_failures_retried(monkeypatch):
    calls: list[str] = []

    def fetch(url):
        calls.append(url)
        return None if "down" in url else _png((10, 120, 60))

    monkeypatch.setattr(banner, "_fetch", fetch)
    row = {
        "home_team": "A",
        "away_team": "B",
        "payload": {"home_logo": "https://x/a.png", "away_logo": "https://x/down.png"},
    }
    render_alert_photo(row)
    render_alert_photo(row)
    assert calls.count("https://x/a.png") == 1
    assert calls.count("https://x/down.png") == 2


def test_crests_and_flag_download_at_the_same_time(monkeypatch):
    started = threading.Barrier(3, timeout=2)

    def fetch(url):
        started.wait()  # only passes if all three are in flight together
        return _png((10, 120, 60))

    monkeypatch.setattr(banner, "_fetch", fetch)
    banner._prefetch(["https://x/h.png", "https://x/a.png", "https://x/flag.png", ""])
    assert set(banner._raw) == {"https://x/h.png", "https://x/a.png", "https://x/flag.png"}


def test_names_in_scripts_manrope_lacks_use_the_fallback_font():
    assert banner._has_glyphs("Fenerbahçe Beşiktaş Łódź Ştiinţa Спартак Ολυμπιακός")
    assert not banner._has_glyphs("الهلال")
    manrope = banner._card_font(30, 750)
    fallback = banner._font_for("الهلال", 30, 750)
    if fallback is not manrope:  # a system fallback font exists here
        assert "Manrope" not in str(getattr(fallback, "path", ""))
    assert _open(render_alert_photo({"home_team": "الهلال", "away_team": "מכבי"})).size == (
        WIDTH,
        HEIGHT,
    )
