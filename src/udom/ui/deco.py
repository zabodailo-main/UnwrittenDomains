"""World-matched screen and section decoration themes (Fairy & Tech parallax)."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from udom.ui.health_glow import GLOW, HEALTH
from udom.ui.themes import known_theme
from udom.ui.world_theme import world_theme, world_theme_ids

RESOLVED_DECO_THEMES: tuple[str, ...] = (
    "glitter",
    "tech",
    "pipboy",
    "mojave",
    "vault",
    "ashland",
    "castle",
)
DECO_THEMES: tuple[str, ...] = ("auto", *RESOLVED_DECO_THEMES)
COLOR_TO_DECO_THEME: dict[str, str] = {
    "pipboy_green": "pipboy",
    "vegas_amber": "mojave",
    "vault_tec": "vault",
    "morrowind": "ashland",
    "heroes_of_mm": "castle",
}
VISUAL_DECO_THEMES: frozenset[str] = frozenset(COLOR_TO_DECO_THEME.values())
DECO_TICK_MS: dict[str, int] = {
    "pipboy": 110,
    "mojave": 175,
    "castle": 200,
    "tech": 220,
    "glitter": 260,
    "ashland": 300,
    "vault": 340,
}
_FALLOUT_DECO_COLORS: dict[str, tuple[str, str]] = {
    "pipboy": ("green", "yellow"),
    "mojave": ("yellow", "red"),
    "vault": ("cyan", "yellow"),
}
# These depict one named universe, so the palette of a generated world never recolors them.
_FIXED_DECO_COLORS: dict[str, tuple[str, str]] = {
    "ashland": ("yellow", "grey"),
    "castle": ("yellow", "blue"),
}

_VALID_DECO_COLORS: frozenset[str] = frozenset(
    {"red", "green", "yellow", "blue", "magenta", "cyan", "white", "grey"}
)
_TECH_ERAS: frozenset[str] = frozenset({"scifi", "modern", "blackpowder"})
_TECH_KEYWORDS: tuple[str, ...] = (
    "cyber",
    "neon",
    "radium",
    "clockwork",
    "steam",
    "diesel",
    "orbital",
    "mech",
    "steel",
    "rail",
    "bunker",
    "silo",
    "reactor",
    "circuit",
    "synth",
    "space",
    "starship",
    "machine",
    "foundry",
    "factory",
    "metro",
    "noir",
    "pulp",
    "atomic",
    "chrome",
    "plasma",
    "tech",
    "industrial",
    "wasteland",
)
_COMPLEMENT_COLOR: dict[str, str] = {
    "cyan": "yellow",
    "yellow": "cyan",
    "green": "cyan",
    "red": "yellow",
    "magenta": "cyan",
    "blue": "cyan",
    "white": "cyan",
    "grey": "cyan",
}
_TECH_FALLBACK_PAIRS: tuple[tuple[str, str], ...] = (
    ("cyan", "blue"),
    ("green", "cyan"),
    ("yellow", "cyan"),
    ("magenta", "cyan"),
    ("cyan", "magenta"),
)
_GLITTER_FALLBACK_PAIRS: tuple[tuple[str, str], ...] = (
    ("yellow", "cyan"),
    ("magenta", "cyan"),
    ("yellow", "white"),
    ("green", "yellow"),
)
_SOLID_TECH_GLYPHS: frozenset[str] = frozenset("═║╔╗╚╝")
_SOLID_INNER_GLYPHS: dict[str, frozenset[str]] = {
    "tech": _SOLID_TECH_GLYPHS,
    "pipboy": frozenset("─│┌┐└┘┬┴├┤"),
    "mojave": frozenset("━┃▛▜▙▟┣┫"),
    "vault": frozenset("═║╔╗╚╝╦╩╠╣╟╢"),
    "ashland": frozenset("─║╓╖╙╜╥╨╟╢"),
    "castle": frozenset("═│╒╕╘╛╤╧╞╡"),
}
_STRUCTURED_DECO_THEMES: frozenset[str] = frozenset(_SOLID_INNER_GLYPHS)
_DELIMITER_PAIRS: tuple[tuple[str, str], ...] = (("[", "]"), ("(", ")"), ("<", ">"))


def normalize_deco_name(raw: Any) -> str:
    """Normalize a decoration theme name (mapping legacy ``'fairy'`` to ``'glitter'``)."""
    name = str(raw or "").strip().lower()
    if name == "fairy":
        return "glitter"
    return name


@dataclass(frozen=True)
class WorldDeco:
    """Resolved screen decoration theme and inner/outer border colors."""

    theme: str = "glitter"
    inner_color: str = "yellow"
    outer_color: str = "cyan"


@dataclass(frozen=True)
class DecoAestheticsReport:
    """Validation summary produced by ``validate_deco_aesthetics()``."""

    ok: bool
    deco_theme: str
    inner_color: str
    outer_color: str
    issues: tuple[str, ...] = ()


_ACTIVE_DECO: WorldDeco | None = None


def get_active_deco() -> WorldDeco | None:
    """Return the active run's ``WorldDeco``, or ``None`` if unset.

    While a hero lives, the outer color is their health instead of the theme's color.
    """
    if _ACTIVE_DECO is not None and GLOW.active:
        return replace(_ACTIVE_DECO, outer_color=HEALTH)
    return _ACTIVE_DECO


def set_active_deco(deco: WorldDeco | None) -> None:
    """Update the active run's resolved ``WorldDeco`` context."""
    global _ACTIVE_DECO
    _ACTIVE_DECO = deco


