"""Changes a borrowed picture a little, so that it does not look copied from another world."""

from __future__ import annotations

import base64
import colorsys
import math
import random
from functools import lru_cache
from typing import Any

from udom.ui.art import _color_name, _pixels, compact_art, dominant_colors

# Hue in degrees, saturation, and how much of the brightness stays.
_PAINTS = {
    "red": (0, 0.75, 0.9),
    "brown": (26, 0.6, 0.72),
    "yellow": (50, 0.75, 1.0),
    "green": (115, 0.6, 0.85),
    "cyan": (182, 0.6, 0.95),
    "blue": (225, 0.65, 0.95),
    "magenta": (300, 0.6, 0.9),
    "grey": (0, 0.05, 0.75),
    "white": (0, 0.03, 1.15),
}
_GREY_SATURATION = 0.22
_FAINT = 0.1  # Pale shades of a color still belong to it.
_HUE_REACH = 35  # Degrees. Shades of the main color change, a lamp or a strap does not.


def bend_art(thumb: dict[str, Any], seed: str, color: str = "") -> dict[str, Any]:
    """Return a slightly warped copy, with its main color changed to ``color`` if it lacks it.

    The same ``seed`` always gives the same picture. An unusable picture comes back as it is.
    """
    steps = _pixels(thumb)
    if not steps:
        return thumb
    fields = _bent(steps, int(thumb["w"]), int(thumb["h"]), seed, color)
    if not fields:
        return thumb
    kept = {k: v for k, v in thumb.items() if k not in ("img", "steps", "rgb", "frames")}
    return {**kept, **fields}


@lru_cache(maxsize=128)
def _bent(
    steps: tuple[str, ...], width: int, height: int, seed: str, color: str
) -> dict[str, Any]:
    """Return the fields that hold the new pixels, or nothing if the old ones are damaged."""
    try:
        frames = [base64.b64decode(step, validate=True) for step in steps]
    except ValueError:
        return {}
    if any(len(frame) != width * height * 3 for frame in frames):
        return {}
    main = dominant_colors({"w": width, "h": height, "rgb": steps[0]})
    if color in _PAINTS and main and color not in main:
        frames = _repaint(frames, main[0], color)
    sources = _warp(width, height, seed)
    first, *more = (
        base64.b64encode(b"".join([frame[i : i + 3] for i in sources])).decode("ascii")
        for frame in frames
    )
    raw = {"w": width, "h": height, "rgb": first, **({"frames": more} if more else {})}
    try:
        return compact_art(raw)
    except ImportError:
        return raw


def _warp(width: int, height: int, seed: str) -> list[int]:
    """Return for every pixel where its color comes from, as an offset into the RGB data."""
    rng = random.Random(seed)
    phase, phase2 = rng.uniform(0, math.tau), rng.uniform(0, math.tau)
    wave = 0.02 * rng.uniform(0.7, 1.3)
    taper, lift = (rng.choice((-1, 1)) * rng.uniform(0.04, 0.09) for _ in range(2))
    across = [2 * x / max(1, width - 1) - 1 for x in range(width)]
    down = [2 * y / max(1, height - 1) - 1 for y in range(height)]
    rises = [lift * (u * u - 0.5) + wave * math.sin(phase2 + 3 * u) for u in across]
    out = []
    for v in down:
        stretch, shift = 1 + taper * v, 2 * wave * math.sin(phase + 4 * v)
        for u, rise in zip(across, rises, strict=True):
            x = round((u * stretch + shift + 1) / 2 * (width - 1))
            y = round((v + rise + 1) / 2 * (height - 1))
            # Past the edge, the edge itself is repeated.
            out.append(
                3 * (min(height - 1, max(0, y)) * width + min(width - 1, max(0, x)))
            )
    return out


def _middle_hue(frame: bytes, name: str) -> float:
    """Return the average hue of the pixels that have this color name, in degrees."""
    east = north = 0.0
    for i in range(0, len(frame) - 2, 21):
        pixel = (frame[i], frame[i + 1], frame[i + 2])
        if max(pixel) > 40 and _color_name(pixel) == name:
            angle = math.tau * colorsys.rgb_to_hsv(*(c / 255 for c in pixel))[0]
            east, north = east + math.cos(angle), north + math.sin(angle)
    return math.degrees(math.atan2(north, east))


def _repaint(frames: list[bytes], old: str, new: str) -> list[bytes]:
    hue, saturation, light = _PAINTS[new]
    was_grey, old_hue = old in ("grey", "white"), _middle_hue(frames[0], old)
    known: dict[bytes, bytes] = {}

    def _paint(pixel: bytes) -> bytes:
        h, s, v = colorsys.rgb_to_hsv(*(c / 255 for c in pixel))
        if was_grey:
            changes = s < _GREY_SATURATION
        else:
            away = abs((h * 360 - old_hue + 180) % 360 - 180)
            changes = s >= _FAINT and away <= _HUE_REACH
        if not changes:
            return pixel
        rgb = colorsys.hsv_to_rgb(hue / 360, saturation, min(1.0, v * light))
        return bytes(round(c * 255) for c in rgb)

    out = []
    for frame in frames:
        pixels = [frame[i : i + 3] for i in range(0, len(frame), 3)]
        for pixel in set(pixels) - known.keys():
            known[pixel] = _paint(pixel)
        out.append(b"".join([known[p] for p in pixels]))
    return out
