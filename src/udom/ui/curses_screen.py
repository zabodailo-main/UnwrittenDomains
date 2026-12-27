"""Curses implementation of the Screen protocol (8/16-color friendly)."""

from __future__ import annotations

import curses
import os
from typing import Any

from udom.config import MIN_TERM_HEIGHT, MIN_TERM_WIDTH
from udom.ui.art import basic_color_for_xterm
from udom.ui.themes import map_color_for_theme

_COLOR_MAP = {
    "black": curses.COLOR_BLACK,
    "red": curses.COLOR_RED,
    "green": curses.COLOR_GREEN,
    "yellow": curses.COLOR_YELLOW,
    "brown": curses.COLOR_YELLOW,
    "blue": curses.COLOR_BLUE,
    "magenta": curses.COLOR_MAGENTA,
    "cyan": curses.COLOR_CYAN,
    "white": curses.COLOR_WHITE,
    "grey": curses.COLOR_WHITE,
}

# 256-color shades so visible vs remembered (fog-of-war) tiles stay clearly distinct
# even on terminals where A_DIM is ignored or renders identically to non-bold white.
_GREY_256 = "x252"
_DIM_256_COLORS: dict[str, str] = {
    "white": "x242",
    "grey": "x240",
    "yellow": "x94",
    "brown": "x94",
    "green": "x65",
    "cyan": "x66",
    "blue": "x24",
    "red": "x95",
    "magenta": "x96",
}

# ncurses waits 1000 ms by default to tell a lone ESC from an escape sequence.
_ESC_DELAY_MS = 50

_SPECIAL_KEYS = {
    curses.KEY_UP: "UP",
    curses.KEY_DOWN: "DOWN",
    curses.KEY_LEFT: "LEFT",
    curses.KEY_RIGHT: "RIGHT",
    curses.KEY_ENTER: "ENTER",
    curses.KEY_BACKSPACE: "BACKSPACE",
    curses.KEY_DC: "DELETE",
    curses.KEY_PPAGE: "PGUP",
    curses.KEY_NPAGE: "PGDN",
    curses.KEY_HOME: "HOME",
    curses.KEY_END: "END",
}


class CursesScreen:
    """Wraps a ``curses`` window to satisfy the ``Screen`` protocol."""

    def __init__(self, stdscr: Any, *, theme: str = "default") -> None:
        self._stdscr = stdscr
        self._pairs: dict[str, int] = {}
        self._next_pair = 1
        self._background = curses.COLOR_BLACK
        self.theme = theme
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        if "ESCDELAY" not in os.environ:
            curses.set_escdelay(_ESC_DELAY_MS)
        stdscr.keypad(True)
        if curses.has_colors():
            curses.start_color()
            try:
                curses.use_default_colors()
                self._background = -1
            except curses.error:
                pass
            for name, fg in _COLOR_MAP.items():
                if name == "black":
                    continue
                if not self._add_pair(name, fg):
                    break

    def _add_pair(self, name: str, fg: int) -> bool:
        # color_pair() can only encode 256 pairs in a character attribute.
        if self._next_pair >= min(curses.COLOR_PAIRS, 256):
            return False
        try:
            curses.init_pair(self._next_pair, fg, self._background)
        except curses.error:
            return False
        self._pairs[name] = self._next_pair
        self._next_pair += 1
        return True

    def _pair_for(self, color: str) -> int:
        """Return the pair for a color name or an ``x<index>`` xterm-256 color."""
        if color in self._pairs or not (color[:1] == "x" and color[1:].isdigit()):
            return self._pairs.get(color, 0)
        index = int(color[1:])
        if not self._pairs:
            return 0
        if curses.COLORS < 256 or not self._add_pair(color, index):
            self._pairs[color] = self._pairs.get(basic_color_for_xterm(index), 0)
        return self._pairs[color]

    @property
    def width(self) -> int:
        _, w = self._stdscr.getmaxyx()
        return max(1, int(w))

    @property
    def height(self) -> int:
        h, _ = self._stdscr.getmaxyx()
        return max(1, int(h))

    def is_too_small(self) -> bool:
        return self.width < MIN_TERM_WIDTH or self.height < MIN_TERM_HEIGHT

    def clear(self) -> None:
        self._stdscr.erase()

    def set_theme(self, theme: str) -> None:
        self.theme = theme

    def _attr(self, color: str, bold: bool, dim: bool) -> int:
        mapped_color, force_bold = map_color_for_theme(color, self.theme)
        has_256 = bool(self._pairs) and curses.COLORS >= 256
        if dim:
            if has_256 and mapped_color in _DIM_256_COLORS:
                pair_id = self._pair_for(_DIM_256_COLORS[mapped_color])
                return curses.color_pair(pair_id) if pair_id else 0
            pair_id = self._pair_for(mapped_color)
            attr = curses.color_pair(pair_id) if pair_id else 0
            return attr | curses.A_DIM
        if mapped_color == "grey":
            pair_id = self._pair_for(_GREY_256 if has_256 else "white")
        else:
            pair_id = self._pair_for(mapped_color)
        attr = curses.color_pair(pair_id) if pair_id else 0
        if bold or force_bold:
            attr |= curses.A_BOLD
        return attr

    def put(
        self,
        x: int,
        y: int,
        text: str,
        color: str = "white",
        *,
        bold: bool = False,
        dim: bool = False,
    ) -> None:
        max_h, max_w = self._stdscr.getmaxyx()
        if not (0 <= y < max_h) or x >= max_w:
            return
        if x < 0:
            text = text[-x:]
            x = 0
        clipped = text[: max(0, max_w - x)]
        if not clipped:
            return
        attr = self._attr(color, bold, dim)
        try:
            self._stdscr.addstr(y, x, clipped, attr)
        except curses.error:
            # Curses raises error when writing the bottom-right corner cell.
            if y == max_h - 1 and x + len(clipped) >= max_w and len(clipped) > 1:
                try:
                    self._stdscr.addstr(y, x, clipped[:-1], attr)
                except curses.error:
                    pass

    def refresh(self) -> None:
        if self.is_too_small():
            self._stdscr.erase()
            msg = (
                f"Terminal too small ({self.width}x{self.height}). "
                f"Need at least {MIN_TERM_WIDTH}x{MIN_TERM_HEIGHT}."
            )
            self.put(0, 0, msg, "yellow", bold=True)
        self._stdscr.refresh()

    def _read_key(self) -> str | None:
        """Read one key, returning ``None`` on timeout, resize, or an unmapped function key."""
        try:
            ch = self._stdscr.get_wch()
        except curses.error:
            return None
        if isinstance(ch, int):
            if ch == curses.KEY_RESIZE:
                self.refresh()
                return None
            return _SPECIAL_KEYS.get(ch)
        if ch == "\x1b":
            return "ESC"
        if ch in ("\n", "\r"):
            return "ENTER"
        if ch in ("\b", "\x7f"):
            return "BACKSPACE"
        return ch

    def get_key(self) -> str:
        while True:
            decoded = self._read_key()
            if decoded is not None:
                return decoded

    def poll_key(self, timeout_ms: int = 0) -> str | None:
        """Non-blocking/timed key read returning ``None`` on timeout or resize."""
        self._stdscr.timeout(max(0, int(timeout_ms)))
        try:
            return self._read_key()
        finally:
            self._stdscr.timeout(-1)
