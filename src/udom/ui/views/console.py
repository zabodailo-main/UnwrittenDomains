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
blow in cyan.
"""

from __future__ import annotations

import textwrap
from typing import TYPE_CHECKING

from udom.gm.narrator import sanitize_ai_prose
from udom.ui.screen import Screen

if TYPE_CHECKING:
    from udom.engine.game import GameMessage, GameState

LOG_COLOR = "green"
GM_COLOR = "yellow"
RULE_COLOR = "grey"
MATH_COLOR = "cyan"
MIN_CONSOLE_HEIGHT = 16


def console_rows(screen_height: int, *, include_gm: bool = True) -> tuple[int, int] | None:
    """Return ``(log_rows, gm_rows)`` for the unified console, or ``None`` if too short."""
    if screen_height < MIN_CONSOLE_HEIGHT:
        return None
    # Two blows with their math take four to six lines.
    log_rows = 8 if screen_height >= 36 else 6 if screen_height >= 30 else 4
    if not include_gm:
        return log_rows, 0
    return log_rows, (3 if screen_height >= 32 else 2)


def console_height(screen_height: int, *, include_gm: bool = True) -> int:
    """Total rows (rules + text rows) used by the console, ``0`` if unavailable."""
    rows = console_rows(screen_height, include_gm=include_gm)
    if rows is None:
        return 0
    if rows[1] <= 0:
        return rows[0] + 2
    return rows[0] + rows[1] + 3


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


def collect_log_lines(
    state: GameState, inner_w: int, rows: int, fresh_count: int
) -> list[tuple[str, bool, bool]]:
    """Return the last ``rows`` wrapped log lines as ``(text, is_fresh, is_math)``."""
    lines: list[tuple[str, bool, bool]] = []
    for msg in reversed(state.messages[-rows:] if rows > 0 else []):
        # Math isn't counted as unread, so it is as fresh as the blow it explains.
        fresh = fresh_count > 0
        is_math = msg.importance == "math"
        fresh_count -= not is_math
        wrapped = wrap_message(msg, max(8, inner_w), "  " if is_math else "> ", "  ") or [""]
        lines[:0] = [(ln, fresh, is_math) for ln in wrapped]
    return lines[-rows:]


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
) -> None:
    """Render the unified Log + Game Master section (bare dim rulers, no box)."""
    max_w = max(24, width if width is not None else screen.width)
    inner_w = max(8, max_w - 2)
    god = bool(getattr(state, "god_mode", False))
    rule_col = "magenta" if god else RULE_COLOR
    h = "."
    _ = glyph_mode

    def _put_row(y: int, text: str, color: str, *, bold: bool = False, dim: bool = False) -> None:
        if text and 0 <= y < screen.height:
            screen.put(left + 1, y, text[:inner_w], color, bold=bold, dim=dim)

    def _put_rule(y: int, text: str) -> None:
        if 0 <= y < screen.height:
            screen.put(left, y, text[:max_w], rule_col, dim=True)

    # --- Log section ---
    _put_rule(top, _rule(max_w, "Log", "[M] history", h))
    fresh_count = len(state.unread_messages)
    state.unread_messages = []
    log_lines = collect_log_lines(state, inner_w, log_rows, fresh_count)
    pad = log_rows - len(log_lines)
    for i, (text, fresh, is_math) in enumerate(log_lines):
        color = MATH_COLOR if is_math else LOG_COLOR
        _put_row(top + 1 + pad + i, text, color, bold=fresh and not is_math, dim=not fresh)

    # --- Game Master section ---
    dy = top + 1 + log_rows
    if gm_rows <= 0:
        _put_rule(dy, h * max_w)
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
    _put_rule(dy + 1 + gm_rows, h * max_w)
