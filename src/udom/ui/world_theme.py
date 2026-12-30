"""Visual themes that belong to generated universes: colors, border, motion, crest, status bar.

A theme is plain data in ``universe.json``. It may come from the AI or from another player's
shared universe, so ``normalize_visual_theme()`` checks every field before anything is drawn.
"""

from __future__ import annotations

import colorsys
import hashlib
import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

WORLD_PREFIX = "world:"
_WORLD_ID = re.compile(r"world:[a-z0-9_]{1,80}")
RGB = tuple[int, int, int]

BASE_COLORS: dict[str, RGB] = {
    "white": (220, 220, 215),
    "grey": (140, 140, 140),
    "green": (95, 200, 95),
    "yellow": (225, 190, 70),
    "brown": (190, 120, 60),
    "cyan": (90, 200, 210),
    "blue": (95, 135, 225),
    "magenta": (200, 105, 200),
    "red": (235, 85, 85),
}
FRAME_COLORS = ("red", "green", "yellow", "blue", "magenta", "cyan", "white", "grey")
# Bright accents that screens name directly, and the color each one is a shade of.
_ACCENTS: dict[str, str] = {
    "x230": "white",
    "x222": "yellow",
    "x180": "brown",
    "x159": "cyan",
    "x187": "white",
    "x83": "green",
    "x77": "green",
    "x226": "yellow",
    "x184": "yellow",
}


@dataclass(frozen=True)
class FrameStyle:
    """Glyphs of a still inner border, in the order of ``_frame_layout``."""

    glyphs: str
    marks_every: tuple[int, int]
    caps: tuple[str, str]
    ruler: str


FRAME_STYLES: dict[str, FrameStyle] = {
    "light": FrameStyle("┌─┐│└┘┬┴├┤", (10, 5), ("┤", "├"), "─"),
    "heavy": FrameStyle("┏━┓┃┗┛┳┻┣┫", (12, 6), ("┫", "┣"), "━"),
    "double": FrameStyle("╔═╗║╚╝╦╩╠╣", (16, 4), ("╣", "╠"), "═"),
    "pillared": FrameStyle("╓─╖║╙╜╥╨╟╢", (9, 4), ("╢", "╟"), "┄"),
    "gilded": FrameStyle("╒═╕│╘╛╤╧╞╡", (11, 3), ("╡", "╞"), "╍"),
    "round": FrameStyle("╭─╮│╰╯┬┴├┤", (18, 7), ("┤", "├"), "╌"),
}
MOTIONS = ("drift", "rise", "circle", "pulse", "twinkle")
SPEEDS = {"slow": 320, "normal": 230, "fast": 150}

_EXTRA_GLYPHS = frozenset("·°«»‹›†‡¤")
_NOT_IN_BANDS = frozenset("()[]<>{}-_=")


@dataclass(frozen=True)
class WorldTheme:
    """A checked theme, ready to draw."""

    id: str
    name: str
    color_map: dict[str, str]
    dim_map: dict[str, str]
    inner_color: str
    outer_color: str
    frame: FrameStyle
    motion: str
    band: str
    side: str
    crest: tuple[tuple[str, str, str], ...]
    hud: tuple[str, ...]
    tick_ms: int

    @property
    def comet(self) -> str:
        """The part of the band that runs along rulers and the chat divider."""
        return "".join(ch for ch in self.band if ch != " ")[:6]


def _xterm_rgb(index: int) -> RGB:
    if index >= 232:
        level = 8 + (index - 232) * 10
        return level, level, level
    index -= 16
    steps = (0, 95, 135, 175, 215, 255)
    return steps[index // 36], steps[index // 6 % 6], steps[index % 6]


_XTERM: dict[int, RGB] = {i: _xterm_rgb(i) for i in range(16, 256)}


def _nearest(rgb: RGB, taken: Iterable[str] = ()) -> str:
    """Return the ``x<n>`` terminal color closest to ``rgb`` that isn't in ``taken``."""
    skip = set(taken)
    free = (i for i in _XTERM if f"x{i}" not in skip)
    best = min(
        free,
        key=lambda i: sum(
            weight * (a - b) ** 2
            for weight, a, b in zip((3, 4, 2), rgb, _XTERM[i], strict=True)
        ),
    )
    return f"x{best}"


def luminance(rgb: RGB) -> float:
    """Return the WCAG relative luminance, from 0 (black) to 1 (white)."""
    parts = [c / 255 for c in rgb]
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in parts)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def spec_rgb(spec: str) -> RGB:
    """Return the RGB value of an ``x<n>`` color."""
    return _XTERM[int(spec[1:])]


def _mix(a: RGB, b: RGB, share: float) -> RGB:
    r, g, bl = (round(x + (y - x) * share) for x, y in zip(a, b, strict=True))
    return r, g, bl


