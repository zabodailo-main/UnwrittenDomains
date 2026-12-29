"""Turning pictures of the hero: cutting them from a sheet, and coloring what is worn.

The sheet paints each part of the outfit in one key color. Replacing these hues in the finished
picture dresses the hero in anything, without a new drawing.
"""

from __future__ import annotations

import base64
import colorsys
from collections.abc import Mapping
from functools import cache, lru_cache
from statistics import median
from typing import Any

from udom.ui.art import (
    _BASIC_COLORS,
    _BLACK_LEVEL,
    _cut_lines,
    _decode,
    _erase_grid_lines,
    _gamma,
    _is_clean_cell,
    _pixels,
    _thumbnail,
    _xterm_rgb,
    compact_art,
)

ANGLES = 8
# The hue range, in degrees, and the lowest saturation of each key color. Skin and hair, at about
# 15 to 45 degrees, and greys lie outside all of them.
KEYS: dict[str, tuple[int, int, float]] = {
    "off_hand": (50, 80, 0.55),
    "body": (80, 163, 0.4),
    "weapon": (163, 208, 0.4),
    "feet": (208, 275, 0.4),
    "head": (275, 338, 0.4),
}
_MORE_COLORS = {"grey": (150, 150, 155), "brown": (150, 95, 50), "black": (60, 60, 65)}
# A drawn figure may be this much larger or smaller than the others of its row.
_MAX_RESIZE = 1.2
_MIN_FRAMES = 5

Outfit = Mapping[str, tuple[str, str]]


def _mask(image: Any, part: str) -> Any:
    """Return a mask of the pixels in the key color of ``part``."""
    from PIL import ImageChops

    low, high, least = KEYS[part]
    hue, saturation, value = image.convert("HSV").split()
    hues = hue.point([255 if low <= h * 360 / 255 <= high else 0 for h in range(256)])
    strong = saturation.point([255 if s >= least * 255 else 0 for s in range(256)])
    lit = value.point([255 if v > 48 else 0 for v in range(256)])
    return ImageChops.multiply(ImageChops.multiply(hues, strong), lit)


def _lit_box(image: Any) -> tuple[int, int, int, int] | None:
    value = image.convert("HSV").getchannel("V")
    box: tuple[int, int, int, int] | None = value.point(
        [255 if v > 48 else 0 for v in range(256)]
    ).getbbox()
    return box


def _middle(mask: Any) -> float | None:
    """Return the average column of the lit pixels of a mask."""
    from PIL import Image

    columns = mask.resize((mask.width, 1), Image.Resampling.BOX).tobytes()
    total = sum(columns)
    return sum(x * v for x, v in enumerate(columns)) / total if total else None


def _line_up(cells: list[Any]) -> list[Any]:
    """Put figures on one spot: feet on the same line, bodies on the same axis, equally tall."""
    from PIL import Image

    placed = []
    for cell in cells:
        box = _lit_box(cell) or (0, 0, *cell.size)
        # A raised weapon must not count as height, nor a held-out one shift the axis.
        head = _mask(cell, "head").getbbox()
        axis = _middle(_mask(cell, "body"))
        placed.append(
            [cell, box, box[3] - (head or box)[1], (box[0] + box[2]) / 2 if axis is None else axis]
        )
    usual = median(p[2] for p in placed)
    for p in placed:
        cell, box, tall, axis = p
        scale = usual / max(1, tall)
        if not 1 / _MAX_RESIZE <= scale <= _MAX_RESIZE:
            scale = 1.0
        size = (max(1, round(cell.width * scale)), max(1, round(cell.height * scale)))
        p[0] = cell.resize(size, Image.Resampling.BICUBIC)
        p[1] = tuple(round(n * scale) for n in box)
        p[3] = axis * scale
    side = max(max(axis - box[0], box[2] - axis) for _, box, _, axis in placed)
    width, height = 2 * round(side) + 4, max(box[3] - box[1] for _, box, _, _ in placed) + 2
    out = []
    for cell, box, _, axis in placed:
        canvas = Image.new("RGB", (width, height))
        canvas.paste(cell.crop(box), (round(width / 2 - axis + box[0]), height - box[3] + box[1]))
        out.append(canvas)
    return out


