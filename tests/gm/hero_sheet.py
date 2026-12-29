"""A stand-in for the sheet with the turning hero: simple figures in the key colors."""

from __future__ import annotations

import io
import math
from collections.abc import Collection

from PIL import Image, ImageDraw

CELL = 128


def hero_sheet(*, skip: Collection[int] = (), wobble: int = 0) -> bytes:
    """Draw 8 rows of a figure seen from 8 sides. ``wobble`` moves every other view."""
    image = Image.new("RGB", (8 * CELL, 8 * CELL))
    draw = ImageDraw.Draw(image)
    for i in range(64):
        if i in skip:
            continue
        row, col = divmod(i, 8)
        turn = col * math.pi / 4
        x, y = col * CELL + CELL // 2 + wobble * (col % 2), row * CELL + 14
        half = round(12 + 6 * abs(math.cos(turn)))
        draw.rectangle((x - half, y + 26, x + half, y + 62), fill=(20, 200, 30))
        draw.rectangle((x - half, y + 26, x - half + 5, y + 62), fill=(10, 110, 15))
        draw.rectangle((x - half + 3, y + 63, x + half - 3, y + 84), fill=(50, 50, 52))
        draw.rectangle((x - half, y + 85, x + half, y + 98), fill=(30, 40, 230))
        draw.ellipse((x - 11, y, x + 11, y + 24), fill=(215, 160, 120))
        draw.rectangle((x - 11, y, x + 11, y + (9 if math.cos(turn) > 0 else 20)), fill="magenta")
        hand = x - round(24 * math.cos(turn))
        if row:
            draw.rectangle((hand - 3, y + 10, hand + 3, y + 66), fill=(0, 220, 220))
        if row == 2:
            arm = x + round(24 * math.cos(turn))
            draw.ellipse((arm - 10, y + 34, arm + 10, y + 60), fill=(230, 220, 0))
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()