def all_deco_themes() -> tuple[str, ...]:
    """Return the built-in borders, then those of the saved universes."""
    return (*DECO_THEMES, *world_theme_ids())


def deco_label(name: str) -> str:
    """Return the name to show for a border setting."""
    world = world_theme(name)
    return world.name if world is not None else name


def is_visual_deco(theme: str) -> bool:
    """Return ``True`` for borders that belong to a visual theme and keep moving."""
    return theme in VISUAL_DECO_THEMES or world_theme(theme) is not None


def deco_tick_ms(deco_theme: str | None = None) -> int:
    """Return the native animation frame interval (ms) for ``deco_theme``."""
    active = get_active_deco() if deco_theme is None else None
    theme = normalize_deco_name(deco_theme or (active.theme if active is not None else ""))
    world = world_theme(theme)
    return world.tick_ms if world is not None else DECO_TICK_MS.get(theme, 240)


def infer_deco_theme(
    world_concept: Mapping[str, Any] | None = None,
    *,
    theme_text: str = "",
    tech_era: str = "",
) -> str:
    """Choose ``'tech'`` or ``'glitter'`` to match a world's era and motif."""
    wc = world_concept if isinstance(world_concept, Mapping) else {}
    explicit = normalize_deco_name(wc.get("deco_theme", ""))
    if explicit in RESOLVED_DECO_THEMES:
        return explicit

    era = str(tech_era or wc.get("tech_era") or "").strip().lower()
    if era in _TECH_ERAS:
        return "tech"

    aes = wc.get("aesthetic") if isinstance(wc.get("aesthetic"), Mapping) else {}
    haystack = " ".join(
        str(part)
        for part in (
            theme_text,
            wc.get("name", ""),
            wc.get("premise", ""),
            aes.get("motif", ""),
        )
        if part
    ).lower()
    if any(kw in haystack for kw in _TECH_KEYWORDS):
        return "tech"
    return "glitter"


def resolve_world_deco_colors(
    palette: Sequence[str] = (),
    *,
    deco_theme: str = "tech",
    tech_era: str = "",
    seed: int = 0,
) -> tuple[str, str]:
    """Return ``(inner_color, outer_color)`` matched to the imagined world palette."""
    cleaned: list[str] = []
    for raw in palette:
        if not isinstance(raw, str):
            continue
        col = raw.strip().lower()
        if col in _VALID_DECO_COLORS and col not in cleaned:
            cleaned.append(col)

    # Prefer bright/distinct non-grey color for the solid inner border.
    preferred = [c for c in cleaned if c != "grey"]
    usable = preferred + [c for c in cleaned if c == "grey"]
    if len(usable) >= 2:
        return usable[0], usable[1]
    if len(usable) == 1:
        inner = usable[0]
        outer = _COMPLEMENT_COLOR.get(inner, "cyan")
        if outer == inner:
            outer = "yellow" if inner != "yellow" else "cyan"
        return inner, outer

    pairs = _TECH_FALLBACK_PAIRS if deco_theme == "tech" else _GLITTER_FALLBACK_PAIRS
    digest = hashlib.sha256(f"{deco_theme}|{tech_era}|{seed}".encode()).digest()
    return pairs[digest[0] % len(pairs)]


