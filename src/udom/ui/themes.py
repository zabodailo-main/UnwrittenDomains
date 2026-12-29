"""Accessibility color themes and ASCII/Unicode glyph modes."""

from __future__ import annotations

THEMES: tuple[str, ...] = ("default", "high_contrast", "monochrome")
GLYPH_MODES: tuple[str, ...] = ("ascii", "unicode")

UNICODE_TERRAIN_GLYPHS: dict[str, str] = {
    "wall": "█",
    "floor": "·",
    "door_closed": "┼",
    "door_locked": "╬",
    "door_open": "□",
    "stairs_down": "▼",
    "stairs_up": "▲",
    "water": "≈",
    "deep_water": "≋",
    "tree": "♣",
    "grass": "░",
    "mountain": "▲",
    "road": "═",
    "altar": "╬",
    "town": "⌂",
    "dungeon": "Ω",
    "lava": "▒",
    "pit": "○",
}

_HIGH_CONTRAST_MAP: dict[str, str] = {
    "grey": "white",
    "brown": "yellow",
    "blue": "cyan",
    "magenta": "yellow",
}


def resolve_terrain_glyph(terrain_id: str, default_glyph: str, glyph_mode: str = "ascii") -> str:
    """Return display glyph for ``terrain_id`` under ``glyph_mode`` (``ascii`` or ``unicode``)."""
    if glyph_mode == "unicode" and terrain_id in UNICODE_TERRAIN_GLYPHS:
        return UNICODE_TERRAIN_GLYPHS[terrain_id]
    return default_glyph


def map_color_for_theme(color: str, theme: str = "default") -> tuple[str, bool]:
    """Map logical color name to ``(adjusted_color, force_bold)`` for ``theme``."""
    if theme == "monochrome":
        return "white", False
    if theme == "high_contrast":
        mapped = _HIGH_CONTRAST_MAP.get(color, color)
        return mapped, (color in ("white", "yellow", "red", "cyan"))
    return color, False
