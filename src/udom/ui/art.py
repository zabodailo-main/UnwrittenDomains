"""Convert images into colored ASCII art that fits a terminal pane."""

from __future__ import annotations

import base64
import binascii
import colorsys
import io
import math
from collections import Counter
from functools import lru_cache
from typing import Any

ASCII_RAMP = " .:-=+*#%@"
ART_STYLES: tuple[str, ...] = ("ascii", "blocks")
THUMB_WIDTH = 80
THUMB_HEIGHT = 40
THUMB_PIXEL_HEIGHT = 80
_MAX_PORTRAIT_COLORS = 12

_MAX_IMAGE_PIXELS = 4096 * 4096
# JPEG noise in black areas would become visible specks after brightening.
_BLACK_LEVEL = 18
# Solid half-blocks fill 100% of a cell, so dim the ASCII-brightened thumbnail
# while preserving dark hues against xterm-256 grayscale collapse.
_BLOCK_BLACK_LEVEL = 28
_BLOCK_GAMMA = 1.55
_BLOCK_VALUE_SCALE = 0.60
_BLOCK_SAT_BOOST = 1.35
_MAX_CUT_FRACTION = 0.1
_CUBE_LEVELS = (0, 95, 135, 175, 215, 255)
_BASIC_COLORS: dict[str, tuple[int, int, int]] = {
    "red": (205, 0, 0),
    "green": (0, 205, 0),
    "yellow": (205, 205, 0),
    "blue": (60, 60, 238),
    "magenta": (205, 0, 205),
    "cyan": (0, 205, 205),
    "white": (229, 229, 229),
}

ArtRun = tuple[str, str]
ArtRow = tuple[ArtRun, ...]


def pillow_available() -> bool:
    """Return ``True`` if Pillow, needed to decode images, is installed."""
    try:
        import PIL.Image  # noqa: F401
    except ImportError:
        return False
    return True


