"""Curses implementation of the Screen protocol (8/16-color friendly)."""

from __future__ import annotations

import curses
import os
import sys
from collections import OrderedDict
from typing import TYPE_CHECKING, Any

from udom.config import MIN_TERM_HEIGHT, MIN_TERM_WIDTH
from udom.ui.art import basic_color_for_xterm
from udom.ui.themes import map_color_for_theme

if TYPE_CHECKING:
    from udom.ui.quest_marker import QuestMarker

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
for _attr, _label in (
    ("KEY_SR", "CTRL_UP"),
    ("KEY_SF", "CTRL_DOWN"),
    ("KEY_A1", "7"),
    ("KEY_A3", "9"),
    ("KEY_B2", "5"),
    ("KEY_C1", "1"),
    ("KEY_C3", "3"),
):
    _code = getattr(curses, _attr, None)
    if _code is not None:
        _SPECIAL_KEYS[_code] = _label

_KEYNAME_MAP: dict[bytes, str] = {
    b"kLFT5": "CTRL_LEFT",
    b"kLFT3": "CTRL_LEFT",
    b"kRIT5": "CTRL_RIGHT",
    b"kRIT3": "CTRL_RIGHT",
    b"kUP5": "CTRL_UP",
    b"kSR": "CTRL_UP",
    b"kDN5": "CTRL_DOWN",
    b"kSF": "CTRL_DOWN",
}

_CSI_SS3_MAP: dict[str, str] = {
    "[A": "UP",
    "[B": "DOWN",
    "[C": "RIGHT",
    "[D": "LEFT",
    "OA": "UP",
    "OB": "DOWN",
    "OC": "RIGHT",
    "OD": "LEFT",
    "[1;5D": "CTRL_LEFT",
    "[1;3D": "CTRL_LEFT",
    "[5D": "CTRL_LEFT",
    "[1;5C": "CTRL_RIGHT",
    "[1;3C": "CTRL_RIGHT",
    "[5C": "CTRL_RIGHT",
    "[1;5A": "CTRL_UP",
    "[1;2A": "CTRL_UP",
    "[1;5B": "CTRL_DOWN",
    "[1;2B": "CTRL_DOWN",
    "[3~": "DELETE",
    "[H": "HOME",
    "[1~": "HOME",
    "OH": "HOME",
    "[F": "END",
    "[4~": "END",
    "OF": "END",
}

_MOUSE_WHEEL_UP = getattr(curses, "BUTTON4_PRESSED", 0)
# macOS ncurses 6.0 has no button 5: it reports wheel-down as a mouse-position event.
_MOUSE_WHEEL_DOWN = getattr(
    curses, "BUTTON5_PRESSED", getattr(curses, "REPORT_MOUSE_POSITION", 0)
)