def _readable(rgb: RGB, least: float) -> RGB:
    """Lighten ``rgb`` until text in it stands out on a black terminal."""
    for step in range(21):
        lighter = _mix(rgb, (255, 255, 255), step / 20)
        if luminance(spec_rgb(_nearest(lighter))) >= least:
            return lighter
    return 255, 255, 255


def _keeps_meaning(name: str, rgb: RGB) -> bool:
    """Red warns and green is safe everywhere in the game, so those two keep their hue."""
    if name not in ("red", "green"):
        return True
    hue, _, saturation = colorsys.rgb_to_hls(*(c / 255 for c in rgb))
    degrees = hue * 360
    if saturation < 0.25:
        return False
    return degrees <= 25 or degrees >= 335 if name == "red" else 70 <= degrees <= 170


def _color_maps(colors: Mapping[str, RGB]) -> tuple[dict[str, str], dict[str, str]]:
    normal: dict[str, str] = {}
    for name, base in BASE_COLORS.items():
        rgb = colors.get(name, base)
        if not _keeps_meaning(name, rgb):
            rgb = base
        least = 0.5 if name == "white" else 0.175
        # Two names must never look the same: they tell things apart.
        normal[name] = _nearest(_readable(rgb, least), normal.values())
    dim: dict[str, str] = {}
    for name in BASE_COLORS:
        faded = _nearest(_mix((0, 0, 0), spec_rgb(normal[name]), 0.55))
        dim[name] = faded
        dim.setdefault(normal[name], faded)
    accents = {
        spec: _nearest(_readable(_mix(spec_rgb(spec), spec_rgb(normal[name]), 0.5), 0.175))
        for spec, name in _ACCENTS.items()
    }
    return {**normal, **accents}, dim


def _is_glyph(ch: str) -> bool:
    if ch == " " or ch in _EXTRA_GLYPHS or "!" <= ch <= "~":
        return True
    return "\u2500" <= ch <= "\u25ff" and unicodedata.east_asian_width(ch) not in ("W", "F")


def _band(raw: Any, least: int, most: int) -> str | None:
    """Return a pattern that visibly moves when it is shifted, or ``None``."""
    if not isinstance(raw, str):
        return None
    text = "".join(
        ch
        for ch in raw
        if _is_glyph(ch) and ch not in _NOT_IN_BANDS and not (ch.isascii() and ch.isalnum())
    )[:most]
    filled = sum(ch != " " for ch in text)
    if len(text) < least or len(set(text)) < 2 or filled * 6 < len(text):
        return None
    return text


def _picture(raw: Any, rows: int, width: int) -> tuple[str, ...] | None:
    """Return ``rows`` lines padded to one width, or ``None``."""
    if not isinstance(raw, (list, tuple)) or len(raw) != rows:
        return None
    lines = [str(line).rstrip() for line in raw]
    if any(len(line) > width or not all(map(_is_glyph, line)) for line in lines):
        return None
    if not any(line.strip() for line in lines):
        return None
    return tuple(lines)


def _crest(raw: Any) -> tuple[tuple[str, str, str], ...]:
    frames = [_picture(frame, 3, 32) for frame in raw[:6]] if isinstance(raw, list) else []
    if not frames or None in frames:
        return ()
    width = max(len(line) for frame in frames for line in frame or ())
    return tuple(
        (a.ljust(width), b.ljust(width), c.ljust(width)) for a, b, c in frames if frames
    )


def _hud(raw: Any) -> tuple[str, ...]:
    if not isinstance(raw, list):
        return ()
    frames = [_picture([frame], 1, 8) for frame in raw[:8]]
    if len(frames) < 2 or None in frames:
        return ()
    width = max(len(frame[0]) for frame in frames if frame)
    found = tuple(frame[0].ljust(width) for frame in frames if frame)
    return found if len(set(found)) > 1 else ()


def _hex_rgb(raw: Any) -> RGB | None:
    if not isinstance(raw, str) or not re.fullmatch(r"#?[0-9a-fA-F]{6}", raw.strip()):
        return None
    digits = raw.strip().lstrip("#")
    return int(digits[:2], 16), int(digits[2:4], 16), int(digits[4:], 16)


