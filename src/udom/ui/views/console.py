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
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from udom.config import MIN_TERM_HEIGHT
from udom.gm.narrator import sanitize_ai_prose
from udom.ui.deco import WorldDeco, get_active_deco
from udom.ui.screen import Screen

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
class _LogLine:
    text: str
    fresh: bool
    is_math: bool
    tag: str
    is_current: bool
    show_marker: bool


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
) -> None:
    """Draw log text with values set off, dice rolls dimmed and a red ``HP`` where it changes.

    The first ``skip`` columns stay plain.
    """
    screen.put(x, y, text, color, bold=bold, dim=dim)
    num_color = number_color(color, dim=dim)
    rolls = [m.span() for m in _ROLL_RE.finditer(text, skip)]
    for match in _NUMBER_RE.finditer(text, skip):
        at = match.start()
        if any(start <= at < end for start, end in rolls):
            screen.put(x + at, y, match.group(), "grey", dim=True)
        else:
            screen.put(x + at, y, match.group(), num_color, bold=bold)
    hp_color = _HP_SOFT if dim or color in _MUTED | _WARM_SOFT else _HP_BRIGHT
    for match in _HP_CHANGE_RE.finditer(text, skip):
        screen.put(x + match.start(match.lastindex or 0), y, "HP", hp_color, bold=bold)


def _rule(width: int, left_label: str, right_label: str, h: str) -> str:
    """Build a bare horizontal ruler ``-- Left ------- Right --`` ``width`` columns wide."""
    left = f"{h}{h} {left_label} " if left_label else h * 2
    right = f" {right_label} {h}{h}" if right_label else ""
    if len(left) + len(right) <= width:
        return f"{left}{h * (width - len(left) - len(right))}{right}"
    return (left + h * width)[:width]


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


