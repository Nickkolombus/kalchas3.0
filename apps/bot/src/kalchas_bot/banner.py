"""Match card JPEG for Telegram sendPhoto, Discord and X.

800x405, a little under 16:9: fills the chat photo bubble without the side crop
a wide strip gets, and takes less of the feed.
"Paper" look shared with the recap cards: a navy band with the flag, country and
league centred, then paper with a faint diagonal "kalchas.live" pattern, the two
crests and names either side of an open score set inside a centre circle,
with a minute pill under it, and a green "!" on the crest of each side the alert backs.

Identity only: crests, names, score, clock, country and league, plus the
head-to-head bar when the sample is big enough. Every number that explains
a fire stays in the caption.
"""

from __future__ import annotations

import colorsys
import json
import logging
from collections import Counter
from collections.abc import Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

from kalchas_core.h2h import DEFAULT_MIN_SAMPLE
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps

logger = logging.getLogger("kalchas.bot.banner")

WIDTH = 800
HEIGHT = 405  # 10% under 16:9: a shorter bubble in the chat feed
SCALE = 2  # drawn at 2x and downsampled once, for clean curves and text
BAND = 58  # navy header band
PAPER = (247, 245, 239)
INK = (19, 22, 27)
NAVY = (12, 21, 32)
CREAM = (243, 234, 210)  # letter badges (recap cards) and band text
BAND_TEXT = (242, 235, 224)
BAND_MUTED = (168, 180, 194)
GREY = (120, 126, 136)
DASH = (186, 184, 178)
PITCH_LINE = (203, 197, 181)  # reads over the 10% watermark
LIVE = (15, 138, 92)
STOPPED = (92, 100, 112)
SHIELD = (234, 231, 222)
SHIELD_LINE = (212, 207, 194)
H2H_HOME = (12, 21, 32)
H2H_DRAW = (214, 210, 199)
H2H_AWAY = (96, 110, 128)
CREST = 180  # size _crest() hands to the recap cards
CARD_CREST = 148  # shrinks only when the names would hit the H2H bar
TEAM_X = 165  # crest and name centre, mirrored for the away side
NAME_W = 252
CIRCLE_R = 100
FLAG_H = 20
FLAG_GAP = 10  # flag to country name
WATERMARK_WORD = "kalchas.live"
WATERMARK_SIZE = 20
WATERMARK_GAP = 26  # between words in a row
WATERMARK_ROW = 36  # row pitch, before rotation
WATERMARK_OPACITY = 0.05
BADGE_R = 21  # green "!" on the backed side's crest
BADGE_MIN_R = 15
NAME_GAP = 16  # crest to name
SCORE_MAX_W = 152  # ink width of the whole score, inside the circle
SCORE_GAP = 22  # ink to dash
DASH_W = 20
_NO_COUNTRY = {"intl", "world", "international"}
_HERE = Path(__file__).parent
FONT_PATH = _HERE / "fonts" / "Manrope-Variable.ttf"
_FONT_REGULAR = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "C:\\Windows\\Fonts\\arial.ttf",
    "C:\\Windows\\Fonts\\segoeui.ttf",
)
_FONT_BOLD = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "C:\\Windows\\Fonts\\arialbd.ttf",
    "C:\\Windows\\Fonts\\segoeuib.ttf",
)
# The feed's period codes, in words. A stopped clock gets a grey pill.
_PERIOD = {
    "1H": "1st half",
    "2H": "2nd half",
    "HT": "Half-time",
    "ET": "Extra time",
    "BT": "Break",
    "P": "Penalties",
    "PEN": "Penalties",
    "FT": "Full-time",
    "AET": "After extra time",
    "INT": "Interrupted",
    "SUSP": "Suspended",
    "LIVE": "",
}
_STOPPED = {"HT", "BT", "FT", "AET", "PEN", "INT", "SUSP"}
_NAME_NOISE = {"club", "fc", "cf", "cd", "sc", "ac", "afc", "ca", "de", "del", "la", "el", "the"}