def _crop_to_subject(image: Any) -> Any:
    """Trim the empty black border so the subject fills the picture."""
    from PIL import Image

    probe = image.resize((64, 64), Image.Resampling.BOX).convert("HSV").getchannel("V")
    box = probe.point([255 if v > 32 else 0 for v in range(256)]).getbbox()
    if box is None:
        return image
    left, top, right, bottom = box
    return image.crop(
        (
            max(0, left - 1) * image.width // 64,
            max(0, top - 1) * image.height // 64,
            max(1, min(64, right + 1) * image.width // 64),
            max(1, min(64, bottom + 1) * image.height // 64),
        )
    )


def _decode(image_bytes: bytes) -> Any:
    """Decode an image onto a black background, raising ``ValueError`` if it is unusable."""
    from PIL import Image

    try:
        with Image.open(io.BytesIO(image_bytes), formats=("PNG", "JPEG", "WEBP")) as src:
            if src.width * src.height > _MAX_IMAGE_PIXELS:
                raise ValueError("image is too large")
            rgba = src.convert("RGBA")
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError(f"unreadable image: {exc}") from exc
    canvas = Image.new("RGBA", rgba.size, "black")
    canvas.alpha_composite(rgba)
    return canvas.convert("RGB")


def _is_clean_cell(cell: Any) -> bool:
    """Reject blank cells and cells cut through a sprite because the grid was not followed."""
    lit = cell.getchannel("V").point([255 if v > 48 else 0 for v in range(256)])
    if lit.getbbox() is None:
        return False
    width, height = cell.size
    edges = (
        (0, 0, width, 1),
        (0, height - 1, width, height),
        (0, 0, 1, height),
        (width - 1, 0, width, height),
    )
    return all(
        lit.crop(edge).histogram()[255] <= _MAX_CUT_FRACTION * max(width, height)
        for edge in edges
    )


def _cut_lines(sheet: Any, grid: int, *, axis: int) -> list[int]:
    """Return ``grid + 1`` cut positions along ``axis`` (0 for columns, 1 for rows).

    Models often add an outer margin, which shifts sprites off an even grid. Cut through
    the middle of the black gaps, or evenly if the sheet does not show ``grid`` clear bands.
    """
    from PIL import Image

    size = sheet.size[axis]
    even = [i * size // grid for i in range(grid + 1)]
    lit = sheet.convert("HSV").getchannel("V").point([255 if v > 48 else 0 for v in range(256)])
    line = (size, 1) if axis == 0 else (1, size)
    profile = lit.resize(line, Image.Resampling.BOX).tobytes()
    bands: list[tuple[int, int]] = []
    start = None
    for pos, value in enumerate(profile + b"\0"):
        if value and start is None:
            start = pos
        elif not value and start is not None:
            # Skip specks and faint glow lines, which are far thinner than a sprite.
            if pos - start >= size // grid // 5:
                bands.append((start, pos))
            start = None
    if len(bands) != grid:
        return even
    middles = [(a[1] + b[0]) // 2 for a, b in zip(bands, bands[1:], strict=False)]
    return [0, *middles, size]


def slice_sheet(image_bytes: bytes, grid: int) -> list[dict[str, Any] | None]:
    """Cut a ``grid`` x ``grid`` sprite sheet into thumbnails, row by row.

    Unusable cells become ``None``. Raises ``ValueError`` if the image cannot be decoded.
    """
    sheet = _decode(image_bytes)
    if min(sheet.size) < grid * 16:
        raise ValueError("image is too small")
    if grid == 1:
        return [_thumbnail(sheet)]
    xs = _cut_lines(sheet, grid, axis=0)
    ys = _cut_lines(sheet, grid, axis=1)
    out: list[dict[str, Any] | None] = []
    for row in range(grid):
        for col in range(grid):
            cell = sheet.crop((xs[col], ys[row], xs[col + 1], ys[row + 1]))
            out.append(_thumbnail(cell) if _is_clean_cell(cell.convert("HSV")) else None)
    return out


def _thumbnail(image: Any) -> dict[str, Any]:
    """Brighten and shrink an image to a JSON-friendly square-pixel grid (up to 80x80)."""
    from PIL import Image, ImageStat

    image = _crop_to_subject(image)
    scale = min(THUMB_WIDTH / image.width, THUMB_PIXEL_HEIGHT / image.height)
    width = max(1, min(THUMB_WIDTH, round(image.width * scale)))
    height = max(1, min(THUMB_PIXEL_HEIGHT, round(image.height * scale)))
    small = image.resize((width, height), Image.Resampling.BOX)

    hue, saturation, value = small.convert("HSV").split()
    lit = value.point([0 if v < _BLACK_LEVEL else v for v in range(256)])
    mask = lit.point([0 if v == 0 else 255 for v in range(256)])
    if mask.getbbox() is not None:
        # Measure only the lit part, so a black background does not wash out the subject.
        mean = ImageStat.Stat(lit, mask).mean[0] / 255
        if 0 < mean < 1:
            gamma = max(0.35, min(1.5, math.log(0.6) / math.log(mean)))
            lit = lit.point([round(255 * (v / 255) ** gamma) for v in range(256)])
    small = Image.merge("HSV", (hue, saturation, lit)).convert("RGB")
    return {
        "w": width,
        "h": height,
        "pixel_aspect": 1,
        "rgb": base64.b64encode(small.tobytes()).decode("ascii"),
    }


def _xterm_rgb(index: int) -> tuple[int, int, int]:
    if index >= 232:
        level = 8 + 10 * (index - 232)
        return level, level, level
    cube = index - 16
    return (
        _CUBE_LEVELS[cube // 36],
        _CUBE_LEVELS[cube // 6 % 6],
        _CUBE_LEVELS[cube % 6],
    )


def _distance(a: tuple[int, int, int], b: tuple[int, int, int]) -> int:
    return sum((x - y) ** 2 for x, y in zip(a, b, strict=True))


def _color_name(rgb: tuple[int, int, int]) -> str:
    """Name a pixel with the colors that monster and item templates use."""
    hue, saturation, value = colorsys.rgb_to_hsv(*(c / 255 for c in rgb))
    if saturation < 0.22:
        return "white" if value > 0.7 else "grey"
    degrees = hue * 360
    if 15 <= degrees < 48 and value < 0.72:
        return "brown"
    for limit, name in (
        (15, "red"), (70, "yellow"), (165, "green"), (200, "cyan"), (260, "blue"), (340, "magenta")
    ):
        if degrees < limit:
            return name
    return "red"


def dominant_colors(thumb: Any) -> list[str]:
    """Return up to three main color names of a thumbnail, or nothing if it is damaged."""
    try:
        raw = base64.b64decode(thumb["rgb"], validate=True)
        if len(raw) != int(thumb["w"]) * int(thumb["h"]) * 3:
            return []
    except (KeyError, TypeError, ValueError, binascii.Error):
        return []
    # Every seventh pixel is plenty and does not line up with the rows.
    pixels = (tuple(raw[i : i + 3]) for i in range(0, len(raw), 21))
    counts = Counter(_color_name(p) for p in pixels if max(p) > 40)  # type: ignore[arg-type]
    total = sum(counts.values())
    return [name for name, n in counts.most_common(3) if n >= total * 0.2]


@lru_cache(maxsize=4096)
def nearest_xterm(rgb: tuple[int, int, int]) -> int:
    """Return the closest xterm-256 palette index (16-255) for ``rgb``."""
    return min(range(16, 256), key=lambda i: _distance(_xterm_rgb(i), rgb))


@lru_cache(maxsize=256)
def basic_color_for_xterm(index: int) -> str:
    """Return the closest basic color name for terminals without 256 colors."""
    red, green, blue = _xterm_rgb(index)
    peak = max(red, green, blue)
    if peak == 0 or peak - min(red, green, blue) < peak * 0.25:
        return "white"
    scaled = (red * 205 // peak, green * 205 // peak, blue * 205 // peak)
    return min(_BASIC_COLORS, key=lambda name: _distance(_BASIC_COLORS[name], scaled))


@lru_cache(maxsize=32)
def _render(rgb_b64: str, width: int, height: int, cols: int, rows: int) -> tuple[ArtRow, ...]:
    try:
        rgb = base64.b64decode(rgb_b64, validate=True)
    except (binascii.Error, ValueError):
        return ()
    if len(rgb) != width * height * 3:
        return ()
    out: list[ArtRow] = []
    for row in range(rows):
        y0 = row * height // rows
        y1 = max(y0 + 1, (row + 1) * height // rows)
        runs: list[ArtRun] = []
        for col in range(cols):
            x0 = col * width // cols
            x1 = max(x0 + 1, (col + 1) * width // cols)
            offsets = [(y * width + x) * 3 for y in range(y0, y1) for x in range(x0, x1)]
            red, green, blue = (
                sum(rgb[o + channel] for o in offsets) // len(offsets) for channel in range(3)
            )
            luma = (red * 299 + green * 587 + blue * 114) // 1000
            char = ASCII_RAMP[min(len(ASCII_RAMP) - 1, luma * len(ASCII_RAMP) // 256)]
            if char == " " and max(red, green, blue) >= _BLACK_LEVEL:
                char = ASCII_RAMP[1]
            color = "white" if char == " " else f"x{nearest_xterm((red, green, blue))}"
            if runs and (runs[-1][1] == color or char == " "):
                runs[-1] = (runs[-1][0] + char, runs[-1][1])
            else:
                runs.append((char, color))
        out.append(tuple(runs))
    return tuple(out)


def _tone_block_rgb(rgb: tuple[int, int, int]) -> tuple[int, int, int]:
    """Darken an ASCII-brightened RGB pixel for solid half-block display."""
    h, s, v = colorsys.rgb_to_hsv(rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0)
    v = (v**_BLOCK_GAMMA) * _BLOCK_VALUE_SCALE
    s = min(1.0, s * _BLOCK_SAT_BOOST) if s > 0.08 else s
    r2, g2, b2 = colorsys.hsv_to_rgb(h, s, v)
    return (round(r2 * 255), round(g2 * 255), round(b2 * 255))


def _block_color_distance(src: tuple[int, int, int], cand: tuple[int, int, int]) -> int:
    """Squared RGB distance that penalizes collapsing chromatic dark pixels to grey."""
    d = _distance(src, cand)
    chroma = max(src) - min(src)
    if cand[0] == cand[1] == cand[2] and chroma >= 24:
        d += chroma * chroma * 3
    return d


@lru_cache(maxsize=4096)
def _nearest_block_xterm(rgb: tuple[int, int, int]) -> int:
    """Return the closest dark-friendly xterm-256 index (16-255) for ``rgb``."""
    return min(range(16, 256), key=lambda i: _block_color_distance(rgb, _xterm_rgb(i)))


def _quantize_palette(
    pixels: list[tuple[int, int, int]],
    max_colors: int = _MAX_PORTRAIT_COLORS,
) -> list[int]:
    """Select up to ``max_colors`` representative xterm-256 indices from lit RGB pixels."""
    counts: dict[int, int] = {}
    for rgb in pixels:
        if max(rgb) < _BLOCK_BLACK_LEVEL:
            continue
        idx = _nearest_block_xterm(rgb)
        counts[idx] = counts.get(idx, 0) + 1
    if not counts:
        return []
    if len(counts) <= max_colors:
        return sorted(counts, key=lambda i: counts[i], reverse=True)
    # Seed with the most frequent color, then pick farthest-weighted colors to keep accents.
    ranked = sorted(counts, key=lambda i: counts[i], reverse=True)
    chosen = [ranked[0]]
    remaining = set(ranked[1:])
    while len(chosen) < max_colors and remaining:
        best = max(
            remaining,
            key=lambda cand: min(_distance(_xterm_rgb(cand), _xterm_rgb(c)) for c in chosen)
            * (1.0 + math.log1p(counts[cand]) * 0.25),
        )
        chosen.append(best)
        remaining.remove(best)
    return chosen


@lru_cache(maxsize=32)
def _render_blocks(
    rgb_b64: str,
    width: int,
    height: int,
    cols: int,
    rows: int,
) -> tuple[ArtRow, ...]:
    """Render using Unicode half-blocks (``▀``/``▄``/``█``) for 2× vertical pixel detail."""
    try:
        rgb = base64.b64decode(rgb_b64, validate=True)
    except (binascii.Error, ValueError):
        return ()
    if len(rgb) != width * height * 3:
        return ()
    pix_h = rows * 2
    grid: list[tuple[int, int, int]] = []
    for py in range(pix_h):
        y0 = py * height // pix_h
        y1 = max(y0 + 1, (py + 1) * height // pix_h)
        for col in range(cols):
            x0 = col * width // cols
            x1 = max(x0 + 1, (col + 1) * width // cols)
            offsets = [(y * width + x) * 3 for y in range(y0, y1) for x in range(x0, x1)]
            n = len(offsets)
            avg = (
                sum(rgb[o] for o in offsets) // n,
                sum(rgb[o + 1] for o in offsets) // n,
                sum(rgb[o + 2] for o in offsets) // n,
            )
            if max(avg) < _BLOCK_BLACK_LEVEL:
                grid.append((0, 0, 0))
            else:
                toned = _tone_block_rgb(avg)
                grid.append(toned if max(toned) >= _BLOCK_BLACK_LEVEL else (0, 0, 0))
    palette = _quantize_palette(grid)
    if not palette:
        return tuple(((" " * cols, "white"),) for _ in range(rows))

    cache: dict[tuple[int, int, int], int | None] = {}

    def _map_pix(rgb_px: tuple[int, int, int]) -> int | None:
        if max(rgb_px) < _BLOCK_BLACK_LEVEL:
            return None
        if rgb_px not in cache:
            cache[rgb_px] = min(
                palette, key=lambda idx: _block_color_distance(rgb_px, _xterm_rgb(idx))
            )
        return cache[rgb_px]

    mapped = [_map_pix(p) for p in grid]
    out: list[ArtRow] = []
    for row in range(rows):
        runs: list[ArtRun] = []
        top_off = (row * 2) * cols
        bot_off = (row * 2 + 1) * cols
        for col in range(cols):
            t_idx = mapped[top_off + col]
            b_idx = mapped[bot_off + col]
            if t_idx is None and b_idx is None:
                char, color = " ", "white"
            elif t_idx == b_idx:
                char, color = "█", f"x{t_idx}"
            elif b_idx is None:
                char, color = "▀", f"x{t_idx}"
            elif t_idx is None:
                char, color = "▄", f"x{b_idx}"
            else:
                char, color = "▀", f"x{t_idx}:x{b_idx}"
            if runs and (
                runs[-1][1] == color
                or (char == " " and ":" not in runs[-1][1])
            ):
                runs[-1] = (runs[-1][0] + char, runs[-1][1])
            else:
                runs.append((char, color))
        out.append(tuple(runs))
    return tuple(out)


def render_art(
    thumb: Any,
    max_cols: int,
    max_rows: int,
    *,
    style: str = "ascii",
) -> tuple[ArtRow, ...]:
    """Render a thumbnail as rows of ``(text, color)`` runs, or ``()`` if it is malformed."""
    if not isinstance(thumb, dict):
        return ()
    width, height, rgb = thumb.get("w"), thumb.get("h"), thumb.get("rgb")
    if not (isinstance(width, int) and isinstance(height, int) and isinstance(rgb, str)):
        return ()
    if width < 1 or height < 1 or max_cols < 1 or max_rows < 1:
        return ()
    pixel_aspect = int(thumb.get("pixel_aspect", 2))
    cell_h = height / 2.0 if pixel_aspect == 1 else float(height)
    scale = min(1.0, max_cols / width, max_rows / cell_h)
    cols = max(1, int(width * scale))
    rows = max(1, int(cell_h * scale))
    if style == "blocks":
        return _render_blocks(rgb, width, height, cols, rows)
    return _render(rgb, width, height, cols, rows)