def fallback_visual_theme(world_concept: Mapping[str, Any], seed: int) -> dict[str, Any]:
    """Make a theme from a world's palette and cursor, without an AI call."""
    aesthetic = world_concept.get("aesthetic")
    aesthetic = aesthetic if isinstance(aesthetic, Mapping) else {}
    palette = [
        c for c in aesthetic.get("palette") or () if isinstance(c, str) and c in FRAME_COLORS
    ]
    name = str(world_concept.get("name") or "Unwritten World")
    roll = hashlib.sha256(f"{seed}|{name}|{aesthetic.get('motif', '')}".encode()).digest()

    def pick(options: Sequence[Any], at: int) -> Any:
        return options[roll[at] % len(options)]

    palette = list(dict.fromkeys([*palette, pick(FRAME_COLORS[:6], 0), "yellow", "cyan"]))
    inner, outer = palette[:2]
    tint = BASE_COLORS[inner]
    colors = {
        color: _mix(rgb, tint, 0.1 + roll[1] / 255 * 0.2) for color, rgb in BASE_COLORS.items()
    }
    glitter = world_concept.get("cursor_glitter")
    raw_sparks = glitter.get("glyphs") if isinstance(glitter, Mapping) else None
    sparks = [
        str(ch)
        for ch in raw_sparks or ()
        if len(str(ch)) == 1 and str(ch) not in _NOT_IN_BANDS and not str(ch).isalnum()
    ]
    sparks = [*sparks, "*", "+", "."][:4]
    a, b, c = sparks[:3]
    shade = pick(("░▒▓▒░", "▄▀▄", "·∙•∙·".replace("∙", "°").replace("•", "*"), "▪▫▪"), 2)
    gap = " " * (2 + roll[3] % 4)
    frame = pick(tuple(FRAME_STYLES), 4)
    tl, hz, tr, vt, bl, br, mark_t, mark_b = FRAME_STYLES[frame].glyphs[:8]
    top, low = f"{tl}{hz}{mark_t}{hz}{tr}", f"{bl}{hz}{mark_b}{hz}{br}"
    wall = f"{vt}{shade[1]}{vt}{shade[1]}{vt}"
    crest = [
        [
            f"{top}  {x} .-^-. {y}  {top}",
            f"{wall}  {y} ( {z} ) {x}  {wall}",
            f"{low}  {x} '-v-' {y}  {low}",
        ]
        for x, y, z in ((a, " ", b), (" ", a, c), (c, " ", a), (" ", c, b))
    ]
    return {
        "name": name,
        "colors": {k: "#{:02x}{:02x}{:02x}".format(*rgb) for k, rgb in colors.items()},
        "inner_color": inner,
        "outer_color": outer,
        "frame": frame,
        "motion": pick(MOTIONS, 5),
        "band": f"{shade}{gap}{a}{gap}{b} {c}{gap}",
        "side": f"{shade[0]} {a}  {c}  ",
        "crest": crest,
        "hud": [f"{a} {b} {c}", f"{b} {c} {a}", f"{c} {a} {b}"],
        "speed": pick(tuple(SPEEDS), 6),
    }


def _short_name(name: str, most: int = 20) -> str:
    """Cut a long name at its subtitle or between two words, so it fits in Settings."""
    if len(name) > most:
        name = name.split(":")[0].strip()
    if len(name) > most:
        name = name[: most + 1].rpartition(" ")[0] or name[:most]
    return name.strip()


def normalize_visual_theme(
    raw: Any, world_concept: Mapping[str, Any] | None = None, seed: int = 0
) -> dict[str, Any] | None:
    """Return ``raw`` with each unusable part replaced, or ``None`` if it isn't a theme."""
    if not isinstance(raw, Mapping):
        return None
    out = fallback_visual_theme(world_concept or {}, seed)
    name = " ".join("".join(ch for ch in str(raw.get("name", "")) if ch.isprintable()).split())
    if name:
        out["name"] = name
    out["name"] = _short_name(out["name"])
    colors = raw.get("colors")
    if isinstance(colors, Mapping):
        out["colors"].update(
            {k: colors[k] for k in BASE_COLORS if _hex_rgb(colors.get(k)) is not None}
        )
    inner, outer = raw.get("inner_color"), raw.get("outer_color")
    if inner in FRAME_COLORS and outer in FRAME_COLORS and inner != outer:
        out["inner_color"], out["outer_color"] = inner, outer
    for key, allowed in (("frame", FRAME_STYLES), ("motion", MOTIONS), ("speed", SPEEDS)):
        if isinstance(raw.get(key), str) and raw[key] in allowed:
            out[key] = raw[key]
    out["band"] = _band(raw.get("band"), 6, 40) or out["band"]
    out["side"] = _band(raw.get("side"), 4, 16) or out["side"]
    out["crest"] = [list(frame) for frame in _crest(raw.get("crest"))] or out["crest"]
    out["hud"] = list(_hud(raw.get("hud"))) or out["hud"]
    return out


