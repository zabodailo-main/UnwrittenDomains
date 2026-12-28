"""Convert images into colored ASCII art that fits a terminal pane."""

from __future__ import annotations

import base64
import binascii
import colorsys
import hashlib
import io
import json
import math
import time
from collections import Counter
from collections.abc import Sequence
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
ART_FRAME_MS = 400
# Animation frames are drawn separately, so they are shifted by up to this many pixels to line up.
_ALIGN_PX = 4
# 0 is the same picture and 1 shares nothing. Less is no motion, more is another design.
_FRAME_CHANGE = (0.02, 0.45)
_EXIF_DESCRIPTION = 0x010E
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
    """Return ``True`` if Pillow, needed to read and write images, is installed."""
    try:
        from PIL import features
    except ImportError:
        return False
    return bool(features.check("webp"))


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


def _erase_grid_lines(sheet: Any, grid: int) -> None:
    """Black out thin lines between the cells, which would make every cell look cut through.

    Models sometimes draw them although the prompt forbids it. Only a line is lit along almost
    the whole sheet, because sprites have black gaps between them.
    """
    from PIL import Image

    lit = sheet.convert("HSV").getchannel("V").point([255 if v > 8 else 0 for v in range(256)])
    for axis in (0, 1):
        size, length = sheet.size[axis], sheet.size[1 - axis]
        shape = (size, 1) if axis == 0 else (1, size)
        profile = lit.resize(shape, Image.Resampling.BOX).tobytes()
        start = None
        for pos, value in enumerate(profile + b"\0"):
            if value >= 230 and start is None:
                start = pos
            elif value < 230 and start is not None:
                if pos - start <= max(2, size // grid // 12):
                    # The pixels beside a line can hold a faint rest of it.
                    a, b = max(0, start - 1), min(size, pos + 1)
                    sheet.paste("black", (a, 0, b, length) if axis == 0 else (0, a, length, b))
                start = None


def slice_sheet(
    image_bytes: bytes, grid: int, animations: Sequence[Sequence[int]] = ()
) -> list[dict[str, Any] | None]:
    """Cut a ``grid`` x ``grid`` sprite sheet into thumbnails, row by row.

    Each entry of ``animations`` lists the cells of one moving sprite. Its first cell receives
    the others as ``frames``, and those become ``None``. A cell that differs too much to be a
    frame stays a picture of its own.

    Unusable cells become ``None``. Raises ``ValueError`` if the image cannot be decoded.
    """
    sheet = _decode(image_bytes)
    if min(sheet.size) < grid * 16:
        raise ValueError("image is too small")
    if grid == 1:
        return [compact_art(_thumbnail(_crop_to_subject(sheet)))]
    _erase_grid_lines(sheet, grid)
    xs = _cut_lines(sheet, grid, axis=0)
    ys = _cut_lines(sheet, grid, axis=1)
    cells: list[Any] = []
    for row in range(grid):
        for col in range(grid):
            cell = sheet.crop((xs[col], ys[row], xs[col + 1], ys[row + 1]))
            cells.append(_crop_to_subject(cell) if _is_clean_cell(cell.convert("HSV")) else None)
    out = [_thumbnail(cell) if cell is not None else None for cell in cells]
    for first, *others in animations:
        present = [i for i in others if cells[i] is not None]
        if cells[first] is not None and present:
            moving, different = _animate(cells[first], [cells[i] for i in present])
            out[first] = moving or out[first]
            for i, keep in zip(present, different, strict=True):
                if not keep:
                    out[i] = None
    return [compact_art(thumb) if thumb is not None else None for thumb in out]


def _animate(base: Any, others: list[Any]) -> tuple[dict[str, Any] | None, list[bool]]:
    """Line up the frames of one sprite.

    Returns the moving picture, or ``None`` if nothing moves, and for each of ``others``
    whether it is a different design.
    """
    from PIL import Image, ImageChops, ImageStat

    pad = _ALIGN_PX
    width = max(c.width for c in (base, *others)) + 2 * pad
    height = max(c.height for c in (base, *others)) + 2 * pad

    def _place(cell: Any, dx: int = 0, dy: int = 0) -> Any:
        # Sprites stand on the ground, so the bottom edge is the steadier one.
        canvas = Image.new(cell.mode, (width, height))
        canvas.paste(cell, ((width - cell.width) // 2 + dx, height - pad - cell.height + dy))
        return canvas

    still = _place(base.convert("L"))

    def _change(grey: Any, dx: int, dy: int) -> float:
        placed = _place(grey, dx, dy)
        total = ImageStat.Stat(ImageChops.lighter(still, placed)).sum[0]
        return float(ImageStat.Stat(ImageChops.difference(still, placed)).sum[0] / (total or 1))

    def _best_shift(grey: Any) -> tuple[float, int, int]:
        """Search coarsely, then around the best place, which is less work."""
        coarse = range(-pad, pad + 1, 2)
        _, cx, cy = min((_change(grey, x, y), x, y) for x in coarse for y in coarse)
        near = [
            (x, y)
            for x in range(max(-pad, cx - 1), min(pad, cx + 1) + 1)
            for y in range(max(-pad, cy - 1), min(pad, cy + 1) + 1)
        ]
        return min((_change(grey, x, y), x, y) for x, y in near)

    frames, different = [_place(base)], []
    for cell in others:
        change, dx, dy = _best_shift(cell.convert("L"))
        different.append(change > _FRAME_CHANGE[1])
        if _FRAME_CHANGE[0] <= change <= _FRAME_CHANGE[1]:
            frames.append(_place(cell, dx, dy))
    if len(frames) == 1:
        return None, different
    everything = frames[0]
    for frame in frames[1:]:
        everything = ImageChops.lighter(everything, frame)
    lit = everything.convert("HSV").getchannel("V")
    box = lit.point([255 if v > 32 else 0 for v in range(256)]).getbbox()
    gamma = _gamma(frames[0])
    first, *rest = (_thumbnail(f.crop(box), gamma) for f in frames)
    return {**first, "frames": [f["rgb"] for f in rest]}, different


def _gamma(image: Any) -> float:
    """Return the exponent that gives the lit part of an image a readable brightness."""
    from PIL import ImageStat

    # Measure only the lit part, so a black background does not wash out the subject.
    value = image.convert("HSV").getchannel("V")
    mask = value.point([0 if v < _BLACK_LEVEL else 255 for v in range(256)])
    if mask.getbbox() is None:
        return 1.0
    mean = ImageStat.Stat(value, mask).mean[0] / 255
    return max(0.35, min(1.5, math.log(0.6) / math.log(mean))) if 0 < mean < 1 else 1.0


def _thumbnail(image: Any, gamma: float | None = None) -> dict[str, Any]:
    """Brighten and shrink a cropped image to a JSON-friendly square-pixel grid (up to 80x80).

    The frames of an animation share one ``gamma`` so that they do not flicker.
    """
    from PIL import Image

    scale = min(THUMB_WIDTH / image.width, THUMB_PIXEL_HEIGHT / image.height)
    width = max(1, min(THUMB_WIDTH, round(image.width * scale)))
    height = max(1, min(THUMB_PIXEL_HEIGHT, round(image.height * scale)))
    small = image.resize((width, height), Image.Resampling.BOX)

    hue, saturation, value = small.convert("HSV").split()
    lit = value.point([0 if v < _BLACK_LEVEL else v for v in range(256)])
    power = _gamma(small) if gamma is None else gamma
    lit = lit.point([round(255 * (v / 255) ** power) for v in range(256)])
    small = Image.merge("HSV", (hue, saturation, lit)).convert("RGB")
    return {
        "w": width,
        "h": height,
        "pixel_aspect": 1,
        "rgb": base64.b64encode(small.tobytes()).decode("ascii"),
    }


def compact_art(thumb: dict[str, Any]) -> dict[str, Any]:
    """Store a thumbnail's pixels as one lossless image, its frames below each other.

    Raw pixels (``rgb`` and ``frames``) stay readable, because older saves have them.
    """
    if "img" in thumb:
        return thumb
    steps = _pixels(thumb)
    if not steps:
        return thumb
    kept = {k: v for k, v in thumb.items() if k not in ("rgb", "frames")}
    try:
        packed = _pack(thumb, steps, "")
    except ValueError:
        return thumb
    return {**kept, "img": base64.b64encode(packed).decode("ascii"), "steps": len(steps)}


def _pack(thumb: dict[str, Any], steps: tuple[str, ...], note: str) -> bytes:
    from PIL import Image

    width, height = thumb["w"], thumb["h"]
    raw = b"".join(base64.b64decode(step) for step in steps)
    if not steps or len(raw) != width * height * 3 * len(steps):
        raise ValueError("the picture is damaged")
    exif = Image.Exif()
    if note:
        exif[_EXIF_DESCRIPTION] = note
    packed = io.BytesIO()
    strip = Image.frombytes("RGB", (width, height * len(steps)), raw)
    strip.save(packed, "WEBP", lossless=True, method=4, exif=exif.tobytes() if note else b"")
    return packed.getvalue()


def art_to_file(thumb: dict[str, Any], about: dict[str, Any]) -> bytes:
    """Return a WebP file with the picture and, as its description, what is known about it."""
    steps = _pixels(thumb)
    # Two frames below each other look like one tall picture, so the count is needed too.
    note = {**about, "steps": len(steps), "pixel_aspect": thumb.get("pixel_aspect", 2)}
    return _pack(thumb, steps, json.dumps(note))


def art_from_file(data: bytes) -> tuple[dict[str, Any], dict[str, Any]]:
    """Undo ``art_to_file``. Raises ``ValueError`` if the image is unusable."""
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data), formats=("WEBP",)) as src:
            width, height = src.size
            note = json.loads(src.getexif().get(_EXIF_DESCRIPTION) or "{}")
    except (OSError, SyntaxError, TypeError, Image.DecompressionBombError) as exc:
        raise ValueError(f"unreadable image: {exc}") from exc
    note = note if isinstance(note, dict) else {}
    steps, aspect = note.pop("steps", 1), note.pop("pixel_aspect", 1)
    if not isinstance(steps, int) or steps < 1 or height % steps:
        raise ValueError("the number of frames is wrong")
    if width > THUMB_WIDTH or height > THUMB_PIXEL_HEIGHT * steps:
        raise ValueError("image is too large")
    thumb = {
        "w": width,
        "h": height // steps,
        "pixel_aspect": 1 if aspect == 1 else 2,
        "img": base64.b64encode(data).decode("ascii"),
        "steps": steps,
    }
    if not _pixels(thumb):
        raise ValueError("unreadable image")
    return thumb, note


@lru_cache(maxsize=256)
def _unpack(img: str, width: int, height: int, steps: int) -> tuple[str, ...]:
    try:
        strip = _decode(base64.b64decode(img, validate=True))
    except (ImportError, ValueError):
        return ()
    if strip.size != (width, height * steps):
        return ()
    raw, size = strip.tobytes(), width * height * 3
    return tuple(
        base64.b64encode(raw[i * size : (i + 1) * size]).decode("ascii") for i in range(steps)
    )


def _pixels(thumb: Any) -> tuple[str, ...]:
    """Return the RGB pixels of every frame in base64, or nothing if they are unusable."""
    if not isinstance(thumb, dict):
        return ()
    img, rgb, frames = thumb.get("img"), thumb.get("rgb"), thumb.get("frames")
    if isinstance(img, str):
        size = (thumb.get("w"), thumb.get("h"), thumb.get("steps", 1))
        if not all(isinstance(n, int) and n > 0 for n in size):
            return ()
        return _unpack(img, *size)  # type: ignore[arg-type]
    if not isinstance(rgb, str):
        return ()
    more = frames if isinstance(frames, list) else []
    return rgb, *(f for f in more if isinstance(f, str))


def art_id(thumb: Any) -> str:
    """Return the same short id for the same pixels, however they are stored."""
    return hashlib.sha256("|".join(_pixels(thumb)).encode()).hexdigest()[:16]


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
        steps = _pixels(thumb)
        raw = base64.b64decode(steps[0] if steps else "", validate=True)
        if not raw:
            return []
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


@lru_cache(maxsize=64)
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


@lru_cache(maxsize=64)
def _block_pixels(
    rgb_b64: str, width: int, height: int, cols: int, rows: int
) -> tuple[tuple[int, int, int], ...]:
    """Return the toned half-block pixels row by row, or ``()`` if the data is damaged."""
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
    return tuple(grid)


@lru_cache(maxsize=64)
def _render_blocks(
    rgb_b64: str, width: int, height: int, cols: int, rows: int, still_b64: str
) -> tuple[ArtRow, ...]:
    """Render using Unicode half-blocks (``▀``/``▄``/``█``) for 2× vertical pixel detail.

    The colors are chosen from ``still_b64``, so all frames of an animation share them.
    """
    grid = _block_pixels(rgb_b64, width, height, cols, rows)
    if not grid:
        return ()
    palette = _quantize_palette(list(_block_pixels(still_b64, width, height, cols, rows)))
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


def is_moving(thumb: Any) -> bool:
    """Return whether a thumbnail has animation frames."""
    if not isinstance(thumb, dict):
        return False
    steps = thumb.get("steps")
    return bool(thumb.get("frames")) or (isinstance(steps, int) and steps > 1)


def current_frame(screen: Any) -> int:
    """Return the animation step to draw now. Always 0 where nothing can move."""
    if not getattr(screen, "supports_animation", False):
        return 0
    return int(time.monotonic() * 1000 / ART_FRAME_MS)


def render_art(
    thumb: Any,
    max_cols: int,
    max_rows: int,
    *,
    style: str = "ascii",
    frame: int = 0,
) -> tuple[ArtRow, ...]:
    """Render a thumbnail as rows of ``(text, color)`` runs, or ``()`` if it is malformed.

    ``frame`` counts up without limit. Pictures without animation ignore it.
    """
    if not isinstance(thumb, dict):
        return ()
    width, height, steps = thumb.get("w"), thumb.get("h"), _pixels(thumb)
    if not (isinstance(width, int) and isinstance(height, int) and steps):
        return ()
    rgb = steps[0]
    if width < 1 or height < 1 or max_cols < 1 or max_rows < 1:
        return ()
    pixel_aspect = int(thumb.get("pixel_aspect", 2))
    cell_h = height / 2.0 if pixel_aspect == 1 else float(height)
    scale = min(1.0, max_cols / width, max_rows / cell_h)
    cols = max(1, int(width * scale))
    rows = max(1, int(cell_h * scale))
    for data in (steps[frame % len(steps)], rgb):  # A damaged frame falls back to the still.
        if style == "blocks":
            art = _render_blocks(data, width, height, cols, rows, rgb)
        else:
            art = _render(data, width, height, cols, rows)
        if art:
            return art
    return ()
