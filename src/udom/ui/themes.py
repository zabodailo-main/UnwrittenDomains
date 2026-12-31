"""Accessibility color themes and ASCII/Unicode glyph modes."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from udom.ui.world_theme import is_world_theme_id, world_theme, world_theme_ids

DEFAULT_THEME = "pipboy_green"
THEMES: tuple[str, ...] = (
    "pipboy_green",
    "vegas_amber",
    "vault_tec",
    "morrowind",
    "heroes_of_mm",
    "classic",
    "high_contrast",
    "monochrome",
)
THEME_LABELS: dict[str, str] = {
    "pipboy_green": "Pip-Boy Green",
    "vegas_amber": "New Vegas Amber",
    "vault_tec": "Vault-Tec Blue",
    "morrowind": "Morrowind",
    "heroes_of_mm": "Heroes of M&M",
    "classic": "Classic",
    "high_contrast": "High Contrast",
    "monochrome": "Monochrome",
}
GLYPH_MODES: tuple[str, ...] = ("ascii", "unicode")

_PIPBOY_GREEN_MAP: dict[str, str] = {
    "white": "x151",
    "grey": "x101",
    "green": "x82",
    "yellow": "x179",
    "brown": "x173",
    "cyan": "x73",
    "blue": "x67",
    "magenta": "x166",
    "red": "x203",
    "x230": "x223",
    "x222": "x215",
    "x180": "x137",
    "x159": "x109",
    "x187": "x108",
    "x83": "x82",
    "x77": "x65",
    "x226": "x179",
    "x184": "x136",
}
_VEGAS_AMBER_MAP: dict[str, str] = {
    "white": "x223",
    "grey": "x137",
    "green": "x143",
    "yellow": "x220",
    "brown": "x130",
    "cyan": "x109",
    "blue": "x67",
    "magenta": "x167",
    "red": "x203",
    "x230": "x229",
    "x222": "x215",
    "x180": "x173",
    "x159": "x109",
    "x187": "x143",
    "x83": "x143",
    "x77": "x100",
    "x226": "x220",
    "x184": "x178",
}
_VAULT_TEC_MAP: dict[str, str] = {
    "white": "x153",
    "grey": "x67",
    "green": "x108",
    "yellow": "x220",
    "brown": "x173",
    "cyan": "x117",
    "blue": "x33",
    "magenta": "x166",
    "red": "x203",
    "x230": "x229",
    "x222": "x220",
    "x180": "x173",
    "x159": "x117",
    "x187": "x110",
    "x83": "x108",
    "x77": "x65",
    "x226": "x220",
    "x184": "x178",
}
# Parchment, Dwemer brass, Red Mountain clay, volcanic glass and ash.
_MORROWIND_MAP: dict[str, str] = {
    "white": "x187",
    "grey": "x102",
    "green": "x107",
    "yellow": "x178",
    "brown": "x131",
    "cyan": "x79",
    "blue": "x68",
    "magenta": "x133",
    "red": "x203",
    "x230": "x230",
    "x222": "x216",
    "x180": "x180",
    "x159": "x152",
    "x187": "x187",
    "x83": "x113",
    "x77": "x71",
    "x226": "x178",
    "x184": "x142",
}
# Heraldic gold, royal blue, meadow green, mana crystal and castle stone.
_HEROES_OF_MM_MAP: dict[str, str] = {
    "white": "x255",
    "grey": "x103",
    "green": "x76",
    "yellow": "x221",
    "brown": "x172",
    "cyan": "x81",
    "blue": "x69",
    "magenta": "x170",
    "red": "x203",
    "x230": "x231",
    "x222": "x228",
    "x180": "x186",
    "x159": "x159",
    "x187": "x189",
    "x83": "x118",
    "x77": "x70",
    "x226": "x221",
    "x184": "x214",
}
_THEME_COLOR_MAPS: dict[str, dict[str, str]] = {
    "pipboy_green": _PIPBOY_GREEN_MAP,
    "vegas_amber": _VEGAS_AMBER_MAP,
    "vault_tec": _VAULT_TEC_MAP,
    "morrowind": _MORROWIND_MAP,
    "heroes_of_mm": _HEROES_OF_MM_MAP,
}
VISUAL_THEMES: frozenset[str] = frozenset(_THEME_COLOR_MAPS)

_PIPBOY_GREEN_DIM: dict[str, str] = {
    "white": "x65",
    "x151": "x65",
    "grey": "x94",
    "x101": "x94",
    "green": "x28",
    "x82": "x28",
    "yellow": "x136",
    "x179": "x136",
    "brown": "x94",
    "x173": "x94",
    "cyan": "x66",
    "x73": "x66",
    "blue": "x60",
    "x67": "x60",
    "magenta": "x130",
    "x166": "x130",
    "red": "x95",
    "x203": "x95",
}
_VEGAS_AMBER_DIM: dict[str, str] = {
    "white": "x137",
    "x223": "x137",
    "grey": "x94",
    "x137": "x94",
    "green": "x100",
    "x143": "x100",
    "yellow": "x136",
    "x220": "x136",
    "brown": "x94",
    "x130": "x94",
    "cyan": "x66",
    "x109": "x66",
    "blue": "x60",
    "x67": "x60",
    "magenta": "x95",
    "x167": "x95",
    "red": "x95",
    "x203": "x95",
}
_VAULT_TEC_DIM: dict[str, str] = {
    "white": "x67",
    "x153": "x67",
    "grey": "x24",
    "x67": "x24",
    "green": "x65",
    "x108": "x65",
    "yellow": "x136",
    "x220": "x136",
    "brown": "x130",
    "x173": "x130",
    "cyan": "x25",
    "x117": "x25",
    "blue": "x25",
    "x33": "x25",
    "magenta": "x130",
    "x166": "x130",
    "red": "x95",
    "x203": "x95",
}
_MORROWIND_DIM: dict[str, str] = {
    "white": "x101",
    "x187": "x101",
    "grey": "x59",
    "x102": "x59",
    "green": "x65",
    "x107": "x65",
    "yellow": "x94",
    "x178": "x94",
    "brown": "x95",
    "x131": "x95",
    "cyan": "x66",
    "x79": "x66",
    "blue": "x60",
    "x68": "x60",
    "magenta": "x96",
    "x133": "x96",
    "red": "x95",
    "x203": "x95",
}
_HEROES_OF_MM_DIM: dict[str, str] = {
    "white": "x103",
    "x255": "x103",
    "grey": "x60",
    "x103": "x60",
    "green": "x64",
    "x76": "x64",
    "yellow": "x136",
    "x221": "x136",
    "brown": "x94",
    "x172": "x94",
    "cyan": "x31",
    "x81": "x31",
    "blue": "x61",
    "x69": "x61",
    "magenta": "x96",
    "x170": "x96",
    "red": "x95",
    "x203": "x95",
}
_THEME_DIM_MAPS: dict[str, dict[str, str]] = {
    "pipboy_green": _PIPBOY_GREEN_DIM,
    "vegas_amber": _VEGAS_AMBER_DIM,
    "vault_tec": _VAULT_TEC_DIM,
    "morrowind": _MORROWIND_DIM,
    "heroes_of_mm": _HEROES_OF_MM_DIM,
}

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
    # The dark bars of food, water and sleep. Yellow would look like a warning there.
    "x94": "white",
    "x25": "white",
    "x55": "white",
}


def resolve_terrain_glyph(terrain_id: str, default_glyph: str, glyph_mode: str = "ascii") -> str:
    """Return display glyph for ``terrain_id`` under ``glyph_mode`` (``ascii`` or ``unicode``)."""
    if glyph_mode == "unicode" and terrain_id in UNICODE_TERRAIN_GLYPHS:
        return UNICODE_TERRAIN_GLYPHS[terrain_id]
    return default_glyph


def all_themes() -> tuple[str, ...]:
    """Return the built-in themes, then those of the saved universes."""
    return (*THEMES, *world_theme_ids())


def known_theme(theme: str) -> str:
    """Return ``theme``, or the default one if it belonged to a universe that is gone."""
    if is_world_theme_id(theme) and world_theme(theme) is None:
        return DEFAULT_THEME
    return theme


def _theme_maps(theme: str) -> tuple[dict[str, str] | None, dict[str, str] | None]:
    theme = known_theme(theme)
    world = world_theme(theme)
    if world is not None:
        return world.color_map, world.dim_map
    return _THEME_COLOR_MAPS.get(theme), _THEME_DIM_MAPS.get(theme)


def theme_label(theme: str) -> str:
    """Return the human-readable name for ``theme``."""
    theme = known_theme(theme)
    world = world_theme(theme)
    return world.name if world is not None else THEME_LABELS.get(theme, theme)


def is_visual_theme(theme: str) -> bool:
    """Return ``True`` for decorative UI themes that leave map world colors untouched."""
    return known_theme(theme) in VISUAL_THEMES or world_theme(theme) is not None


@contextmanager
def world_colors(screen: Any) -> Iterator[None]:
    """Temporarily bypass decorative UI themes so map cells keep raw world colors."""
    has_flag = hasattr(screen, "_bypass_visual_theme")
    prev = bool(getattr(screen, "_bypass_visual_theme", False))
    if has_flag:
        screen._bypass_visual_theme = True
    try:
        yield
    finally:
        if has_flag:
            screen._bypass_visual_theme = prev


def map_color_for_theme(color: str, theme: str = "default") -> tuple[str, bool]:
    """Map logical color name to ``(adjusted_color, force_bold)`` for ``theme``."""
    if theme == "monochrome":
        return "white", False
    if theme == "high_contrast":
        mapped = _HIGH_CONTRAST_MAP.get(color, color)
        return mapped, (color in ("white", "yellow", "red", "cyan"))
    if ":" in color:
        return color, False
    theme_map = _theme_maps(theme)[0]
    if theme_map is not None:
        return theme_map.get(color, color), False
    return color, False


def theme_dim_color(color: str, theme: str = "default") -> str | None:
    """Return the 256-color dim shade for ``color`` under ``theme``, if defined."""
    dim_map = _theme_maps(theme)[1]
    if dim_map is None:
        return None
    return dim_map.get(color)


def theme_pinned_256(theme: str) -> tuple[str, ...]:
    """Return deduplicated ``x<fg>`` specs used by ``theme`` for pinning outside art LRU."""
    normal, dim = _theme_maps(theme)
    if normal is None and dim is None:
        return ()
    specs: list[str] = []
    if normal is not None:
        specs.extend(v for v in normal.values() if v.startswith("x") and ":" not in v)
    if dim is not None:
        specs.extend(v for v in dim.values() if v.startswith("x") and ":" not in v)
    return tuple(dict.fromkeys(specs))