def build_world_theme(theme_id: str, raw: Any) -> WorldTheme | None:
    """Turn stored theme data into something to draw with, or return ``None``."""
    data = normalize_visual_theme(raw)
    if data is None:
        return None
    color_map, dim_map = _color_maps(
        {k: rgb for k, v in data["colors"].items() if (rgb := _hex_rgb(v)) is not None}
    )
    return WorldTheme(
        id=theme_id,
        name=data["name"],
        color_map=color_map,
        dim_map=dim_map,
        inner_color=data["inner_color"],
        outer_color=data["outer_color"],
        frame=FRAME_STYLES[data["frame"]],
        motion=data["motion"],
        band=data["band"],
        side=data["side"],
        crest=_crest(data["crest"]),
        hud=_hud(data["hud"]),
        tick_ms=SPEEDS[data["speed"]],
    )


_THEMES: dict[str, WorldTheme] = {}


def register_world_themes(universes: Iterable[Mapping[str, Any]]) -> None:
    """Offer the themes of these universes, replacing those offered before."""
    found: dict[str, WorldTheme] = {}
    for meta in universes:
        theme_id = f"{WORLD_PREFIX}{meta.get('universe_id', '')}"
        if is_world_theme_id(theme_id):
            theme = build_world_theme(theme_id, meta.get("visual_theme"))
            if theme is not None:
                found[theme_id] = theme
    _THEMES.clear()
    _THEMES.update(found)


def is_world_theme_id(raw: Any) -> bool:
    return isinstance(raw, str) and _WORLD_ID.fullmatch(raw) is not None


def world_theme(theme_id: str) -> WorldTheme | None:
    """Return the theme, or ``None`` if its universe is gone or it is a built-in one."""
    return _THEMES.get(theme_id)


def world_theme_ids() -> tuple[str, ...]:
    return tuple(_THEMES)


def border_cells(
    theme: WorldTheme, width: int, bottom_y: int, tick: int
) -> list[tuple[int, int, str]]:
    """Return ``(x, y, glyph)`` for the moving outer border at ``tick``."""
    band, side = theme.band, theme.side
    n, m = len(band), len(side)
    right = width - 1
    cells: list[tuple[int, int, str]] = []
    if theme.motion == "circle":
        path = [(x, 0) for x in range(width)]
        path += [(right, y) for y in range(1, bottom_y)]
        path += [(x, bottom_y) for x in range(right, -1, -1)]
        path += [(0, y) for y in range(bottom_y - 1, 0, -1)]
        return [(x, y, band[(i - tick) % n]) for i, (x, y) in enumerate(path)]
    for x in range(width):
        if theme.motion == "pulse":
            top = low = band[(abs(x - width // 2) - tick) % n]
        elif theme.motion == "twinkle":
            top = band[(x * 5 + tick * (x % 3 + 1)) % n]
            low = band[(x * 3 + tick * ((x + 1) % 3 + 1)) % n]
        else:
            way = tick if theme.motion == "drift" else -tick
            top, low = band[(x - way * 2) % n], band[(x + way) % n]
        cells += [(x, 0, top), (x, bottom_y, low)]
    for y in range(1, bottom_y):
        if theme.motion == "pulse":
            left_ch = right_ch = side[(abs(y - bottom_y // 2) - tick) % m]
        elif theme.motion == "twinkle":
            left_ch = side[(y * 3 + tick * (y % 2 + 1)) % m]
            right_ch = side[(y * 5 + tick * ((y + 1) % 2 + 1)) % m]
        else:
            way = tick if theme.motion == "drift" else -tick
            left_ch, right_ch = side[(y - way) % m], side[(y - way + m // 2) % m]
        cells += [(0, y, left_ch), (right, y, right_ch)]
    return cells


def comet_cells(theme: WorldTheme, length: int, tick: int) -> list[tuple[int, str]]:
    """Return ``(offset, glyph)`` for the accent that runs along a line of ``length`` cells."""
    comet = theme.comet
    if length <= 0 or not comet:
        return []
    size = len(comet)
    if theme.motion == "twinkle":
        spots = max(1, length // 12)
        cells = [
            ((i * 12 + tick * 5 + i * tick) % length, comet[(i + tick) % size])
            for i in range(spots)
        ]
    elif theme.motion == "pulse":
        reach = tick * 2 % (length // 2 + size)
        cells = [
            (length // 2 + way * (reach - i), ch)
            for i, ch in enumerate(comet)
            if reach >= i
            for way in (-1, 1)
        ]
    else:
        run = length + size
        if theme.motion == "circle":
            at = tick * 2 % (2 * run)
            head = at if at < run else 2 * run - at
        else:
            head = tick * 2 % run
            if theme.motion == "rise":
                head = length - 1 - head
        back = 1 if theme.motion == "rise" else -1
        cells = [(head + back * i, ch) for i, ch in enumerate(comet)]
    return [(at, ch) for at, ch in cells if 0 <= at < length]
