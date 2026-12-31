"""Unified bottom console: game event log + Game Master commentary, bare dim rulers.

Layout (bare dim grey ``.`` dot rulers)::

    .. Log ................................................. [M] history ..
     > An arcane bolt sears Barrow Wight for 31!
     > Barrow Wight falls! (+65 XP)
    .. Game Master ........................................... [/] chat ..
     Cold dust and stale graves; a chill locks at the base of your spine.
    .......................................................................

The log section uses its own color (green; fresh lines bold, older lines dim) so it
never blends with the yellow Game Master prose below the divider. Fight math follows each
blow in cyan. Numbers stand out from the text around them in every line, except those of dice
rolls, which step back.
"""

from __future__ import annotations

import re
import textwrap
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from udom.config import MIN_TERM_HEIGHT
from udom.gm.narrator import sanitize_ai_prose
from udom.ui.deco import WorldDeco, get_active_deco
from udom.ui.health_glow import HEALTH
from udom.ui.screen import Screen
from udom.ui.world_theme import comet_cells, world_theme

_TECH_RAIL_ACCENT = "░▒▓▒░   "

if TYPE_CHECKING:
    from udom.engine.game import GameMessage, GameState

LOG_COLOR = "green"
GM_COLOR = "yellow"
RULE_COLOR = "grey"
MATH_COLOR = "cyan"
MIN_CONSOLE_HEIGHT = 16

_NUM = r"(?:\d*d)?\d+(?:\.\d+)?%?"
# One match covers a whole value: ``+16``, ``45.3->55.1``, ``2/3``, ``4-9``, ``x1.5``, ``10t``.
# Digits that belong to a word (``tier-1``, ``D5``) don't count.
_NUMBER_RE = re.compile(
    rf"(?<![\w.])(?<![A-Za-z]-)[-+x]?{_NUM}(?:(?:->|\.\.|<=|>=|[-/=<>+,])[-+]?{_NUM})*t?(?!\w)"
)
# A dice roll runs to the next ``|``. ``vs`` finds its rest when a narrow log wraps it.
_ROLL_RE = re.compile(r"[^|]*(?:\b\d*d\d+\b|\bvs \d)[^|]*")
# Lost or restored health, but not what an item would restore: ``(+14 HP, +10 Water)``.
_HP_CHANGE_RE = re.compile(r"\b(HP) \d+->|= \+\d+ (HP)\b| uses .*\(\+\d+ (HP)\)")
# The health left in ``80->67/80``. A narrow log may wrap the line after ``HP``.
_HP_LEFT_RE = re.compile(r"(?<![\w.])[\d.]+->(\d+(?:\.\d+)?)/(\d+(?:\.\d+)?)(?![\w.])")
# Bright, and soft for older lines.
_HEALTH_COLORS = {"green": ("x83", "x77"), "yellow": ("x226", "x184"), "red": ("x203", "x167")}
_HP_BRIGHT = "x203"
_HP_SOFT = "x167"
_NUMBER_BRIGHT = "x222"
_NUMBER_SOFT = "x180"
# Gold would vanish in text that is yellow or orange itself.
_NUMBER_ON_WARM = "x159"
_NUMBER_ON_WARM_SOFT = "x187"
_WARM_BRIGHT: frozenset[str] = frozenset({"yellow", "x186", "x215", "x216", "x222", "x229"})
_WARM_SOFT: frozenset[str] = frozenset({"x101", "x137", "x174"})
_MUTED: frozenset[str] = frozenset({"x65", "x67", "x95", "x96", "x109", "x131", "x132"})
DAMAGE_PULSE_GLYPHS: tuple[str, ...] = ("!", "*", "!", "!")
HARM_TAGS: frozenset[str] = frozenset(
    {
        "damage",
        "poison",
        "radiation",
        "bleed",
        "fire",
        "cold",
        "shock",
        "arcane",
        "stun",
        "need",
    }
)
ALERT_TAGS: frozenset[str] = HARM_TAGS | {"buff"}