def _collect_styled_log_lines(
    state: GameState, inner_w: int, rows: int, fresh_count: int
) -> list[_LogLine]:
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

    out: list[_LogLine] = []
    wrap_w = max(8, inner_w)
    for idx, msg in enumerate(tail):
        fresh = fresh_flags[idx]
        is_math = msg.importance == "math"
        msg_tag = str(getattr(msg, "tag", "") or "")
        is_alert = msg_tag in ALERT_TAGS
        is_current = is_alert and (msg.turn == state.turn or fresh)
        paired_harm_math = False
        if is_math and msg_tag in HARM_TAGS and idx > 0:
            prev = tail[idx - 1]
            if (
                prev.importance != "math"
                and getattr(prev, "tag", "") in HARM_TAGS
                and prev.turn == msg.turn
            ):
                paired_harm_math = True

        if is_alert and not paired_harm_math:
            initial = f"{alert_style(msg_tag).static_glyph} "
            subsequent, first_marker = "  ", True
        elif is_math:
            initial, subsequent, first_marker = "  ", "  ", False
        else:
            initial, subsequent, first_marker = "> ", "  ", False

        wrapped = wrap_message(msg, wrap_w, initial, subsequent) or [initial.rstrip()]
        for line_i, ln in enumerate(wrapped):
            out.append(
                _LogLine(
                    text=ln,
                    fresh=fresh,
                    is_math=is_math,
                    tag=msg_tag if is_alert else "",
                    is_current=is_current,
                    show_marker=(first_marker and line_i == 0),
                )
            )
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
    is_tech = eff_deco is not None and eff_deco.theme == "tech"
    rule_col = "magenta" if god else (eff_deco.inner_color if is_tech and eff_deco else RULE_COLOR)
    outer_col = eff_deco.outer_color if is_tech and eff_deco else "cyan"
    h = "═" if is_tech else "."
    _ = glyph_mode

    def _put_row(y: int, text: str, color: str, *, bold: bool = False, dim: bool = False) -> None:
        if text and 0 <= y < screen.height:
            screen.put(left + 1, y, text[:inner_w], color, bold=bold, dim=dim)

    def _put_log_row(y: int, text: str, color: str, *, bold: bool, dim: bool) -> None:
        if text and 0 <= y < screen.height:
            put_log_text(screen, left + 1, y, text[:inner_w], color, bold=bold, dim=dim)

    def _put_rule(y: int, text: str, *, parallax: bool = False) -> None:
        if not (0 <= y < screen.height):
            return
        screen.put(left, y, text[:max_w], rule_col, bold=is_tech and god, dim=not is_tech)
        if is_tech and parallax:
            pat_n = len(_TECH_RAIL_ACCENT)
            for dx in range(0, min(max_w, 8)):
                ch = _TECH_RAIL_ACCENT[(dx - tick) % pat_n]
                if ch != " ":
                    screen.put(left + dx, y, ch, outer_col, dim=(ch == "░"))
            for dx in range(max(0, max_w - 8), max_w):
                ch = _TECH_RAIL_ACCENT[(dx + tick) % pat_n]
                if ch != " ":
                    screen.put(left + dx, y, ch, outer_col, dim=(ch == "░"))

    # --- Log section ---
    _put_rule(top, _rule(max_w, "Log", "[M] history", h))
    fresh_count = len(state.unread_messages)
    state.unread_messages = []
    log_lines = _collect_styled_log_lines(state, inner_w, log_rows, fresh_count)
    wc = getattr(state, "world_concept", None)
    pad = log_rows - len(log_lines)
    for i, entry in enumerate(log_lines):
        row_y = top + 1 + pad + i
        if not entry.tag:
            color = MATH_COLOR if entry.is_math else LOG_COLOR
            _put_log_row(
                row_y,
                entry.text,
                color,
                bold=entry.fresh and not entry.is_math,
                dim=not entry.fresh,
            )
            continue
        if not (0 <= row_y < screen.height):
            continue
        style = alert_style(entry.tag, eff_deco, wc)
        if entry.show_marker:
            if entry.is_current and style.pulse:
                m_ch = style.glyphs[tick % len(style.glyphs)]
                m_col = style.marker_bright if tick % 2 == 0 else style.marker_soft
                m_bold = True
                body_col = style.text_fresh
                body_bold = not entry.is_math
            elif entry.is_current:
                m_ch = style.static_glyph
                m_col = style.marker_bright
                m_bold = True
                body_col = style.text_fresh
                body_bold = False
            else:
                m_ch = style.static_glyph
                m_col = style.marker_soft
                m_bold = False
                body_col = style.text_dim
                body_bold = False
            screen.put(left + 1, row_y, m_ch, m_col, bold=m_bold)
            body = entry.text[2:] if len(entry.text) >= 2 else ""
            if body:
                put_log_text(
                    screen,
                    left + 3,
                    row_y,
                    body[: max(0, inner_w - 2)],
                    body_col,
                    bold=body_bold,
                )
        else:
            use_fresh = entry.is_current and not entry.is_math
            _put_log_row(
                row_y,
                entry.text,
                style.text_fresh if use_fresh else style.text_dim,
                bold=False,
                dim=False,
            )

    # --- Game Master section ---
    dy = top + 1 + log_rows
    if gm_rows <= 0:
        _put_rule(dy, h * max_w, parallax=True)
        return
    right_hint = "[GOD] [/] chat" if god else "[/] chat"
    _put_rule(dy, _rule(max_w, "Game Master", right_hint, h))
    text = sanitize_ai_prose(getattr(state, "gm_commentary", "") or "")
    gm_lines = textwrap.wrap(text, width=inner_w) if text else []
    if len(gm_lines) > gm_rows:
        gm_lines = gm_lines[:gm_rows]
        gm_lines[-1] = gm_lines[-1][: max(0, inner_w - 3)].rstrip() + "..."
    for i, line in enumerate(gm_lines):
        _put_row(dy + 1 + i, line, GM_COLOR)

    # --- Bottom ruler ---
    _put_rule(dy + 1 + gm_rows, h * max_w, parallax=True)
