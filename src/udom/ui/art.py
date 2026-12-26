"""Convert images into colored ASCII art that fits a terminal pane."""

from __future__ import annotations

import base64
import binascii
import io
import math
from functools import lru_cache
from typing import Any

ASCII_RAMP = " .:-=+*#%@"
THUMB_WIDTH = 80
THUMB_HEIGHT = 40

_MAX_IMAGE_PIXELS = 4096 * 4096
# JPEG noise in black areas would become visible specks after brightening.
_BLACK_LEVEL = 18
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
    """Brighten and shrink an image to a JSON-friendly grid with one pixel per cell."""
    from PIL import Image, ImageStat

    image = _crop_to_subject(image)
    # Terminal cells are about twice as tall as they are wide.
    scale = min(THUMB_WIDTH / image.width, THUMB_HEIGHT * 2 / image.height)
    width = max(1, min(THUMB_WIDTH, round(image.width * scale)))
    height = max(1, min(THUMB_HEIGHT, round(image.height * scale / 2)))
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


def render_art(thumb: Any, max_cols: int, max_rows: int) -> tuple[ArtRow, ...]:
    """Render a thumbnail as rows of ``(text, color)`` runs, or ``()`` if it is malformed."""
    if not isinstance(thumb, dict):
        return ()
    width, height, rgb = thumb.get("w"), thumb.get("h"), thumb.get("rgb")
    if not (isinstance(width, int) and isinstance(height, int) and isinstance(rgb, str)):
        return ()
    if width < 1 or height < 1 or max_cols < 1 or max_rows < 1:
        return ()
    scale = min(1.0, max_cols / width, max_rows / height)
    return _render(
        rgb, width, height, max(1, int(width * scale)), max(1, int(height * scale))
    )