def render_alert_photo(
    row: Mapping[str, Any], *, sides: Iterable[str] | None = None
) -> BytesIO | None:
    """Build the match card, or None if Pillow cannot draw it.

    ``sides`` are the teams the signal backs ("home", "away"); by default the
    row's own team. A joint alert passes every fired row's side. Match-level
    signals (first-half goal) back neither and get no tag.
    """
    try:
        payload = row.get("payload") or {}
        if isinstance(payload, str):
            try:
                payload = json.loads(payload) if payload.strip() else {}
            except ValueError:
                payload = {}
        if not isinstance(payload, Mapping):
            payload = {}
        home = str(row.get("home_team") or payload.get("home") or "Home").strip() or "Home"
        away = str(row.get("away_team") or payload.get("away") or "Away").strip() or "Away"
        score = str(row.get("score") or "").replace("–", "-").strip() or "0-0"
        status = str(payload.get("status_short") or "").strip().upper()
        clock = _clock(row.get("minute"), status)
        league = str(payload.get("league") or "").strip()
        country = _country_label(payload.get("country"), league)
        h2h = _h2h(payload)
        backed = set(sides) if sides is not None else {backed_side(row)}
        logos = {side: str(payload.get(f"{side}_logo") or "") for side in ("home", "away")}
        flag_url = str(payload.get("country_logo") or "")
        images = _prefetch([*logos.values(), flag_url])

        card = _Card()
        card.band(country, league, flag_url, images.get(flag_url))
        card.watermark()
        names, size = card.name_layout(home, away)
        line_h = size * 1.18
        pitch_end, cy = _pitch(bool(h2h))
        lines = max(len(names[0]), len(names[1]))
        names_h = _cap_height(size, 750) + (lines - 1) * line_h
        crest, crest_y, names_top = _team_block(pitch_end, cy, names_h)

        card.pitch(cy, CIRCLE_R, stop=pitch_end)
        for side, name, team_lines, cx in (
            ("home", home, names[0], TEAM_X),
            ("away", away, names[1], WIDTH - TEAM_X),
        ):
            logo = card.crest(images.get(logos[side]), name, crest)
            card.paste_centred(logo, cx, crest_y)
            card.name(team_lines, cx, names_top, size, line_h)
            if side in backed:
                card.backed_badge(logo, cx, crest_y)
        card.score(score, clock, status in _STOPPED, cy)
        if h2h:
            card.h2h(h2h, HEIGHT - H2H_BOTTOM - _STRIP_H)

        buf = BytesIO()
        card.image().save(buf, format="JPEG", quality=95, subsampling=0, optimize=True)
        buf.seek(0)
        buf.name = "alert.jpg"
        return buf
    except Exception:
        logger.exception("match card failed")
        return None


def backed_side(row: Mapping[str, Any]) -> str:
    """The team a fired alert backs, as the caption bolds it; "" for match-level signals."""
    payload = row.get("payload")
    if isinstance(payload, str):
        try:
            payload = json.loads(payload) if payload.strip() else {}
        except ValueError:
            payload = {}
    team = row.get("team") or (payload.get("team") if isinstance(payload, Mapping) else None)
    side = str(team or "").lower()
    return side if side in ("home", "away") else ""


def render_joint_photo(rows: list[Mapping[str, Any]]) -> BytesIO | None:
    """The card for one or more alerts on the same minute: the first row's
    match, a "!" badge on every side any of them backs."""
    if not rows:
        return None
    return render_alert_photo(rows[0], sides=[backed_side(r) for r in rows])


_STRIP_H = 58  # H2H label row and bar
H2H_BOTTOM = 12  # space under the H2H bar
H2H_CLEAR = 12  # halfway line stops this far above the H2H labels


def _pitch(with_h2h: bool) -> tuple[float, float]:
    """Where the halfway line ends and where the centre circle sits.

    The circle is halfway down the visible line, so the line above and below
    it is the same length. Crests and score share its centre; names hang below.
    """
    end = HEIGHT - H2H_BOTTOM - _STRIP_H - H2H_CLEAR if with_h2h else HEIGHT
    return end, (BAND + end) / 2


BLOCK_MARGIN = 14  # least space above the crest and below the names


def _team_block(end: float, cy: float, names_h: float) -> tuple[float, float, float]:
    """Crest size, crest centre and names top for one team.

    Crest and names form one block centred on the circle's line, both sides
    level. The crest stays full size unless the block would run into the band
    or, with H2H, the bar's labels; only then does it shrink, just enough.
    """
    room = end - BAND - 2 * BLOCK_MARGIN
    crest = min(CARD_CREST, room - NAME_GAP - names_h)
    crest_y = cy - (NAME_GAP + names_h) / 2
    return crest, crest_y, crest_y + crest / 2 + NAME_GAP