def slice_turns(data: bytes) -> list[dict[str, Any] | None]:
    """Cut a sheet with ``ANGLES`` turning figures, one per row, into moving pictures.

    A view that is missing is replaced by the mirrored view from the other side. A row without
    a front view, or with too few views, becomes ``None``. Raises ``ValueError`` if the image
    is unusable.
    """
    from PIL import ImageOps

    sheet = _decode(data)
    if min(sheet.size) < ANGLES * 32:
        raise ValueError("image is too small")
    _erase_grid_lines(sheet, ANGLES)
    xs, ys = _cut_lines(sheet, ANGLES, axis=0), _cut_lines(sheet, ANGLES, axis=1)
    out: list[dict[str, Any] | None] = []
    for row in range(ANGLES):
        views: list[Any] = []
        for col in range(ANGLES):
            cell = sheet.crop((xs[col], ys[row], xs[col + 1], ys[row + 1]))
            views.append(cell if _is_clean_cell(cell.convert("HSV")) else None)
        drawn = sum(v is not None for v in views)
        if views[0] is None or drawn < _MIN_FRAMES:
            out.append(None)
            continue
        turns = [
            view if view is not None or views[-i] is None else ImageOps.mirror(views[-i])
            for i, view in enumerate(views)
        ]
        frames = _line_up([t for t in turns if t is not None])
        gamma = _gamma(frames[0])
        first, *rest = (_thumbnail(f, gamma) for f in frames)
        out.append(compact_art({**first, "frames": [f["rgb"] for f in rest]}))
    return out


def _rgb(color: str) -> tuple[int, int, int]:
    if color[:1] == "x" and color[1:].isdigit() and 16 <= int(color[1:]) <= 255:
        return _xterm_rgb(int(color[1:]))
    return _MORE_COLORS.get(color) or _BASIC_COLORS.get(color) or _MORE_COLORS["grey"]


def _shade(value: float, material: str, x: int, y: int) -> tuple[float, float]:
    """Return how bright a pixel of a material is, and how much of it is a white gleam."""
    if material == "cloth":
        return 0.4 + 0.5 * value, 0.0
    if material == "mail":
        return value * (1.05 if (x // 2 + y // 2) % 2 else 0.6), 0.0
    if material == "metal":
        return 0.1 + 1.0 * value**1.5, max(0.0, value - 0.8) * 2.5
    return 0.15 + 0.7 * value, 0.0


def dress(thumb: dict[str, Any], outfit: Outfit) -> dict[str, Any]:
    """Return a picture whose key colors are replaced by those of ``outfit``.

    It maps parts of ``KEYS`` to a color name and a material: cloth, leather, mail or metal.
    """
    steps = _pixels(thumb)
    if not steps:
        return thumb
    first, *rest = _dress(steps, thumb["w"], tuple(sorted((p, *how) for p, how in outfit.items())))
    return {"w": thumb["w"], "h": thumb["h"], "pixel_aspect": 1, "rgb": first, "frames": rest}


@lru_cache(maxsize=8)
def _dress(
    steps: tuple[str, ...], width: int, outfit: tuple[tuple[str, str, str], ...]
) -> tuple[str, ...]:
    parts = [(*KEYS[part], _rgb(color), material) for part, color, material in outfit]

    @cache
    def _find(pixel: bytes) -> tuple[float, tuple[int, int, int], str] | None:
        hue, saturation, value = colorsys.rgb_to_hsv(*(c / 255 for c in pixel))
        for low, high, least, rgb, material in parts:
            if low <= hue * 360 <= high and saturation >= least:
                return value, rgb, material
        return None

    out = []
    for step in steps:
        raw = bytearray(base64.b64decode(step))
        for at in range(0, len(raw), 3):
            pixel = bytes(raw[at : at + 3])
            found = _find(pixel) if max(pixel) > _BLACK_LEVEL else None
            if found is None:
                continue
            value, rgb, material = found
            y, x = divmod(at // 3, width)
            light, gleam = _shade(value, material, x, y)
            for i, c in enumerate(rgb):
                lit = c * light
                raw[at + i] = min(255, max(0, round(lit + (255 - lit) * min(1.0, gleam))))
        out.append(base64.b64encode(bytes(raw)).decode("ascii"))
    return tuple(out)
