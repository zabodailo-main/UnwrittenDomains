"""Convert images into colored ASCII art that fits a terminal pane."""

from __future__ import annotations

import base64
import binascii
import colorsys
import hashlib
import io
import itertools
import json
import math
import threading
import time
from collections import Counter, OrderedDict
from collections.abc import Callable, Iterator, Sequence
from functools import cache, lru_cache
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
_ART_POLL_MS = 20
# The chat keeps 60 messages, and all of its pictures are needed for each redraw.
_MAX_PAINTED = 96
_MAX_WAITING = 64
# Animation frames are drawn separately, so they are shifted by up to this many pixels to line up.
_ALIGN_PX = 4
# 0 is the same picture and 1 shares nothing. Less is no motion, more may be another design.
_FRAME_CHANGE = (0.02, 0.45)
# A new pose changes much, but keeps this share of the colors.
_SAME_COLORS = 0.72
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
Art = tuple[ArtRow, ...]
_Job = tuple[Any, ...]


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

    Models sometimes draw them although the prompt forbids it. A line is lit along almost the
    whole sheet. So is a column through tall figures below each other, but not near the border
    of a cell.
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
                cell = size / grid
                off_border = abs((start + pos) / 2 - round((start + pos) / 2 / cell) * cell)
                if pos - start <= max(2, cell // 12) and off_border <= cell / 4:
                    # The pixels beside a line can hold a faint rest of it.
                    a, b = max(0, start - 1), min(size, pos + 1)
                    sheet.paste("black", (a, 0, b, length) if axis == 0 else (0, a, length, b))
                start = None


def _erase_captions(sheet: Any, grid: int) -> None:
    """Black out a line of text below each row of sprites.

    Models sometimes write the names there although the prompt forbids it. Such a sheet has
    tall and thin bands in turn, one pair for each row.
    """
    from PIL import Image

    width, height = sheet.size
    cell = height / grid
    lit = sheet.convert("HSV").getchannel("V").point([255 if v > 48 else 0 for v in range(256)])
    profile = lit.resize((1, height), Image.Resampling.BOX).tobytes()
    # A few pixels of a sprite may reach down to the text, so look for clearer gaps, too.
    for faint in (0, 4, 8):
        bands: list[tuple[int, int]] = []
        start = None
        for pos, value in enumerate(profile + b"\0"):
            if value > faint and start is None:
                start = pos
            elif value <= faint and start is not None:
                if pos - start >= cell / 25:
                    bands.append((start, pos))
                start = None
        sprites, texts = bands[::2], bands[1::2]
        if (
            len(bands) == 2 * grid
            and all(b - a >= cell / 2 for a, b in sprites)
            and all(b - a <= cell / 5 for a, b in texts)
        ):
            ends = [a for a, _ in sprites[1:]] + [height]
            for (_, above), (top, _), below in zip(sprites, texts, ends, strict=True):
                sheet.paste("black", (0, (above + top) // 2, width, below))
            return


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
    _erase_captions(sheet, grid)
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

    def _change(old: Any, grey: Any, dx: int, dy: int) -> float:
        placed = _place(grey, dx, dy)
        total = ImageStat.Stat(ImageChops.lighter(old, placed)).sum[0]
        return float(ImageStat.Stat(ImageChops.difference(old, placed)).sum[0] / (total or 1))

    def _best_shift(old: Any, grey: Any) -> tuple[float, int, int]:
        """Search coarsely, then around the best place, which is less work."""
        coarse = range(-pad, pad + 1, 2)
        _, cx, cy = min((_change(old, grey, x, y), x, y) for x in coarse for y in coarse)
        near = [
            (x, y)
            for x in range(max(-pad, cx - 1), min(pad, cx + 1) + 1)
            for y in range(max(-pad, cy - 1), min(pad, cy + 1) + 1)
        ]
        return min((_change(old, grey, x, y), x, y) for x, y in near)

    # A frame may follow from any earlier one, because a pose can move far from the first.
    frames, different = [_place(base)], []
    greys, colors = [frames[0].convert("L")], [_color_shares(base)]
    for cell in others:
        grey, shares = cell.convert("L"), _color_shares(cell)
        change, dx, dy = min(_best_shift(old, grey) for old in greys)
        alike = max(sum(min(n, c.get(k, 0)) for k, n in shares.items()) for c in colors)
        different.append(change > _FRAME_CHANGE[1] and alike < _SAME_COLORS)
        if change >= _FRAME_CHANGE[0] and not different[-1]:
            frames.append(_place(cell, dx, dy))
            greys.append(frames[-1].convert("L"))
            colors.append(shares)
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


def _color_shares(image: Any) -> dict[int, float]:
    """Return which part of the lit pixels has each of 125 rough colors."""
    small = image.convert("RGB").resize((48, 48)).tobytes()
    lit = [p for p in zip(*[iter(small)] * 3, strict=True) if max(p) > 40]
    counts = Counter(r // 52 * 25 + g // 52 * 5 + b // 52 for r, g, b in lit)
    return {color: n / len(lit) for color, n in counts.items()}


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
    # More effort takes five times as long and saves 2% of the size.
    options: dict[str, Any] = {"lossless": True, "method": 2, "quality": 50}
    strip.save(packed, "WEBP", exif=exif.tobytes() if note else b"", **options)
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


@lru_cache(maxsize=256)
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
    red, green, blue = a[0] - b[0], a[1] - b[1], a[2] - b[2]
    return red * red + green * green + blue * blue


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


# For every channel value, the two closest levels of the color cube, the closest one first.
_NEAR_LEVELS = tuple(
    tuple(sorted(range(6), key=lambda i: (abs(_CUBE_LEVELS[i] - value), i))[:2])
    for value in range(256)
)


def _near_greys(rgb: tuple[int, int, int]) -> range:
    """Return the few greys of the xterm-256 palette among which the closest one is."""
    level = min(23, max(0, (sum(rgb) // 3 - 8) // 10))
    return range(232 + level, min(255, 233 + level) + 1)


@lru_cache(maxsize=32768)
def nearest_xterm(rgb: tuple[int, int, int]) -> int:
    """Return the closest xterm-256 palette index (16-255) for ``rgb``."""
    red, green, blue = (_NEAR_LEVELS[c][0] for c in rgb)
    cube = 16 + 36 * red + 6 * green + blue
    return min((cube, *_near_greys(rgb)), key=lambda i: _distance(_xterm_rgb(i), rgb))


@lru_cache(maxsize=256)
def basic_color_for_xterm(index: int) -> str:
    """Return the closest basic color name for terminals without 256 colors."""
    red, green, blue = _xterm_rgb(index)
    peak = max(red, green, blue)
    if peak == 0 or peak - min(red, green, blue) < peak * 0.25:
        return "white"
    scaled = (red * 205 // peak, green * 205 // peak, blue * 205 // peak)
    return min(_BASIC_COLORS, key=lambda name: _distance(_BASIC_COLORS[name], scaled))


def _raw(rgb_b64: str, width: int, height: int) -> bytes:
    """Return the pixels of one frame, or nothing if the data is damaged."""
    try:
        rgb = base64.b64decode(rgb_b64, validate=True)
    except (binascii.Error, ValueError):
        return b""
    return rgb if len(rgb) == width * height * 3 else b""


def _cells(
    rgb: bytes, width: int, height: int, cols: int, rows: int
) -> Iterator[tuple[int, int, int]]:
    """Yield the average color of every cell, row by row."""
    spans = [(c * width // cols, (c + 1) * width // cols) for c in range(cols)]
    columns = [(x0 * 3, max(x0 + 1, x1) * 3) for x0, x1 in spans]
    for row in range(rows):
        y0 = row * height // rows
        y1 = max(y0 + 1, (row + 1) * height // rows)
        lines = [rgb[y * width * 3 : (y + 1) * width * 3] for y in range(y0, y1)]
        for x0, x1 in columns:
            cell = b"".join([line[x0:x1] for line in lines])
            count = len(cell) // 3
            if count == 1:
                yield cell[0], cell[1], cell[2]
            else:
                yield sum(cell[::3]) // count, sum(cell[1::3]) // count, sum(cell[2::3]) // count


def _render(rgb_b64: str, width: int, height: int, cols: int, rows: int) -> tuple[ArtRow, ...]:
    rgb = _raw(rgb_b64, width, height)
    if not rgb:
        return ()
    cells = _cells(rgb, width, height, cols, rows)
    out: list[ArtRow] = []
    for _ in range(rows):
        runs: list[ArtRun] = []
        for red, green, blue in itertools.islice(cells, cols):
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


@lru_cache(maxsize=32768)
def _nearest_block_xterm(rgb: tuple[int, int, int]) -> int:
    """Return the closest dark-friendly xterm-256 index (16-255) for ``rgb``."""
    reds, greens, blues = (_NEAR_LEVELS[c] for c in rgb)
    # The second closest levels matter where the closest color is a grey with a penalty.
    cube = sorted(16 + 36 * r + 6 * g + b for r in reds for g in greens for b in blues)
    return min(
        (*cube, *_near_greys(rgb)), key=lambda i: _block_color_distance(rgb, _xterm_rgb(i))
    )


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


def _block_pixels(
    rgb_b64: str, width: int, height: int, cols: int, rows: int
) -> list[tuple[int, int, int]]:
    """Return the toned half-block pixels row by row, or nothing if the data is damaged."""
    rgb = _raw(rgb_b64, width, height)
    grid: list[tuple[int, int, int]] = []
    for avg in _cells(rgb, width, height, cols, rows * 2) if rgb else ():
        toned = _tone_block_rgb(avg) if max(avg) >= _BLOCK_BLACK_LEVEL else (0, 0, 0)
        grid.append(toned if max(toned) >= _BLOCK_BLACK_LEVEL else (0, 0, 0))
    return grid


@lru_cache(maxsize=8)
def _block_palette(rgb_b64: str, width: int, height: int, cols: int, rows: int) -> list[int]:
    return _quantize_palette(_block_pixels(rgb_b64, width, height, cols, rows))


def _render_blocks(
    rgb_b64: str, width: int, height: int, cols: int, rows: int, still_b64: str
) -> tuple[ArtRow, ...]:
    """Render using Unicode half-blocks (``▀``/``▄``/``█``) for 2× vertical pixel detail.

    The colors are chosen from ``still_b64``, so all frames of an animation share them.
    """
    grid = _block_pixels(rgb_b64, width, height, cols, rows)
    if not grid:
        return ()
    palette = _block_palette(still_b64, width, height, cols, rows)
    if not palette:
        return tuple(((" " * cols, "white"),) for _ in range(rows))

    shades = [(idx, _xterm_rgb(idx)) for idx in palette]

    @cache
    def _map_pix(rgb_px: tuple[int, int, int]) -> int | None:
        if max(rgb_px) < _BLOCK_BLACK_LEVEL:
            return None
        return min(shades, key=lambda shade: _block_color_distance(rgb_px, shade[1]))[0]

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


def _paint(thumb: dict[str, Any], cols: int, rows: int, style: str) -> Iterator[Art]:
    """Yield every animation frame of a picture. An unusable picture has none."""
    width, height, steps = thumb["w"], thumb["h"], _pixels(thumb)
    still: Art = ()
    for data in steps:
        if style == "blocks":
            art = _render_blocks(data, width, height, cols, rows, steps[0])
        else:
            art = _render(data, width, height, cols, rows)
        still = still or art
        if not still:
            return
        yield art or still  # A damaged frame falls back to the still.


class _Painter:
    """Renders pictures, on request in a background thread, and keeps the latest ones.

    Every view asks for its pictures again on each redraw. So the newest requests come first,
    and the oldest ones can be dropped.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._done: OrderedDict[_Job, tuple[Art, ...]] = OrderedDict()
        self._waiting: OrderedDict[_Job, dict[str, Any]] = OrderedDict()
        self._thread: threading.Thread | None = None
        self._news = False

    def paint(self, job: _Job, thumb: dict[str, Any]) -> tuple[Art, ...]:
        """Return all frames, rendering them now if necessary."""
        with self._lock:
            frames = self._find(job)
        if frames is None:
            frames = tuple(_paint(thumb, *job[-3:]))
            with self._lock:
                self._keep(job, frames)
        return frames

    def request(self, job: _Job, thumb: dict[str, Any]) -> tuple[Art, ...] | None:
        """Return the frames that are ready, or ``None`` until the first one is."""
        with self._lock:
            frames = self._find(job)
            if frames is None:
                self._waiting[job] = thumb
                self._waiting.move_to_end(job)
                while len(self._waiting) > _MAX_WAITING:
                    self._waiting.popitem(last=False)
                if self._thread is None:
                    self._thread = threading.Thread(target=self._work, name="udom-art", daemon=True)
                    self._thread.start()
            return frames

    def busy(self) -> bool:
        """Return whether a requested picture is still to come, or came since ``take_news``."""
        with self._lock:
            return self._news or bool(self._waiting)

    def take_news(self) -> bool:
        """Return once ``True`` after a requested picture became ready."""
        with self._lock:
            news, self._news = self._news, False
            return news

    def _find(self, job: _Job) -> tuple[Art, ...] | None:
        if job in self._done:
            self._done.move_to_end(job)
        return self._done.get(job)

    def _keep(self, job: _Job, frames: tuple[Art, ...]) -> None:
        self._done[job] = frames
        self._done.move_to_end(job)
        while len(self._done) > _MAX_PAINTED:
            self._done.popitem(last=False)

    def _work(self) -> None:
        while True:
            with self._lock:
                if not self._waiting:
                    self._thread = None
                    return
                job, thumb = next(reversed(self._waiting.items()))
            frames: tuple[Art, ...] = ()
            try:
                for art in _paint(thumb, *job[-3:]):
                    frames += (art,)
                    self._publish(job, frames)
            except Exception:
                frames = frames[:1]  # A damaged picture must not stop the ones after it.
            self._publish(job, frames)

    def _publish(self, job: _Job, frames: tuple[Art, ...]) -> None:
        with self._lock:
            self._keep(job, frames)
            if self._waiting.pop(job, None) is not None:
                self._news = True


_painter = _Painter()


def art_wait(screen: Any) -> bool:
    """Return whether a view waits for its pictures. On the terminal they appear later."""
    return not getattr(screen, "background_art", False)


def art_pending() -> bool:
    """Return whether a redraw will show a picture that an earlier one left blank."""
    return _painter.busy()


def poll_key_or_art(
    poll: Callable[[int], str | None], timeout_ms: int
) -> tuple[str | None, bool]:
    """Wait for a key, but only until a missing picture is ready.

    Returns the key, if any, and whether the view has to be redrawn for a picture.
    """
    left = timeout_ms
    while left > 0 and _painter.busy():
        if _painter.take_news():
            return None, True
        key = poll(min(_ART_POLL_MS, left))
        if key is not None:
            return key, False
        left -= _ART_POLL_MS
    return (poll(left) if left > 0 else None), False


def art_size(thumb: Any, max_cols: int, max_rows: int) -> tuple[int, int]:
    """Return the columns and rows of a picture within these limits, or zeros if it has none.

    It is never larger than its pixels.
    """
    if not isinstance(thumb, dict):
        return 0, 0
    width, height = thumb.get("w"), thumb.get("h")
    if not (isinstance(width, int) and isinstance(height, int)):
        return 0, 0
    if width < 1 or height < 1 or max_cols < 1 or max_rows < 1:
        return 0, 0
    cell_h = height / 2.0 if int(thumb.get("pixel_aspect", 2)) == 1 else float(height)
    scale = min(1.0, max_cols / width, max_rows / cell_h)
    return max(1, int(width * scale)), max(1, int(cell_h * scale))


def render_art(
    thumb: Any,
    max_cols: int,
    max_rows: int,
    *,
    style: str = "ascii",
    frame: int = 0,
    wait: bool = True,
) -> Art:
    """Render a thumbnail as rows of ``(text, color)`` runs, or ``()`` if it is malformed.

    ``frame`` counts up without limit. Pictures without animation ignore it.
    Without ``wait``, a picture that is not ready is rendered in the background, and blank
    rows of its size are returned until then.
    """
    cols, rows = art_size(thumb, max_cols, max_rows)
    if not cols:
        return ()
    width, height = thumb["w"], thumb["h"]
    img, rgb, more = thumb.get("img"), thumb.get("rgb"), thumb.get("frames")
    pixels: tuple[Any, ...]
    if isinstance(img, str):
        pixels = (img, repr(thumb.get("steps", 1)))
    elif isinstance(rgb, str):
        more = more if isinstance(more, list) else []
        pixels = (rgb, *(f for f in more if isinstance(f, str)))
    else:
        return ()
    job = (pixels, width, height, cols, rows, style)
    frames = _painter.paint(job, thumb) if wait else _painter.request(job, thumb)
    if frames is None:
        return (((" " * cols, "white"),),) * rows
    return frames[frame % len(frames)] if frames else ()