_RAD_TOKENS: tuple[str, ...] = (
    "irrad",
    "radiation",
    "rads",
    "rad ",
    "rad-",
    "rad_",
    "fallout",
    "isotope",
    "nuclear",
    "contam",
    "geiger",
    "mutag",
)
_CLASSIFY_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "poison",
        (
            "poison",
            "venom",
            "toxin",
            "toxic",
            "acid",
            "blight",
            "spore",
            "plague",
            "verdigris",
            "miasma",
        ),
    ),
    ("bleed", ("bleed", "hemorrhag", "lacerat", "gash")),
    (
        "fire",
        ("fire", "burn", "flame", "lava", "scorch", "plasma", "heat", "cinder", "inferno"),
    ),
    ("cold", ("cold", "frost", "ice", "chill", "freez", "rime")),
    ("shock", ("lightning", "shock", "electric", "volt", "emp", "static")),
    (
        "arcane",
        (
            "arcane",
            "chaos",
            "corrupt",
            "curse",
            "void",
            "psionic",
            "shadow",
            "necrotic",
            "hex",
            "holy",
            "eldritch",
        ),
    ),
    ("stun", ("stun", "daze", "weaken", "slow", "paralyz", "crippl")),
    ("need", ("food", "water", "sleep", "starv", "hunger", "thirst", "parch", "exhaust")),
    ("buff", ("hasted", "blessed", "regen", "ward", "shielded")),
)


@dataclass(frozen=True)
class AlertStyle:
    """Visual marker & color set for a combat/affliction log alert."""

    glyphs: tuple[str, ...]
    static_glyph: str
    marker_bright: str
    marker_soft: str
    text_fresh: str
    text_dim: str
    pulse: bool = True


_STATIC_ALERT_STYLES: dict[str, AlertStyle] = {
    "poison": AlertStyle(("~", "!", "~", "~"), "~", "x149", "x107", "x150", "x101", True),
    "radiation": AlertStyle(("*", "+", "*", "!"), "*", "x185", "x143", "x186", "x101", True),
    "bleed": AlertStyle(("!", ":", "!", ":"), "!", "x167", "x131", "x174", "x95", True),
    "fire": AlertStyle(("^", "*", "^", "~"), "^", "x208", "x173", "x215", "x137", True),
    "cold": AlertStyle(("*", "+", "*", "."), "*", "x117", "x74", "x153", "x67", True),
    "shock": AlertStyle(("/", "!", "\\", "!"), "/", "x227", "x117", "x229", "x109", True),
    "arcane": AlertStyle(("*", "?", "*", "!"), "*", "x177", "x139", "x183", "x96", True),
    "stun": AlertStyle(("?", "!", "?", "!"), "?", "x221", "x179", "x222", "x137", True),
    "need": AlertStyle(("!", ".", "!", "."), "!", "x215", "x173", "x216", "x137", True),
    "buff": AlertStyle(("+",), "+", "x115", "x72", "x115", "x65", False),
}


@dataclass(frozen=True)
class LogLine:
    """A row of the log. ``rolls`` are the dice rolls in it, if it knows them."""

    text: str
    fresh: bool
    is_math: bool
    tag: str
    is_current: bool
    show_marker: bool
    rolls: tuple[tuple[int, int], ...] | None = None


def classify_affliction_tag(
    kind: str = "", text_hint: str = "", *, status_id: str = ""
) -> str:
    """Classify a damage kind, status ID, or themed message into a semantic alert tag."""
    hay = f" {status_id} {kind} {text_hint} ".lower()
    if any(tok in hay for tok in _RAD_TOKENS):
        return "radiation"
    for tag, tokens in _CLASSIFY_RULES:
        if any(tok in hay for tok in tokens):
            return tag
    return "damage"


def damage_palette(
    deco: WorldDeco | None = None,
    world_concept: Mapping[str, Any] | None = None,
) -> tuple[str, str, str, str]:
    """Return ``(marker_bright, marker_soft, text_fresh, text_dim)`` for player damage."""
    inner = deco.inner_color if deco is not None else ""
    outer = deco.outer_color if deco is not None else ""
    if not inner and isinstance(world_concept, Mapping):
        aes = world_concept.get("aesthetic")
        if isinstance(aes, Mapping):
            pal = aes.get("palette")
            if isinstance(pal, list) and pal:
                inner = str(pal[0]).strip().lower()
    if inner in ("cyan", "blue", "magenta"):
        return ("x204", "x168", "x211", "x132")
    if inner == "red" or outer == "red":
        return ("x203", "x209", "x210", "x174")
    return ("x203", "x167", "x210", "x131")