class CursesScreen:
    """Wraps a ``curses`` window to satisfy the ``Screen`` protocol."""

    supports_animation: bool = True
    quest_marker: QuestMarker | None = None
    background_art: bool = True

    def __init__(self, stdscr: Any, *, theme: str = "default") -> None:
        self._stdscr = stdscr
        self._pairs: dict[str, int] = {}
        self._art_pairs: OrderedDict[tuple[int, int], int] = OrderedDict()
        self._next_pair = 1
        self._background = curses.COLOR_BLACK
        self._timeout_ms = -1
        self.theme = theme
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        if "ESCDELAY" not in os.environ:
            curses.set_escdelay(_ESC_DELAY_MS)
        stdscr.keypad(True)
        self._mouse_enabled = False
        wheel_mask = _MOUSE_WHEEL_UP | _MOUSE_WHEEL_DOWN
        if wheel_mask:
            try:
                curses.mouseinterval(0)
                avail, _ = curses.mousemask(wheel_mask)
                self._mouse_enabled = bool(avail)
            except curses.error:
                pass
        if not self._mouse_enabled and sys.stdout.isatty():
            try:
                sys.stdout.write("\x1b[?1007l")
                sys.stdout.flush()
            except OSError:
                pass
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

    def _parse_xterm_spec(self, color: str) -> tuple[int, int] | None:
        """Parse ``x<fg>`` or ``x<fg>:x<bg>`` into ``(fg, bg)`` curses color indices."""
        if ":" in color:
            fg_s, bg_s = color.split(":", 1)
            if not (
                fg_s[:1] == "x"
                and fg_s[1:].isdigit()
                and bg_s[:1] == "x"
                and bg_s[1:].isdigit()
            ):
                return None
            return int(fg_s[1:]), int(bg_s[1:])
        if color[:1] == "x" and color[1:].isdigit():
            return int(color[1:]), self._background
        return None

    def _pair_for(self, color: str) -> int:
        """Return the pair for a color name, ``x<fg>``, or ``x<fg>:x<bg>`` half-block pixel."""
        if color in self._pairs:
            return self._pairs[color]
        spec = self._parse_xterm_spec(color)
        if spec is None or not self._pairs:
            return 0
        fg, bg = spec
        if curses.COLORS < 256:
            return self._pairs.get(basic_color_for_xterm(fg), 0)
        if spec in self._art_pairs:
            self._art_pairs.move_to_end(spec)
            return self._art_pairs[spec]
        if self._next_pair < min(curses.COLOR_PAIRS, 256):
            pair_id = self._next_pair
            self._next_pair += 1
        elif self._art_pairs:
            _, pair_id = self._art_pairs.popitem(last=False)
        else:
            return 0
        try:
            curses.init_pair(pair_id, fg, bg)
        except curses.error:
            return self._pairs.get(basic_color_for_xterm(fg), 0)
        self._art_pairs[spec] = pair_id
        return pair_id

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
        if color == "cursor":
            return curses.A_REVERSE | (curses.A_BOLD if bold else 0)
        if color.startswith("cursor:"):
            base_col = color.split(":", 1)[1]
            mapped_color, force_bold = map_color_for_theme(base_col, self.theme)
            pair_id = self._pair_for(mapped_color)
            attr = (curses.color_pair(pair_id) if pair_id else 0) | curses.A_REVERSE
            if bold or force_bold:
                attr |= curses.A_BOLD
            return attr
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
            miss_c = max(0, MIN_TERM_WIDTH - self.width)
            miss_r = max(0, MIN_TERM_HEIGHT - self.height)
            lines = (
                f"Terminal too small: {self.width}x{self.height}",
                f"Need at least {MIN_TERM_WIDTH}x{MIN_TERM_HEIGHT} "
                f"(+{miss_c} cols, +{miss_r} rows).",
                "Resize/maximize window or zoom font out to continue.",
            )
            for row, txt in enumerate(lines):
                self.put(0, row, txt, "yellow" if row == 0 else "cyan", bold=(row == 0))
        self._stdscr.refresh()

    def _decode_escape(self) -> str | None:
        """Peek non-blocking bytes after ESC to decode Alt and CSI/SS3 key chords."""
        self._stdscr.timeout(0)
        try:
            try:
                nxt = self._stdscr.get_wch()
            except curses.error:
                return "ESC"
            if isinstance(nxt, int):
                if nxt == curses.KEY_BACKSPACE:
                    return "ALT_BACKSPACE"
                try:
                    curses.unget_wch(nxt)
                except curses.error:
                    pass
                return "ESC"
            if nxt in ("b", "B"):
                return "ALT_B"
            if nxt in ("f", "F"):
                return "ALT_F"
            if nxt in ("d", "D"):
                return "ALT_D"
            if nxt in ("\x7f", "\b"):
                return "ALT_BACKSPACE"
            if nxt in ("[", "O"):
                seq = nxt
                for _ in range(6):
                    try:
                        c = self._stdscr.get_wch()
                    except curses.error:
                        break
                    if not isinstance(c, str):
                        break
                    seq += c
                    if "@" <= c <= "~":
                        break
                return _CSI_SS3_MAP.get(seq)
            try:
                curses.unget_wch(nxt)
            except curses.error:
                pass
            return "ESC"
        finally:
            self._stdscr.timeout(self._timeout_ms)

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
            if ch == curses.KEY_MOUSE:
                try:
                    _, _, _, _, bstate = curses.getmouse()
                except curses.error:
                    return None
                if _MOUSE_WHEEL_UP and (bstate & _MOUSE_WHEEL_UP):
                    return "SCROLL_UP"
                if _MOUSE_WHEEL_DOWN and (bstate & _MOUSE_WHEEL_DOWN):
                    return "SCROLL_DOWN"
                return None
            mapped = _SPECIAL_KEYS.get(ch)
            if mapped is not None:
                return mapped
            try:
                return _KEYNAME_MAP.get(curses.keyname(ch))
            except curses.error:
                return None
        if ch == "\x1b":
            return self._decode_escape()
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
        self._timeout_ms = max(0, int(timeout_ms))
        self._stdscr.timeout(self._timeout_ms)
        try:
            return self._read_key()
        finally:
            self._timeout_ms = -1
            self._stdscr.timeout(-1)
