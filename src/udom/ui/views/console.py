"""Unified bottom console: game event log + Game Master commentary in one framed box.

Layout (ASCII glyph mode)::

    .- Log ------------------------------------------ [M] history -.
    | > You pick up the Spirit Tonic.                               |
    | > Hungry Ghoul falls! (+36 XP)                                |
    +- Game Master ---------------------------------- [/] chat -----+
    | Frost-rimmed iron groans, smelling of old copper and pepper...|
    '---------------------------------------------------------------'

The log section uses its own color (green; fresh lines bold, older lines dim) so it
never blends with the yellow Game Master prose below the divider.
"""

from __future__ import annotations

import textwrap
from typing import TYPE_CHECKING

from udom.gm.narrator import sanitize_ai_prose, select_gm_border
from udom.ui.screen import Screen

if TYPE_CHECKING:
    from udom.engine.game import GameState

LOG_COLOR = "green"
GM_COLOR = "yellow"
MIN_CONSOLE_HEIGHT = 16


def console_rows(screen_height: int) -> tuple[int, int] | None:
    """Return ``(log_rows, gm_rows)`` for the unified console, or ``None`` if too short."""
    if screen_height < MIN_CONSOLE_HEIGHT:
        return None
    if screen_height >= 40:
        return 6, 3
    if screen_height >= 32:
        return 5, 3
    if screen_height >= 28:
        return 4, 2
    return 2, 2


def console_height(screen_height: int) -> int:
    """Total rows (borders + divider + text rows) used by the console, ``0`` if unavailable."""
    rows = console_rows(screen_height)
    if rows is None:
        return 0
    return rows[0] + rows[1] + 3


def _rule(width: int, left_label: str, right_label: str, *, lc: str, rc: str, h: str) -> str:
    """Build ``l- Left ----- Right -r`` exactly ``width`` columns wide."""
    inner = max(2, width - 2)
    left = f"{h} {left_label} " if left_label else h
    right = f" {right_label} {h}" if right_label else ""
    if len(left) + len(right) < inner:
        return f"{lc}{left}{h * (inner - len(left) - len(right))}{right}{rc}"
    if len(left) < inner:
        return f"{lc}{left}{h * (inner - len(left))}{rc}"
    return f"{lc}{h * inner}{rc}"


def collect_log_lines(
    state: GameState, inner_w: int, rows: int, fresh_count: int
) -> list[tuple[str, bool]]:
    """Return the last ``rows`` wrapped log lines as ``(text, is_fresh)``."""
    msgs = state.messages[-(rows + 6) :]
    fresh_from = len(msgs) - min(fresh_count, len(msgs))
    lines: list[tuple[str, bool]] = []
    for idx, msg in enumerate(msgs):
        fresh = idx >= fresh_from
        wrapped = textwrap.wrap(
            msg.text,
            width=max(8, inner_w - 2),
            initial_indent="> ",
            subsequent_indent="  ",
        ) or [""]
        lines.extend((ln, fresh) for ln in wrapped)
    return lines[-rows:] if rows > 0 else []


def render_console(
    screen: Screen,
    state: GameState,
    *,
    top: int,
    left: int = 0,
    width: int | None = None,
    log_rows: int = 2,
    gm_rows: int = 2,
    glyph_mode: str = "ascii",
) -> None:
    """Render the unified Log + Game Master box and mark unread messages as seen."""
    max_w = max(24, width if width is not None else screen.width)
    inner_w = max(8, max_w - 4)
    god = bool(getattr(state, "god_mode", False))

    wc = state.world_concept if isinstance(state.world_concept, dict) else {}
    aesthetic = wc.get("aesthetic", {}) if isinstance(wc.get("aesthetic"), dict) else {}
    theme_hint = " ".join(
        [
            str(state.world_name or ""),
            str(wc.get("name", "")),
            str(aesthetic.get("motif", "")),
            str(wc.get("premise", "")),
        ]
    )
    border = "magenta" if god else select_gm_border(theme_hint)[0]

    if glyph_mode == "unicode":
        tl, tr, bl, br, h, v, jl, jr = "┌", "┐", "└", "┘", "─", "│", "├", "┤"
    else:
        tl, tr, bl, br, h, v, jl, jr = ".", ".", "'", "'", "-", "|", "+", "+"

    def _put_row(y: int, text: str, color: str, *, bold: bool = False, dim: bool = False) -> None:
        if not (0 <= y < screen.height):
            return
        screen.put(left, y, v, border, dim=True)
        screen.put(left + max_w - 1, y, v, border, dim=True)
        if text:
            screen.put(left + 2, y, text[:inner_w], color, bold=bold, dim=dim)

    # --- Top border (Log) ---
    y = top
    if 0 <= y < screen.height:
        screen.put(left, y, _rule(max_w, "Log", "[M] history", lc=tl, rc=tr, h=h), border, dim=True)

    # --- Log section ---
    fresh_count = len(state.unread_messages)
    state.unread_messages = []
    log_lines = collect_log_lines(state, inner_w, log_rows, fresh_count)
    pad = log_rows - len(log_lines)
    for i in range(log_rows):
        ry = top + 1 + i
        li = i - pad
        if li < 0:
            _put_row(ry, "", LOG_COLOR)
            continue
        text, fresh = log_lines[li]
        _put_row(ry, text, LOG_COLOR, bold=fresh, dim=not fresh)

    # --- Divider (Game Master) ---
    dy = top + 1 + log_rows
    right_hint = "[GOD] [/] chat" if god else "[/] chat"
    if 0 <= dy < screen.height:
        screen.put(
            left,
            dy,
            _rule(max_w, "Game Master", right_hint, lc=jl, rc=jr, h=h),
            border,
            dim=True,
        )

    # --- Game Master section ---
    text = sanitize_ai_prose(getattr(state, "gm_commentary", "") or "")
    if not text:
        text = "Quiet settles around you as the world waits for your next step."
    gm_lines = textwrap.wrap(text, width=inner_w)
    if len(gm_lines) > gm_rows:
        gm_lines = gm_lines[:gm_rows]
        gm_lines[-1] = gm_lines[-1][: max(0, inner_w - 3)].rstrip() + "..."
    for i in range(gm_rows):
        _put_row(dy + 1 + i, gm_lines[i] if i < len(gm_lines) else "", GM_COLOR)

    # --- Bottom border ---
    by = dy + 1 + gm_rows
    if 0 <= by < screen.height:
        screen.put(left, by, f"{bl}{h * max(0, max_w - 2)}{br}"[:max_w], border, dim=True)