def alert_style(
    tag: str,
    deco: WorldDeco | None = None,
    world_concept: Mapping[str, Any] | None = None,
) -> AlertStyle:
    """Return the ``AlertStyle`` for ``tag`` (falling back to palette-matched ``damage``)."""
    static = _STATIC_ALERT_STYLES.get(tag)
    if static is not None:
        return static
    mb, ms, tf, td = damage_palette(deco, world_concept)
    return AlertStyle(DAMAGE_PULSE_GLYPHS, "!", mb, ms, tf, td, True)


def has_active_damage_alert(state: GameState) -> bool:
    """Return ``True`` if the player suffered harm/affliction on the current turn."""
    return any(
        getattr(m, "tag", "") in HARM_TAGS and m.turn == state.turn
        for m in state.messages[-12:]
    )


def console_rows(
    screen_height: int, *, include_gm: bool = True, reserved: int | None = None
) -> tuple[int, int] | None:
    """Return ``(log_rows, gm_rows)`` scaled up from ``MIN_TERM_HEIGHT``, or ``None``.

    ``reserved`` is what the whole map and the status rows need. The log takes all rows beyond it.
    """
    if screen_height < MIN_CONSOLE_HEIGHT:
        return None
    if screen_height >= MIN_TERM_HEIGHT:
        log_rows = min(12, 6 + (screen_height - MIN_TERM_HEIGHT) // 5)
        gm_rows = 0 if not include_gm else (3 if screen_height >= MIN_TERM_HEIGHT + 2 else 2)
        if reserved is not None:
            rulers = 3 if gm_rows else 2
            log_rows = max(log_rows, screen_height - reserved - gm_rows - rulers)
        return log_rows, gm_rows
    return 4, (0 if not include_gm else 2)


def console_height(
    screen_height: int, *, include_gm: bool = True, reserved: int | None = None
) -> int:
    """Total rows (rules + text rows) used by the console, ``0`` if unavailable."""
    rows = console_rows(screen_height, include_gm=include_gm, reserved=reserved)
    if rows is None:
        return 0
    if rows[1] <= 0:
        return rows[0] + 2
    return rows[0] + rows[1] + 3


def number_color(text_color: str, *, dim: bool = False) -> str:
    """Return the color for numbers inside log text of ``text_color``."""
    if text_color in _WARM_SOFT:
        return _NUMBER_ON_WARM_SOFT
    if text_color in _WARM_BRIGHT and not dim:
        return _NUMBER_ON_WARM
    return _NUMBER_SOFT if dim or text_color in _MUTED else _NUMBER_BRIGHT


def health_color(frac: float) -> str:
    """Return green, yellow or red for a share of the full health."""
    return "green" if frac > 0.6 else ("yellow" if frac > 0.3 else "red")


def put_log_text(
    screen: Screen,
    x: int,
    y: int,
    text: str,
    color: str,
    *,
    bold: bool = False,
    dim: bool = False,
    skip: int = 0,
    rolls: Sequence[tuple[int, int]] | None = None,
) -> None:
    """Draw log text with values set off, dice rolls dimmed and a red ``HP`` where it changes.

    The health that is left is green, yellow or red.

    The first ``skip`` columns stay plain. ``rolls`` are the places of dice rolls if ``text`` is
    only a part of a message.
    """
    screen.put(x, y, text, color, bold=bold, dim=dim)
    num_color = number_color(color, dim=dim)
    if rolls is None:
        rolls = [m.span() for m in _ROLL_RE.finditer(text, skip)]
    for match in _NUMBER_RE.finditer(text, skip):
        at = match.start()
        if any(start <= at < end for start, end in rolls):
            screen.put(x + at, y, match.group(), "grey", dim=True)
        else:
            screen.put(x + at, y, match.group(), num_color, bold=bold)
    soft = dim or color in _MUTED | _WARM_SOFT
    hp_color = _HP_SOFT if soft else _HP_BRIGHT
    for match in _HP_CHANGE_RE.finditer(text, skip):
        screen.put(x + match.start(match.lastindex or 0), y, "HP", hp_color, bold=bold)
    for match in _HP_LEFT_RE.finditer(text, skip):
        level = health_color(float(match[1]) / max(1.0, float(match[2])))
        screen.put(x + match.start(1), y, match[1], _HEALTH_COLORS[level][soft], bold=bold)


def _rule(width: int, left_label: str, right_label: str, h: str) -> str:
    """Build a bare horizontal ruler ``-- Left ------- Right --`` ``width`` columns wide."""
    left = f"{h}{h} {left_label} " if left_label else h * 2
    right = f" {right_label} {h}{h}" if right_label else ""
    if len(left) + len(right) <= width:
        return f"{left}{h * (width - len(left) - len(right))}{right}"
    return (left + h * width)[:width]


def ruler_glyph(deco: WorldDeco | None) -> str:
    theme = deco.theme if deco is not None else "glitter"
    world = world_theme(theme)
    if world is not None:
        return world.frame.ruler
    return {
        "tech": "═",
        "vault": "═",
        "pipboy": "─",
        "mojave": "━",
        "ashland": "┄",
        "castle": "╍",
    }.get(theme, ".")


def ruler(width: int, left_label: str, right_label: str = "", deco: WorldDeco | None = None) -> str:
    """Return a ruler with labels in the style of the world."""
    return _rule(width, left_label, right_label, ruler_glyph(deco))


def put_rule_motion(
    screen: Screen, x: int, y: int, width: int, deco: WorldDeco, tick: int
) -> None:
    """Move the accent of the ashland, castle and universe themes along a ruler."""
    if width <= 0:
        return
    world = world_theme(deco.theme)
    if world is not None:
        for dx, ch in comet_cells(world, width, tick):
            screen.put(x + dx, y, ch, deco.outer_color, bold=True)
        return
    if deco.theme == "ashland":
        gust = "·░▒▓▒░ ·"
        head = tick * 2 % (width + len(gust))
        for i, ch in enumerate(gust):
            dx = head - i
            if ch != " " and 0 <= dx < width:
                screen.put(x + dx, y, ch, deco.outer_color, bold=ch == "▓", dim=ch == "·")
    elif deco.theme == "castle":
        steps = max(1, width // 3)
        head = tick % (steps + 4)
        for step in range(max(0, head - 3), min(steps, head + 1)):
            screen.put(x + step * 3, y, "►", deco.outer_color, bold=step == head)


def put_rule(
    screen: Screen,
    x: int,
    y: int,
    text: str,
    *,
    deco: WorldDeco | None = None,
    god: bool = False,
    tick: int | None = None,
    glow: bool = False,
) -> None:
    """Draw a ruler with theme-specific border accents and animation when ``tick`` is given.

    With ``glow``, the whole line shows the hero's health, not only its moving accents.
    """
    if not 0 <= y < screen.height:
        return
    theme = deco.theme if deco is not None else "glitter"
    structured = theme != "glitter"
    color = (
        "magenta"
        if god
        else (deco.inner_color if deco is not None and structured else RULE_COLOR)
    )
    glow = glow and not god and deco is not None and deco.outer_color == HEALTH
    if glow:
        color = HEALTH
    screen.put(x, y, text, color, bold=structured and god, dim=not structured and not glow)
    if deco is None or not structured or tick is None:
        return
    width = len(text)
    if width <= 0:
        return
    if theme in ("ashland", "castle") or world_theme(theme) is not None:
        put_rule_motion(screen, x, y, width, deco, tick)
        return
    if theme == "pipboy":
        cycle = max(1, 2 * max(0, width - 1))
        pos = (tick * 2) % cycle
        head = pos if pos < width else cycle - pos
        for dx, ch, bold in (
            (head, "█", True),
            (head - 1, "▓", True),
            (head + 1, "▓", True),
        ):
            if 0 <= dx < width:
                screen.put(x + dx, y, ch, deco.outer_color, bold=bold)
        return
    if theme == "mojave":
        mid = width // 2
        half = max(1, mid)
        wave = (tick * 2) % half
        for dx, ch in (
            (mid - wave, "«"),
            (mid + wave, "»"),
            (mid - wave - 1, "‹"),
            (mid + wave + 1, "›"),
        ):
            if 0 <= dx < width:
                screen.put(x + dx, y, ch, deco.outer_color, bold=True)
        return
    if theme == "vault":
        teeth = ("▀", "▄", "▄", "▀")[tick % 4 :] + ("▀", "▄", "▄", "▀")[: tick % 4]
        for dx in range(min(width, 6)):
            screen.put(x + dx, y, teeth[dx % 4], deco.outer_color, bold=True)
            screen.put(x + width - 1 - dx, y, teeth[(dx + 2) % 4], deco.outer_color, bold=True)
        return
    count = len(_TECH_RAIL_ACCENT)
    for dx in range(min(width, 8)):
        for at, ch in (
            (dx, _TECH_RAIL_ACCENT[(dx - tick) % count]),
            (width - 1 - dx, _TECH_RAIL_ACCENT[(width - 1 - dx + tick) % count]),
        ):
            if ch != " ":
                screen.put(x + at, y, ch, deco.outer_color, dim=(ch == "░"))


def wrap_message(
    msg: GameMessage, width: int, initial_indent: str, subsequent_indent: str
) -> list[str]:
    """Wrap a log message; fight math only breaks between its ``|`` parts."""
    text = msg.text
    if msg.importance == "math":
        text = text.replace(" ", "\xa0").replace("\xa0|\xa0", "\xa0| ")
    lines = textwrap.wrap(
        text, width=width, initial_indent=initial_indent, subsequent_indent=subsequent_indent
    )
    return [ln.replace("\xa0", " ") for ln in lines]


def log_style(msg: GameMessage, prev: GameMessage | None, fresh: bool, turn: int) -> LogLine:
    """Return the style of a message. The text is only its first two columns.

    ``prev`` is the message before it: fight math has no marker of its own after a blow.
    """
    is_math = msg.importance == "math"
    is_alert = msg.tag in ALERT_TAGS
    explains_blow = (
        is_math
        and msg.tag in HARM_TAGS
        and prev is not None
        and prev.importance != "math"
        and prev.tag in HARM_TAGS
        and prev.turn == msg.turn
    )
    marked = is_alert and not explains_blow
    lead = f"{alert_style(msg.tag).static_glyph} " if marked else ("  " if is_math else "> ")
    return LogLine(
        text=lead,
        fresh=fresh,
        is_math=is_math,
        tag=msg.tag if is_alert else "",
        is_current=is_alert and (msg.turn == turn or fresh),
        show_marker=marked,
    )


def styled_rows(style: LogLine, rows: Sequence[str]) -> list[LogLine]:
    """Return the wrapped ``rows`` of a message in its style. Only the first has the marker."""
    return [
        replace(style, text=row, show_marker=style.show_marker and not i)
        for i, row in enumerate(rows)
    ]


def roll_places(
    text: str, rows: Sequence[str], indent: int = 2
) -> list[tuple[tuple[int, int], ...]]:
    """Return where the dice rolls of a message stand in each of its wrapped ``rows``."""
    spans = [m.span() for m in _ROLL_RE.finditer(text)]
    out: list[tuple[tuple[int, int], ...]] = []
    at = 0
    for row in rows:
        body = row[indent:]
        found = text.find(body, at)
        start = found if found >= 0 else at
        at = start + len(body)
        out.append(
            tuple(
                (max(a, start) - start + indent, min(b, at) - start + indent)
                for a, b in spans
                if a < at and b > start
            )
        )
    return out


def put_log_line(
    screen: Screen,
    x: int,
    y: int,
    entry: LogLine,
    width: int,
    *,
    deco: WorldDeco | None = None,
    world_concept: Mapping[str, Any] | None = None,
    tick: int = 0,
) -> None:
    """Draw one row of the log. The marker of new damage pulses with ``tick``."""
    text = entry.text[:width]
    if not text or not 0 <= y < screen.height:
        return
    if not entry.tag:
        color = MATH_COLOR if entry.is_math else LOG_COLOR
        bold = entry.fresh and not entry.is_math
        put_log_text(
            screen, x, y, text, color, bold=bold, dim=not entry.fresh, rolls=entry.rolls
        )
        return
    style = alert_style(entry.tag, deco, world_concept)
    if not entry.show_marker:
        use_fresh = entry.is_current and not entry.is_math
        color = style.text_fresh if use_fresh else style.text_dim
        put_log_text(screen, x, y, text, color, rolls=entry.rolls)
        return
    pulses = entry.is_current and style.pulse
    glyph = style.glyphs[tick % len(style.glyphs)] if pulses else style.static_glyph
    bright = entry.is_current and (not pulses or tick % 2 == 0)
    body_col = style.text_fresh if entry.is_current else style.text_dim
    put_log_text(
        screen,
        x,
        y,
        f"  {text[2:]}",
        body_col,
        bold=pulses and not entry.is_math,
        rolls=entry.rolls,
    )
    screen.put(
        x, y, glyph, style.marker_bright if bright else style.marker_soft, bold=entry.is_current
    )


def _collect_styled_log_lines(
    state: GameState, inner_w: int, rows: int, fresh_count: int
) -> list[LogLine]:
    """Return the last ``rows`` wrapped log lines with damage & freshness styling."""
    if rows <= 0:
        return []
    tail = state.messages[-rows:]
    # Compute freshness backwards so math inherits freshness from the blow it explains.
    fresh_flags: list[bool] = [False] * len(tail)
    rem = fresh_count
    for idx in range(len(tail) - 1, -1, -1):
        msg = tail[idx]
        fresh_flags[idx] = rem > 0
        if msg.importance != "math":
            rem -= 1

    out: list[LogLine] = []
    for idx, msg in enumerate(tail):
        style = log_style(msg, tail[idx - 1] if idx else None, fresh_flags[idx], state.turn)
        wrapped = wrap_message(msg, max(8, inner_w), style.text, "  ") or [style.text.rstrip()]
        out += styled_rows(style, wrapped)
    return out[-rows:]


def collect_log_lines(
    state: GameState, inner_w: int, rows: int, fresh_count: int
) -> list[tuple[str, bool, bool]]:
    """Return the last ``rows`` wrapped log lines as ``(text, is_fresh, is_math)``."""
    return [
        (ln.text, ln.fresh, ln.is_math)
        for ln in _collect_styled_log_lines(state, inner_w, rows, fresh_count)
    ]


def render_console(
    screen: Screen,
    state: GameState,
    *,
    top: int,
    left: int = 0,
    width: int | None = None,
    log_rows: int = 4,
    gm_rows: int = 2,
    glyph_mode: str = "ascii",
    deco: WorldDeco | None = None,
    tick: int = 0,
) -> None:
    """Render the unified Log + Game Master section (bare dim rulers or Tech parallel rails)."""
    max_w = max(24, width if width is not None else screen.width)
    inner_w = max(8, max_w - 2)
    god = bool(getattr(state, "god_mode", False))
    eff_deco = deco if deco is not None else get_active_deco()
    h = ruler_glyph(eff_deco)
    _ = glyph_mode

    def _put_row(y: int, text: str, color: str, *, bold: bool = False, dim: bool = False) -> None:
        if text and 0 <= y < screen.height:
            screen.put(left + 1, y, text[:inner_w], color, bold=bold, dim=dim)

    def _put_rule(y: int, text: str, *, parallax: bool = False, glow: bool = False) -> None:
        put_rule(
            screen,
            left,
            y,
            text[:max_w],
            deco=eff_deco,
            god=god,
            tick=tick if parallax else None,
            glow=glow,
        )

    # --- Log section ---
    _put_rule(top, _rule(max_w, "Log", "[M] history", h))
    fresh_count = len(state.unread_messages)
    state.unread_messages = []
    log_lines = _collect_styled_log_lines(state, inner_w, log_rows, fresh_count)
    wc = getattr(state, "world_concept", None)
    pad = log_rows - len(log_lines)
    for i, entry in enumerate(log_lines):
        put_log_line(
            screen,
            left + 1,
            top + 1 + pad + i,
            entry,
            inner_w,
            deco=eff_deco,
            world_concept=wc,
            tick=tick,
        )

    # --- Game Master section ---
    dy = top + 1 + log_rows
    if gm_rows <= 0:
        _put_rule(dy, h * max_w, parallax=True)
        return
    right_hint = "[GOD] [/] chat" if god else "[/] chat"
    _put_rule(dy, _rule(max_w, "Game Master", right_hint, h), glow=True)
    text = sanitize_ai_prose(getattr(state, "gm_commentary", "") or "")
    gm_lines = textwrap.wrap(text, width=inner_w) if text else []
    if len(gm_lines) > gm_rows:
        gm_lines = gm_lines[:gm_rows]
        gm_lines[-1] = gm_lines[-1][: max(0, inner_w - 3)].rstrip() + "..."
    for i, line in enumerate(gm_lines):
        _put_row(dy + 1 + i, line, GM_COLOR)

    # --- Bottom ruler ---
    _put_rule(dy + 1 + gm_rows, h * max_w, parallax=True, glow=True)