def resolve_world_deco(
    state_or_wc: Any = None,
    *,
    setting: str = "auto",
    color_theme: str = "",
    theme_text: str = "",
    tech_era: str = "",
    seed: int = 0,
) -> WorldDeco:
    """Resolve ``WorldDeco`` from a ``GameState``, ``world_concept`` dict, or ``None``."""
    if isinstance(state_or_wc, Mapping):
        wc = state_or_wc
        s_seed = seed
        s_name = theme_text or str(wc.get("name", "") or "")
    elif state_or_wc is not None:
        raw_wc = getattr(state_or_wc, "world_concept", None)
        wc = raw_wc if isinstance(raw_wc, Mapping) else {}
        s_seed = int(getattr(state_or_wc, "seed", seed) or seed)
        s_name = theme_text or str(getattr(state_or_wc, "world_name", "") or "")
    else:
        wc = {}
        s_seed = seed
        s_name = theme_text

    era = str(tech_era or wc.get("tech_era") or "").strip().lower()
    req_setting = normalize_deco_name(setting or "auto")
    color_theme = known_theme(color_theme)
    own_look = world_theme(req_setting)
    if own_look is None and req_setting not in RESOLVED_DECO_THEMES:
        own_look = world_theme(color_theme)
    if own_look is not None:
        return WorldDeco(own_look.id, own_look.inner_color, own_look.outer_color)
    if req_setting in RESOLVED_DECO_THEMES:
        theme = req_setting
    elif color_theme in COLOR_TO_DECO_THEME:
        theme = COLOR_TO_DECO_THEME[color_theme]
    else:
        theme = infer_deco_theme(wc, theme_text=s_name, tech_era=era)

    if theme in _FIXED_DECO_COLORS:
        inner, outer = _FIXED_DECO_COLORS[theme]
        return WorldDeco(theme=theme, inner_color=inner, outer_color=outer)

    raw_colors = wc.get("deco_colors")
    if isinstance(raw_colors, (list, tuple)) and len(raw_colors) == 2:
        c0 = str(raw_colors[0]).strip().lower()
        c1 = str(raw_colors[1]).strip().lower()
        if c0 in _VALID_DECO_COLORS and c1 in _VALID_DECO_COLORS and c0 != c1:
            return WorldDeco(theme=theme, inner_color=c0, outer_color=c1)

    if theme in _FALLOUT_DECO_COLORS and not (
        isinstance(wc.get("aesthetic"), Mapping) and wc["aesthetic"].get("palette")
    ):
        inner, outer = _FALLOUT_DECO_COLORS[theme]
        return WorldDeco(theme=theme, inner_color=inner, outer_color=outer)

    aes = wc.get("aesthetic") if isinstance(wc.get("aesthetic"), Mapping) else {}
    raw_pal = aes.get("palette") if isinstance(aes.get("palette"), (list, tuple)) else ()
    inner, outer = resolve_world_deco_colors(
        raw_pal, deco_theme=theme, tech_era=era, seed=s_seed
    )
    return WorldDeco(theme=theme, inner_color=inner, outer_color=outer)


def _balanced(text: str) -> bool:
    for opn, cls in _DELIMITER_PAIRS:
        if text.count(opn) != text.count(cls):
            return False
    return True


def _outer_perimeter(screen: Any, bottom_y: int) -> list[tuple[int, int, str, str]]:
    w = screen.width
    pts: list[tuple[int, int, str, str]] = []
    for x in range(w):
        cell = screen._cells[0][x]
        pts.append((x, 0, cell.ch, cell.color))
        cb = screen._cells[bottom_y][x]
        pts.append((x, bottom_y, cb.ch, cb.color))
    for y in range(1, bottom_y):
        cl = screen._cells[y][0]
        cr = screen._cells[y][w - 1]
        pts.append((0, y, cl.ch, cl.color))
        pts.append((w - 1, y, cr.ch, cr.color))
    return pts