class _Card:
    """A 2x canvas addressed in 1x card units."""

    def __init__(self) -> None:
        self.img = Image.new("RGBA", (WIDTH * SCALE, HEIGHT * SCALE), PAPER)
        self.draw = ImageDraw.Draw(self.img)

    def image(self) -> Image.Image:
        return self.img.resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS).convert("RGB")

    def width(self, text: str, size: float, weight: int) -> float:
        return _font_for(text, size, weight).getlength(text) / SCALE

    def text(
        self,
        xy: tuple[float, float],
        text: str,
        size: float,
        weight: int,
        fill: tuple[int, int, int],
        anchor: str = "ls",
    ) -> None:
        self.draw.text(
            (_s(xy[0]), _s(xy[1])),
            text,
            font=_font_for(text, size, weight),
            fill=fill,
            anchor=anchor,
        )

    def backed_badge(self, tile: Image.Image, cx: float, cy: float) -> None:
        """Green "!" badge on the top-right of the crest of a side the alert backs.

        Placed on the crest's own ink, so a narrow crest gets it on its shoulder
        rather than floating off in the corner of the square.
        """
        box = tile.getchannel("A").getbbox() or (0, 0, tile.width, tile.height)
        left = cx - tile.width / 2 / SCALE
        top = cy - tile.height / 2 / SCALE
        # Sized with the crest (smaller beside the H2H bar), never below phone-legible.
        r = max(BADGE_MIN_R, BADGE_R * tile.width / _s(CARD_CREST))
        x = left + box[2] / SCALE - 0.3 * r
        y = top + box[1] / SCALE + 0.7 * r
        ring = r + 3  # paper ring so the badge reads on any crest colour
        self.draw.ellipse((_s(x - ring), _s(y - ring), _s(x + ring), _s(y + ring)), fill=PAPER)
        self.draw.ellipse((_s(x - r), _s(y - r), _s(x + r), _s(y + r)), fill=LIVE)
        white = (255, 255, 255)
        bar = 0.22 * r
        self.draw.rounded_rectangle(
            (_s(x - bar / 2), _s(y - r * 0.56), _s(x + bar / 2), _s(y + r * 0.16)),
            radius=_s(bar / 2),
            fill=white,
        )
        dot, dot_y = 0.26 * r, y + r * 0.46
        self.draw.ellipse(
            (_s(x - dot / 2), _s(dot_y - dot / 2), _s(x + dot / 2), _s(dot_y + dot / 2)), fill=white
        )

    def paste_centred(self, tile: Image.Image, cx: float, cy: float) -> None:
        self.img.alpha_composite(tile, (_s(cx) - tile.width // 2, _s(cy) - tile.height // 2))

    # -- header ---------------------------------------------------------
    def band(
        self, country: str, league: str, flag_url: str = "", flag_raw: bytes | None = None
    ) -> None:
        """Navy band with "[flag] Country · League" centred.

        The flag shows even when the country name is dropped for repeating
        the league's ("Copa Chile"); a missing or broken flag is left out.
        """
        self.draw.rectangle((0, 0, _s(WIDTH), _s(BAND)), fill=NAVY)
        mid = BAND / 2
        flag = _flag(flag_url, flag_raw) if (country or league) else None
        flag_w = flag.width / SCALE + FLAG_GAP if flag else 0
        room = WIDTH - 64 - flag_w
        lead = f"{country}  ·  " if country and league else country
        lead_w = self.width(lead, 22, 750) if lead else 0
        tail = self.ellipsize(league, room - lead_w, 22, 500) if league else ""
        total = flag_w + lead_w + (self.width(tail, 22, 500) if tail else 0)
        x = (WIDTH - total) / 2
        if flag:
            self.img.alpha_composite(flag, (_s(x), _s(mid) - flag.height // 2))
            x += flag_w
        if lead:
            self.text((x, mid), lead, 22, 750, BAND_TEXT, "lm")
        if tail:
            self.text((x + lead_w, mid), tail, 22, 500, BAND_MUTED, "lm")

    def watermark(self) -> None:
        """Dense diagonal "kalchas.live" pattern across the paper, under everything else."""
        self.img.alpha_composite(_watermark(), (0, _s(BAND)))

    def ellipsize(self, text: str, width: float, size: float, weight: int) -> str:
        if self.width(text, size, weight) <= width:
            return text
        stem = text
        while len(stem) > 1:
            stem = stem[:-1].rstrip()
            if self.width(stem + "…", size, weight) <= width:
                return stem + "…"
        return "…"

    # -- pitch ----------------------------------------------------------
    def pitch(self, cy: float, r: float, *, stop: float) -> None:
        """Halfway line and centre circle, behind the score."""
        pen = self.draw
        w = _s(3)
        if cy - r > BAND:
            pen.line((_s(400), _s(BAND), _s(400), _s(cy - r)), fill=PITCH_LINE, width=w)
        if stop > cy + r:
            pen.line((_s(400), _s(cy + r), _s(400), _s(stop)), fill=PITCH_LINE, width=w)
        pen.ellipse((_s(400 - r), _s(cy - r), _s(400 + r), _s(cy + r)), outline=PITCH_LINE, width=w)

    # -- teams ----------------------------------------------------------
    def crest(self, raw: bytes | None, name: str, size: float) -> Image.Image:
        if raw is not None:
            try:
                return _fit_logo(Image.open(BytesIO(raw)), _s(size))
            except Exception:  # noqa: BLE001 - fall through to the shield
                logger.debug("crest decode failed for %s", name)
        return _shield(name, _s(size))

    def name_layout(self, home: str, away: str) -> tuple[list[list[str]], float]:
        """Both names at one size: one line each if it fits, else up to two lines."""
        for size in range(34, 27, -1):
            if all(self.width(n, size, 750) <= NAME_W for n in (home, away)):
                return [[home], [away]], size
        for size in range(30, 23, -1):
            wrapped = [self.wrap(n, size) for n in (home, away)]
            if all(wrapped):
                return wrapped, size  # type: ignore[return-value]
        out = []
        for n in (home, away):
            out.append(self.wrap(n, 24) or [self.ellipsize(n, NAME_W, 24, 750)])
        return out, 24

    def wrap(self, text: str, size: float) -> list[str] | None:
        if self.width(text, size, 750) <= NAME_W:
            return [text]
        words = text.split()
        best: tuple[float, list[str]] | None = None
        for i in range(1, len(words)):
            a, b = " ".join(words[:i]), " ".join(words[i:])
            wide = max(self.width(a, size, 750), self.width(b, size, 750))
            if wide <= NAME_W and (best is None or wide < best[0]):
                best = (wide, [a, b])
        return best[1] if best else None

    def name(self, lines: list[str], cx: float, top: float, size: float, line_h: float) -> None:
        cap = _cap_height(size, 750)
        y = top + cap
        for line in lines:
            self.text((cx, y), line, size, 750, INK, "ms")
            y += line_h

    # -- score ----------------------------------------------------------
    def score(self, score: str, clock: str, stopped: bool, cy: float) -> None:
        """Goals either side of a short dash, the clock pill under them, centred on cy.

        Placed by the digits' ink, not their advance widths: a narrow "1" or a
        two-digit "10" would otherwise pull the score off the centre line.
        """
        home_g, sep, away_g = (part.strip() for part in score.partition("-"))
        pill_h = 34 if clock else 0
        gap = 14 if clock else 0
        if not (sep and home_g and away_g):
            size = 60.0
            cap = _cap_height(size, 800)
            base = cy - (cap + gap + pill_h) / 2 + cap
            text = self.ellipsize(score, SCORE_MAX_W, size, 800)
            self.ink_text(400 - self.ink_width(text, size) / 2, base, text, size)
        else:
            size = 76.0
            total = self.score_width(home_g, away_g, size)
            if total > SCORE_MAX_W:  # two-digit goals shrink to stay inside the circle
                size *= SCORE_MAX_W / total
                total = self.score_width(home_g, away_g, size)
            cap = _cap_height(size, 800)
            base = cy - (cap + gap + pill_h) / 2 + cap
            x = 400 - total / 2
            x += self.ink_text(x, base, home_g, size) + SCORE_GAP
            mid = base - cap / 2
            self.draw.rounded_rectangle(
                (_s(x), _s(mid - 3), _s(x + DASH_W), _s(mid + 3)), radius=_s(3), fill=DASH
            )
            self.ink_text(x + DASH_W + SCORE_GAP, base, away_g, size)
        if clock:
            self.pill(clock, base + gap, pill_h, STOPPED if stopped else LIVE)

    def ink_width(self, text: str, size: float) -> float:
        box = _ink_box(text, size, 800)
        return (box[2] - box[0]) / SCALE

    def score_width(self, home: str, away: str, size: float) -> float:
        return self.ink_width(home, size) + self.ink_width(away, size) + 2 * SCORE_GAP + DASH_W

    def ink_text(self, x: float, base: float, text: str, size: float) -> float:
        """Draw so the ink starts exactly at x; returns the ink width."""
        box = _ink_box(text, size, 800)
        self.draw.text(
            (_s(x) - box[0], _s(base)), text, font=_card_font(size, 800), fill=INK, anchor="ls"
        )
        return (box[2] - box[0]) / SCALE

    def pill(self, text: str, top: float, h: float, fill: tuple[int, int, int]) -> None:
        """Dot and clock text, padded evenly by ink and centred on the cap height."""
        size, dot, pad = 19, 8, 15
        font = _card_font(size, 750)
        box = _ink_box(text, size, 750)
        ink_w = (box[2] - box[0]) / SCALE
        w = pad + dot + 8 + ink_w + pad
        x0 = 400 - w / 2
        self.draw.rounded_rectangle(
            (_s(x0), _s(top), _s(x0 + w), _s(top + h)), radius=_s(h / 2), fill=fill
        )
        mid = top + h / 2
        self.draw.ellipse(
            (_s(x0 + pad), _s(mid - dot / 2), _s(x0 + pad + dot), _s(mid + dot / 2)),
            fill=(255, 255, 255),
        )
        base = mid + _cap_height(size, 750) / 2
        self.draw.text(
            (_s(x0 + pad + dot + 8) - box[0], _s(base)),
            text,
            font=font,
            fill=(255, 255, 255),
            anchor="ls",
        )

    # -- head to head ---------------------------------------------------
    def h2h(self, h2h: Mapping[str, float], top: float) -> None:
        """Goals per meeting either side, then home wins | draws | away wins."""
        x0, x1 = 40.0, WIDTH - 40.0
        row = top + 14
        self.text((x0, row), f"{h2h['home_avg']:.1f} goals a meeting", 17, 600, GREY, "ls")
        self.text((x1, row), f"{h2h['away_avg']:.1f} goals a meeting", 17, 600, GREY, "rs")
        self.text((400, row), f"Last {int(h2h['sample'])} meetings", 17, 750, INK, "ms")
        counts = (int(h2h["home_wins"]), int(h2h["draws"]), int(h2h["away_wins"]))
        self.wdl((x0, top + 26, x1, top + _STRIP_H), counts)

    def wdl(self, box: tuple[float, float, float, float], counts: tuple[int, int, int]) -> None:
        """Segments sized by share. A side with no wins keeps a pale "0 wins" stub."""
        x0, y0, x1, y1 = box
        total = sum(counts)
        if total <= 0:
            return
        tags = (
            f"{counts[0]} win{'s' if counts[0] != 1 else ''}",
            f"{counts[1]} draw{'s' if counts[1] != 1 else ''}",
            f"{counts[2]} win{'s' if counts[2] != 1 else ''}",
        )
        colours = (H2H_HOME, H2H_DRAW, H2H_AWAY)
        inks = ((255, 255, 255), INK, (255, 255, 255))
        shown = [
            (n, colours[i] if n else (232, 229, 220), inks[i] if n else GREY, tags[i])
            for i, n in enumerate(counts)
            if n or i != 1
        ]
        gap, stub = 3.0, 76.0
        stubs = sum(1 for n, *_ in shown if not n)
        room = (x1 - x0) - gap * (len(shown) - 1) - stub * stubs
        layer = Image.new("RGBA", self.img.size, (0, 0, 0, 0))
        pen = ImageDraw.Draw(layer)
        x = x0
        labels = []
        for i, (n, colour, ink, tag) in enumerate(shown):
            end = x1 if i == len(shown) - 1 else x + (room * n / total if n else stub)
            pen.rectangle((_s(x), _s(y0), _s(end), _s(y1)), fill=(*colour, 255))
            if end - x >= self.width(tag, 16, 750) + 14:
                labels.append(((x + end) / 2, tag, ink))
            x = end + gap
        clip = Image.new("L", self.img.size, 0)
        ImageDraw.Draw(clip).rounded_rectangle(
            (_s(x0), _s(y0), _s(x1), _s(y1)), radius=_s(8), fill=255
        )
        layer.putalpha(Image.composite(layer.getchannel("A"), clip, clip))
        self.img.alpha_composite(layer)
        for cx, tag, ink in labels:
            self.text((cx, (y0 + y1) / 2), tag, 16, 750, ink, "mm")


def _s(value: float) -> int:
    return round(value * SCALE)


_card_fonts: dict[tuple[float, int], ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}


def _card_font(size: float, weight: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Manrope at a weight; DejaVu/Arial if the bundled font is missing."""
    key = (round(size, 2), weight)
    if key not in _card_fonts:
        try:
            font = ImageFont.truetype(str(FONT_PATH), _s(size))
            font.set_variation_by_axes([weight])
        except (OSError, ValueError):
            font = _font(_s(size), bold=weight >= 650)
        _card_fonts[key] = font
    return _card_fonts[key]


_FALLBACK_REGULAR = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "C:\\Windows\\Fonts\\segoeui.ttf",
    "C:\\Windows\\Fonts\\arial.ttf",
)
_FALLBACK_BOLD = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "C:\\Windows\\Fonts\\segoeuib.ttf",
    "C:\\Windows\\Fonts\\arialbd.ttf",
)
_fallback_fonts: dict[tuple[float, bool], ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}
_glyphs: dict[str, bool] = {}
_NOTDEF = "\ue000"  # private use: Manrope draws its missing-glyph box for it


def _has_glyphs(text: str) -> bool:
    """Whether Manrope can draw every character (else it prints boxes)."""
    font = _card_font(20, 700)
    try:
        missing = bytes(font.getmask(_NOTDEF))
    except Exception:  # noqa: BLE001 - bitmap fallback font: nothing better to switch to
        return True
    for char in set(text):
        if char not in _glyphs:
            _glyphs[char] = char.isspace() or bytes(font.getmask(char)) != missing
        if not _glyphs[char]:
            return False
    return True


def _font_for(text: str, size: float, weight: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Manrope, or DejaVu for names in a script Manrope lacks (Arabic, Hebrew, Georgian)."""
    if _has_glyphs(text):
        return _card_font(size, weight)
    bold = weight >= 650
    key = (round(size, 2), bold)
    if key not in _fallback_fonts:
        for path in _FALLBACK_BOLD if bold else _FALLBACK_REGULAR:
            try:
                _fallback_fonts[key] = ImageFont.truetype(path, _s(size))
                break
            except OSError:
                continue
        else:
            _fallback_fonts[key] = _card_font(size, weight)
    return _fallback_fonts[key]


_raw: dict[str, bytes] = {}
_RAW_MAX = 300  # crests and flags; a few MB at most


def _get(url: str) -> bytes | None:
    """Image bytes for a feed URL, from memory when an earlier alert fetched it.

    The same match fires several alerts, so crests repeat. Failures are not
    remembered: a feed hiccup is retried on the next alert.
    """
    if not url.startswith("http"):
        return None
    if url in _raw:
        return _raw[url]
    data = _fetch(url)
    if data is not None:
        if len(_raw) >= _RAW_MAX:
            _raw.clear()
        _raw[url] = data
    return data


def _prefetch(urls: Iterable[str]) -> dict[str, bytes | None]:
    """Bytes for every crest/flag URL, the missing ones fetched at once.

    The render uses this result, so a URL that failed is not tried again
    (and its timeout not paid twice) within the same card.
    """
    wanted = list(dict.fromkeys(u for u in urls if u.startswith("http")))
    todo = [u for u in wanted if u not in _raw]
    if len(todo) > 1:
        with ThreadPoolExecutor(max_workers=len(todo)) as pool:
            got = dict(zip(todo, pool.map(_get, todo), strict=True))
    else:
        got = {u: _get(u) for u in todo}
    return {u: _raw.get(u, got.get(u)) for u in wanted}


_ink_boxes: dict[tuple[str, float, int], tuple[int, int, int, int]] = {}


def _ink_box(text: str, size: float, weight: int) -> tuple[int, int, int, int]:
    """Where the glyphs actually paint, in 2x px from the "ls" anchor.

    Pillow's getbbox starts at the pen position and ends at the advance, so
    side bearings (wide on a "1") would count as ink.
    """
    key = (text, round(size, 2), weight)
    if key not in _ink_boxes:
        font = _card_font(size, weight)
        ascent, descent = font.getmetrics() if hasattr(font, "getmetrics") else (size, size)
        pad = _s(size)
        probe = Image.new("L", (round(font.getlength(text)) + 2 * pad, ascent + descent + 2 * pad))
        ImageDraw.Draw(probe).text((pad, pad + ascent), text, font=font, fill=255, anchor="ls")
        box = probe.getbbox() or (pad, pad, pad, pad + ascent)
        _ink_boxes[key] = (box[0] - pad, box[1] - pad - ascent, box[2] - pad, box[3] - pad - ascent)
    return _ink_boxes[key]


def _cap_height(size: float, weight: int) -> float:
    box = _card_font(size, weight).getbbox("H0", anchor="ls")
    return -box[1] / SCALE


_flag_cache: dict[str, Image.Image] = {}


def _flag(url: str, raw: bytes | None) -> Image.Image | None:
    """The league country's flag, FLAG_H tall with softened corners, or None.

    A hairline keeps white-field flags (Japan, England) visible on the navy.
    Only good flags are cached, so a feed hiccup is retried next alert.
    """
    if not url.startswith("http"):
        return None
    if url in _flag_cache:
        return _flag_cache[url]
    if raw is None:
        return None
    try:
        src = Image.open(BytesIO(raw)).convert("RGBA")
    except Exception:  # noqa: BLE001 - the feed sometimes serves JSON at a flag URL
        logger.debug("flag decode failed for %s", url)
        return None
    if src.width < 4 or src.height < 4:
        return None
    h = _s(FLAG_H)
    w = max(1, round(src.width * h / src.height))
    if w > h * 2:  # Nepal-style or broken ratios stay inside a 2:1 box
        w = h * 2
    flag = src.resize((w, h), Image.Resampling.LANCZOS)
    radius = _s(2.5)
    clip = Image.new("L", (w, h), 0)
    ImageDraw.Draw(clip).rounded_rectangle((0, 0, w - 1, h - 1), radius=radius, fill=255)
    flag.putalpha(ImageChops.multiply(flag.getchannel("A"), clip))
    ImageDraw.Draw(flag).rounded_rectangle(
        (0, 0, w - 1, h - 1), radius=radius, outline=(255, 255, 255, 60), width=_s(1)
    )
    if len(_flag_cache) >= 256:
        _flag_cache.clear()
    _flag_cache[url] = flag
    return flag


_watermark_cache: list[Image.Image] = []


def _watermark() -> Image.Image:
    """The paper's watermark: rows at 45 degrees, ink at WATERMARK_OPACITY.

    Drawn once per process on a square big enough to cover the card after
    rotation, then cropped to the area under the band.
    """
    if _watermark_cache:
        return _watermark_cache[0]
    w, h = _s(WIDTH), _s(HEIGHT - BAND)
    side = int((w**2 + h**2) ** 0.5) + _s(40)
    mask = Image.new("L", (side, side), 0)  # full strength, scaled to opacity after rotating
    pen = ImageDraw.Draw(mask)
    font = _card_font(WATERMARK_SIZE, 800)
    word = WATERMARK_WORD
    step = font.getlength(word) + _s(WATERMARK_GAP)
    for row, y in enumerate(range(0, side, _s(WATERMARK_ROW))):
        x = -step + (step / 2 if row % 2 else 0)
        while x < side:
            pen.text((x, y), word, font=font, fill=255)
            x += step
    mask = mask.rotate(45, resample=Image.Resampling.BICUBIC)
    left, top = (side - w) // 2, (side - h) // 2
    mask = mask.crop((left, top, left + w, top + h))
    mask = mask.point(lambda v: round(v * WATERMARK_OPACITY))
    tile = Image.new("RGBA", (w, h), (*INK, 0))
    tile.putalpha(mask)
    _watermark_cache.append(tile)
    return _watermark_cache[0]


def _clock(minute: object, status: str) -> str:
    """ "62' · 2nd half", "Half-time", or whatever part of it is known."""
    try:
        mins = f"{int(minute)}'"  # type: ignore[arg-type]
    except (TypeError, ValueError):
        mins = f"{minute}'".replace("''", "'") if minute not in (None, "") else ""
    period = _PERIOD.get(status, status)
    if status in _STOPPED:
        return period
    return " · ".join(p for p in (mins, period) if p)


def _initials(name: str) -> str:
    words = [w for w in name.replace(".", " ").split() if w]
    keep = [w for w in words if w.lower() not in _NAME_NOISE] or words
    return "".join(w[0] for w in keep[:2]).upper() or "?"


def _shield(name: str, px: int) -> Image.Image:
    """A plain shield with the club's initials, for a missing crest."""
    tile = Image.new("RGBA", (px, px), (0, 0, 0, 0))
    pen = ImageDraw.Draw(tile)
    w, h = px * 0.72, px * 0.86
    x0, y0 = (px - w) / 2, (px - h) / 2
    shoulder = y0 + h * 0.08
    pen.polygon(
        [
            (x0, shoulder),
            (x0 + w / 2, y0),
            (x0 + w, shoulder),
            (x0 + w, y0 + h * 0.56),
            (x0 + w / 2, y0 + h),
            (x0, y0 + h * 0.56),
        ],
        fill=SHIELD,
        outline=SHIELD_LINE,
        width=max(2, round(px * 0.018)),
    )
    size = px / SCALE * 0.25
    pen.text(
        (px / 2, y0 + h * 0.44), _initials(name), font=_card_font(size, 800), fill=GREY, anchor="mm"
    )
    return tile


def _font(size: int, *, bold: bool) -> ImageFont.ImageFont:
    paths = _FONT_BOLD if bold else _FONT_REGULAR
    for path in paths:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    if bold:
        return _font(size, bold=False)
    return ImageFont.load_default()


def _ellipsize(
    draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_width: int
) -> str:
    if max_width <= 0:
        return text
    if draw.textbbox((0, 0), text, font=font)[2] <= max_width:
        return text
    stem = text
    while len(stem) > 1:
        stem = stem[:-1]
        label = stem.rstrip() + "..."
        if draw.textbbox((0, 0), label, font=font)[2] <= max_width:
            return label
    return "..."


def _country_label(raw: object, league: str) -> str:
    """Country as given, or "" when it adds nothing to the league name."""
    country = str(raw or "").strip()
    if not country or country.lower() in _NO_COUNTRY:
        return ""
    return "" if country.lower() in league.lower() else country


def _h2h(payload: Mapping[str, Any]) -> dict[str, float] | None:
    """Head-to-head numbers when the sample is big enough to show, else None."""
    raw = payload.get("h2h")
    if not isinstance(raw, Mapping):
        return None
    try:
        out = {
            key: float(raw.get(key))  # type: ignore[arg-type]
            for key in ("sample", "home_avg", "away_avg", "home_wins", "draws", "away_wins")
        }
    except (TypeError, ValueError):
        return None
    if out["sample"] < DEFAULT_MIN_SAMPLE:
        return None
    return out


# ---------------------------------------------------------------- crests
# _crest and _letter_badge are also what the recap cards draw with.


def _crest(url: str, name: str) -> tuple[Image.Image, tuple[int, int, int] | None]:
    """Crest on a transparent square, plus its dominant colour for the glow."""
    raw = _fetch(url) if url.startswith("http") else None
    if raw is not None:
        try:
            logo = _fit_logo(Image.open(BytesIO(raw)), CREST)
            return logo, _team_colour(logo)
        except Exception:  # noqa: BLE001 - fall through to letter badge
            logger.debug("crest decode failed for %s", name)
    return _letter_badge(name), None


def _fit_logo(src: Image.Image, size: int) -> Image.Image:
    """Fill the crest box, keeping transparency so the glow shows around it."""
    src = _clear_flat_background(src.convert("RGBA"))
    # Premultiplied while resampling, so clear edges do not pick up dark fringes.
    hi = ImageOps.contain(src.convert("RGBa"), (size * 2, size * 2), Image.Resampling.LANCZOS)
    if min(src.width, src.height) < size:
        hi = hi.filter(ImageFilter.GaussianBlur(0.55))
    fitted = hi.resize(
        (max(1, round(hi.width / 2)), max(1, round(hi.height / 2))),
        Image.Resampling.LANCZOS,
    ).convert("RGBA")
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    canvas.paste(
        fitted,
        ((size - fitted.width) // 2, (size - fitted.height) // 2),
    )
    return canvas


def _clear_flat_background(src: Image.Image) -> Image.Image:
    """Drop the white square some feed badges ship with (JPEGs, no alpha).

    Only when all four corners are opaque and near-white: flood from each
    corner, then pull the alpha in a pixel to lose the JPEG halo.
    """
    w, h = src.size
    corners = [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)]
    pixels = [src.getpixel(xy) for xy in corners]
    if not all(p[3] > 250 and min(p[:3]) > 215 for p in pixels):
        return src
    out = src.copy()
    for xy in corners:
        if out.getpixel(xy)[3]:
            ImageDraw.floodfill(out, xy, (255, 255, 255, 0), thresh=48)
    alpha = out.getchannel("A").filter(ImageFilter.MinFilter(3))
    out.putalpha(alpha.filter(ImageFilter.GaussianBlur(0.6)))
    return out


def _team_colour(logo: Image.Image) -> tuple[int, int, int] | None:
    """Most common saturated colour in the crest, or None for white/black/grey crests."""
    small = logo.resize((48, 48), Image.Resampling.BILINEAR)
    buckets: Counter[tuple[int, int, int]] = Counter()
    sums: dict[tuple[int, int, int], list[int]] = {}
    opaque = 0
    for r, g, b, a in small.get_flattened_data():
        if a < 200:
            continue
        opaque += 1
        _, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        if s < 0.35 or v < 0.25:
            continue
        key = (r // 32, g // 32, b // 32)
        buckets[key] += 1
        acc = sums.setdefault(key, [0, 0, 0])
        acc[0] += r
        acc[1] += g
        acc[2] += b
    if not buckets:
        return None
    key, count = buckets.most_common(1)[0]
    if count < opaque * 0.04:
        return None
    r, g, b = sums[key]
    return (r // count, g // count, b // count)


def _letter_badge(name: str) -> Image.Image:
    canvas = Image.new("RGBA", (CREST, CREST), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    radius = max(8, round(CREST * 28 / 112))
    draw.rounded_rectangle((0, 0, CREST - 1, CREST - 1), radius=radius, fill=(24, 48, 78))
    letter = (name.strip()[:1] or "?").upper()
    font = _font(max(24, round(CREST * 56 / 112)), bold=True)
    bbox = draw.textbbox((0, 0), letter, font=font)
    draw.text(
        ((CREST - (bbox[2] - bbox[0])) / 2, (CREST - (bbox[3] - bbox[1])) / 2 - 4),
        letter,
        font=font,
        fill=CREAM,
    )
    return canvas


def _fetch(url: str) -> bytes | None:
    try:
        req = Request(  # noqa: S310 - HTTPS team badges from the football feed
            url,
            headers={"User-Agent": "Kalchas/3.0"},
        )
        with urlopen(req, timeout=4) as resp:  # noqa: S310
            data = resp.read(400_000)
        return data or None
    except Exception:  # noqa: BLE001
        return None