def validate_deco_aesthetics(
    deco: WorldDeco,
    *,
    title: str = "World Preview",
    sizes: Sequence[tuple[int, int]] = ((80, 25), (130, 35)),
) -> DecoAestheticsReport:
    """Validate frame geometry, colors, solid inner border, and moving outer parallax."""
    from udom.ui.screen import BufferScreen
    from udom.ui.views.frame import render_fairy_frame

    theme_norm = normalize_deco_name(deco.theme)
    issues: list[str] = []
    world = world_theme(theme_norm)
    if theme_norm not in RESOLVED_DECO_THEMES and world is None:
        issues.append(f"invalid deco theme: {deco.theme!r}")
    if deco.inner_color not in _VALID_DECO_COLORS:
        issues.append(f"invalid inner_color: {deco.inner_color!r}")
    if deco.outer_color not in _VALID_DECO_COLORS:
        issues.append(f"invalid outer_color: {deco.outer_color!r}")
    if deco.inner_color == deco.outer_color:
        issues.append(f"inner_color and outer_color must differ ({deco.inner_color!r})")

    if issues:
        return DecoAestheticsReport(
            ok=False,
            deco_theme=theme_norm,
            inner_color=deco.inner_color,
            outer_color=deco.outer_color,
            issues=tuple(issues),
        )

    for w, h in sizes:
        tag = f"{w}x{h}"
        structured = theme_norm in _STRUCTURED_DECO_THEMES or world is not None
        bottom_y = max(3, h - 2) if structured else max(1, h - 2)
        screens: list[BufferScreen] = []
        boxes = []
        for tick in (0, 1, 2):
            scr = BufferScreen(w, h)
            box = render_fairy_frame(
                scr,
                title,
                tick=tick,
                show_crest=False,
                footer="[ESC] close",
                deco_theme=theme_norm,
                inner_color=deco.inner_color,
                outer_color=deco.outer_color,
            )
            screens.append(scr)
            boxes.append(box)

        box0 = boxes[0]
        if box0.width < 20 or box0.height < 4:
            issues.append(f"{tag}: FrameBox too small ({box0.width}x{box0.height})")
        txt0 = screens[0].render_text()
        clean_title = " ".join(title.split())
        if clean_title and clean_title[: min(len(clean_title), max(4, w - 12))] not in txt0:
            issues.append(f"{tag}: title missing from rendered frame")
        if "----" in txt0:
            issues.append(f"{tag}: ugly '----' bar detected")
        if not _balanced(screens[0].row_text(0)):
            issues.append(f"{tag}: unbalanced delimiters on row 0")
        if structured and not _balanced(screens[0].row_text(1)):
            issues.append(f"{tag}: unbalanced delimiters on inner title row 1")
        if not _balanced(screens[0].row_text(h - 1)):
            issues.append(f"{tag}: unbalanced delimiters on footer row")

        # Verify no border glyph leaked strictly inside FrameBox.
        for by in range(box0.top, min(h, box0.top + box0.height)):
            for bx in range(box0.left, min(w, box0.left + box0.width)):
                if screens[0]._cells[by][bx].ch != " ":
                    issues.append(f"{tag}: border leaked into FrameBox at ({bx},{by})")
                    break
            else:
                continue
            break

        if structured:
            solid_glyphs = (
                frozenset(world.frame.glyphs)
                if world is not None
                else _SOLID_INNER_GLYPHS[theme_norm]
            )
            # Inner border must stay 100% solid and stationary across ticks 0, 1, 2.
            inner_ref: list[tuple[int, int, str, str]] = []
            for x in range(1, w - 1):
                c_top = screens[0]._cells[1][x]
                if c_top.ch in solid_glyphs:
                    inner_ref.append((x, 1, c_top.ch, c_top.color))
                c_bot = screens[0]._cells[bottom_y - 1][x]
                inner_ref.append((x, bottom_y - 1, c_bot.ch, c_bot.color))
            for y in range(2, bottom_y - 1):
                c_l = screens[0]._cells[y][1]
                c_r = screens[0]._cells[y][w - 2]
                inner_ref.append((1, y, c_l.ch, c_l.color))
                inner_ref.append((w - 2, y, c_r.ch, c_r.color))

            bad_inner = [
                (x, y, ch, col)
                for x, y, ch, col in inner_ref
                if ch not in solid_glyphs or col != deco.inner_color
            ]
            if bad_inner:
                issues.append(
                    f"{tag}: {theme_norm} inner border broken/wrong color: {bad_inner[0]}"
                )

            for tick in (1, 2):
                for x, y, ch, col in inner_ref:
                    cell = screens[tick]._cells[y][x]
                    if cell.ch != ch or cell.color != col:
                        issues.append(
                            f"{tag}: {theme_norm} inner border moved at tick {tick} ({x},{y})"
                        )
                        break
                else:
                    continue
                break

            # Outer border must move between ticks (parallax) and match outer_color.
            p0 = _outer_perimeter(screens[0], bottom_y)
            p1 = _outer_perimeter(screens[1], bottom_y)
            p2 = _outer_perimeter(screens[2], bottom_y)
            if p0 == p1 or p1 == p2:
                issues.append(
                    f"{tag}: {theme_norm} outer parallax border did not animate across ticks"
                )
            wrong_outer = [
                (x, y, col)
                for x, y, ch, col in p0
                if ch != " " and col != deco.outer_color
            ]
            if wrong_outer:
                issues.append(f"{tag}: {theme_norm} outer border wrong color: {wrong_outer[0]}")
        else:
            p0 = _outer_perimeter(screens[0], bottom_y)
            p1 = _outer_perimeter(screens[1], bottom_y)
            p2 = _outer_perimeter(screens[2], bottom_y)
            if p0 == p1 or p1 == p2:
                issues.append(f"{tag}: glitter border did not animate across ticks 0, 1, 2")
            spark_colors = {col for _, _, ch, col in p0 if ch in "*+~"}
            if deco.inner_color not in spark_colors or deco.outer_color not in spark_colors:
                issues.append(
                    f"{tag}: glitter border missing world colors "
                    f"({deco.inner_color}/{deco.outer_color}; got {sorted(spark_colors)})"
                )

    return DecoAestheticsReport(
        ok=not issues,
        deco_theme=theme_norm,
        inner_color=deco.inner_color,
        outer_color=deco.outer_color,
        issues=tuple(issues),
    )
