"""Curses implementation of the Screen protocol (8/16-color friendly)."""

from __future__ import annotations

import curses
import os
import sys
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from udom.config import MIN_TERM_HEIGHT, MIN_TERM_WIDTH
from udom.ui.art import basic_color_for_xterm
from udom.ui.health_glow import FAINT, GLOW, HEALTH, basic_color
from udom.ui.mouse import HOVER, HOVER_ROW, Clicks, keys_for_click
from udom.ui.screen import TILE_CURSOR
from udom.ui.themes import (
    is_visual_theme,
    map_color_for_theme,
    theme_dim_color,
    theme_pinned_256,
)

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

# Core UI 256-color foreground pairs pinned permanently outside the art LRU cache
# so pixel-art saturation can never evict and overwrite text cells mid-frame.
_PINNED_UI_256: tuple[str, ...] = tuple(
    dict.fromkeys(
        (
            _GREY_256,
            *_DIM_256_COLORS.values(),
            *FAINT,
            *FAINT.values(),
            "x25",
            "x55",
            "x230",
            "x83",
            "x77",
            "x226",
            "x184",
            "x203",
            "x167",
            "x222",
            "x180",
            "x159",
            "x187",
            "x204",
            "x168",
            "x211",
            "x132",
            "x209",
            "x210",
            "x174",
            "x131",
        )
    )
)
_PINNED_UI_256_SET: frozenset[str] = frozenset(_PINNED_UI_256)

_ANSI_16_RGB: tuple[tuple[int, int, int], ...] = (
    (0, 0, 0),
    (128, 0, 0),
    (0, 128, 0),
    (128, 128, 0),
    (0, 0, 128),
    (128, 0, 128),
    (0, 128, 128),
    (192, 192, 192),
    (128, 128, 128),
    (255, 0, 0),
    (0, 255, 0),
    (255, 255, 0),
    (0, 0, 255),
    (255, 0, 255),
    (0, 255, 255),
    (255, 255, 255),
)
_XTERM_CUBE_LEVELS: tuple[int, ...] = (0, 95, 135, 175, 215, 255)


def _xterm_index_rgb(index: int) -> tuple[int, int, int]:
    """Return approximate RGB for an xterm color index (treating default < 0 as black)."""
    if index < 0:
        return (0, 0, 0)
    if index < 16:
        return _ANSI_16_RGB[index]
    if index >= 232:
        level = 8 + 10 * min(23, index - 232)
        return (level, level, level)
    cube = index - 16
    return (
        _XTERM_CUBE_LEVELS[cube // 36],
        _XTERM_CUBE_LEVELS[cube // 6 % 6],
        _XTERM_CUBE_LEVELS[cube % 6],
    )


def _rgb_dist_sq(a: tuple[int, int, int], b: tuple[int, int, int]) -> int:
    dr, dg, db = a[0] - b[0], a[1] - b[1], a[2] - b[2]
    return dr * dr + dg * dg + db * db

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
_MOUSE_LEFT, _MOUSE_RIGHT = curses.BUTTON1_PRESSED, curses.BUTTON3_PRESSED
_MOUSE_LEFT_UP, _MOUSE_RIGHT_UP = curses.BUTTON1_RELEASED, curses.BUTTON3_RELEASED
# After an event that nobody asked for, ncurses waits for the next key without a timeout, and
# the hero would stand still in the middle of a walk. So releases and the middle button count.
_MOUSE_BUTTONS = (
    _MOUSE_LEFT
    | _MOUSE_RIGHT
    | _MOUSE_LEFT_UP
    | _MOUSE_RIGHT_UP
    | curses.BUTTON2_PRESSED
    | curses.BUTTON2_RELEASED
)
# Where ncurses knows button 5, this is really the mouse moving.
_MOUSE_MOVED = curses.REPORT_MOUSE_POSITION if hasattr(curses, "BUTTON5_PRESSED") else 0
# Report every movement, as "ESC [ < button ; x ; y M". That tells moving from the wheel, and
# ncurses, which can't on macOS, leaves these to ``_decode_escape``.
_MOUSE_REPORTS_ON = "\x1b[?1003h\x1b[?1006h"
_MOUSE_REPORTS_OFF = "\x1b[?1003l\x1b[?1006l"
_POINTER_THIN, _POINTER_USUAL = "\x1b]22;crosshair\x1b\\", "\x1b]22;\x1b\\"
_BACKGROUND_SET, _BACKGROUND_USUAL = "\x1b]11;{}\x1b\\", "\x1b]111\x1b\\"
_MOUSE_WAIT_MS = 50  # For the rest of a report that came in two parts.
_NOTHING = "NOTHING"  # Mouse news that is no key. Waiting for one goes on.


def _held_ctrl(bstate: int) -> bool:
    return bool(bstate & curses.BUTTON_CTRL)


class CursesScreen:
    """Wraps a ``curses`` window to satisfy the ``Screen`` protocol."""

    supports_animation: bool = True
    quest_marker: QuestMarker | None = None
    background_art: bool = True
    clicks_on: bool = True
    look_at: Callable[[tuple[int, int], int], str] | None = None
    hover_from: tuple[tuple[int, int] | None] | None = None

    def __init__(self, stdscr: Any, *, theme: str = "default") -> None:
        self._stdscr = stdscr
        self._pairs: dict[str, int] = {}
        self._art_pairs: OrderedDict[tuple[int, int], int] = OrderedDict()
        self._frame_pairs: set[int] = set()
        self._prev_frame_pairs: set[int] = set()
        self._frame_fallback: dict[tuple[int, int], int] = {}
        self._queued_keys: deque[str] = deque()
        self.clicks = Clicks()
        self._next_pair = 1
        self._background = curses.COLOR_BLACK
        self._timeout_ms = -1
        self.theme = theme
        self._bypass_visual_theme = False
        self._tint = ""
        self._theme_pinned: frozenset[str] = frozenset(theme_pinned_256(theme))
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        if "ESCDELAY" not in os.environ:
            curses.set_escdelay(_ESC_DELAY_MS)
        stdscr.keypad(True)
        self._mouse_enabled = False
        self._button_down = False
        self._pointer: tuple[int, int] | None = None  # The mouse, until a key is pressed.
        self._pointer_news = False
        self._thin_pointer = False
        self._covered: list[tuple[int, int, int, Any]] = []  # Where, what was drawn, what is under.
        try:
            curses.mouseinterval(0)
            avail, _ = curses.mousemask(
                _MOUSE_WHEEL_UP | _MOUSE_WHEEL_DOWN | _MOUSE_BUTTONS | _MOUSE_MOVED
            )
            self._mouse_enabled = bool(avail)
        except curses.error:
            pass
        self._tell_terminal(_MOUSE_REPORTS_ON if self._mouse_enabled else "\x1b[?1007l")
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
            if curses.COLORS >= 256:
                for spec in dict.fromkeys((*_PINNED_UI_256, *theme_pinned_256(theme))):
                    if not self._add_pair(spec, int(spec[1:])):
                        break

    def _tell_terminal(self, codes: str) -> None:
        if sys.stdout.isatty():
            try:
                sys.stdout.write(codes)
                sys.stdout.flush()
            except OSError:
                pass

    def close(self) -> None:
        """Stop the mouse reports, which ncurses didn't start, or the shell would get them."""
        if self._mouse_enabled:
            self._tell_terminal(_MOUSE_REPORTS_OFF)
        self._shape_pointer(over_map=False)
        self.set_background("")

    def set_background(self, color: str) -> None:
        """Color what is behind all text, as ``#rrggbb``. Empty: as the player had it."""
        if color == self._tint or os.environ.get("TERM") in ("linux", "dumb"):
            return
        self._tint = color
        self._tell_terminal(_BACKGROUND_SET.format(color) if color else _BACKGROUND_USUAL)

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

    def _pick_evictable_art_spec(self) -> tuple[int, int] | None:
        """Pick an LRU art pair not used this frame, preferring ones unused last frame too."""
        fallback: tuple[int, int] | None = None
        for spec, pid in self._art_pairs.items():
            if pid in self._frame_pairs:
                continue
            if pid not in self._prev_frame_pairs:
                return spec
            if fallback is None:
                fallback = spec
        return fallback

    def _fallback_pair_without_init(self, fg: int, bg: int) -> int:
        """Reuse the closest existing pair without calling ``curses.init_pair`` mid-frame."""
        key = (fg, bg)
        cached = self._frame_fallback.get(key)
        if cached is not None:
            return cached
        fg_rgb = _xterm_index_rgb(fg)
        if bg == self._background:
            same_bg = [
                (cand_fg, pid)
                for (cand_fg, cand_bg), pid in self._art_pairs.items()
                if cand_bg == self._background
            ]
            if same_bg:
                _, chosen = min(
                    same_bg, key=lambda item: _rgb_dist_sq(fg_rgb, _xterm_index_rgb(item[0]))
                )
            else:
                chosen = self._pairs.get(basic_color_for_xterm(fg), 0)
        elif self._art_pairs:
            bg_rgb = _xterm_index_rgb(bg)
            non_default = [
                (spec, pid)
                for spec, pid in self._art_pairs.items()
                if spec[1] != self._background
            ]
            pool = non_default if non_default else list(self._art_pairs.items())
            _, chosen = min(
                pool,
                key=lambda item: (
                    _rgb_dist_sq(fg_rgb, _xterm_index_rgb(item[0][0]))
                    + _rgb_dist_sq(bg_rgb, _xterm_index_rgb(item[0][1]))
                ),
            )
        else:
            chosen = self._pairs.get(basic_color_for_xterm(fg), 0)
        self._frame_fallback[key] = chosen
        return chosen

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
        if (
            (color in _PINNED_UI_256_SET or color in self._theme_pinned)
            and bg == self._background
            and self._next_pair < min(curses.COLOR_PAIRS, 256)
        ):
            if self._add_pair(color, fg):
                return self._pairs[color]
        if spec in self._art_pairs:
            self._art_pairs.move_to_end(spec)
            pid = self._art_pairs[spec]
            self._frame_pairs.add(pid)
            return pid
        if self._next_pair < min(curses.COLOR_PAIRS, 256):
            pair_id = self._next_pair
            self._next_pair += 1
        else:
            evict_spec = self._pick_evictable_art_spec()
            if evict_spec is None:
                return self._fallback_pair_without_init(fg, bg)
            pair_id = self._art_pairs.pop(evict_spec)
        try:
            curses.init_pair(pair_id, fg, bg)
        except curses.error:
            return self._pairs.get(basic_color_for_xterm(fg), 0)
        self._art_pairs[spec] = pair_id
        self._frame_pairs.add(pair_id)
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
        self._covered = []
        self.clicks = Clicks()
        self._prev_frame_pairs = self._frame_pairs
        self._frame_pairs = set()
        self._frame_fallback = {}

    def set_theme(self, theme: str) -> None:
        self.theme = theme
        self._theme_pinned = frozenset(theme_pinned_256(theme))

    def _attr(self, color: str, bold: bool, dim: bool) -> int:
        eff_theme = (
            "classic"
            if (self._bypass_visual_theme and is_visual_theme(self.theme))
            else self.theme
        )
        if color == "cursor":
            return curses.A_REVERSE | (curses.A_BOLD if bold else 0)
        if color.startswith("cursor:"):
            base_col = color.split(":", 1)[1]
            mapped_color, force_bold = map_color_for_theme(base_col, eff_theme)
            pair_id = self._pair_for(mapped_color)
            attr = (curses.color_pair(pair_id) if pair_id else 0) | curses.A_REVERSE
            if bold or force_bold:
                attr |= curses.A_BOLD
            return attr
        mapped_color, force_bold = map_color_for_theme(color, eff_theme)
        has_256 = bool(self._pairs) and curses.COLORS >= 256
        if dim:
            if has_256:
                theme_dim = theme_dim_color(mapped_color, eff_theme) or theme_dim_color(
                    color, eff_theme
                )
                if theme_dim is not None:
                    pair_id = self._pair_for(theme_dim)
                    return curses.color_pair(pair_id) if pair_id else 0
                if mapped_color in _DIM_256_COLORS:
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

    def _glow_attr(self, shade: str, bold: bool, dim: bool) -> int:
        """Health colors mean the same in every visual theme, so themes don't change them."""
        if self.theme in ("monochrome", "high_contrast") or not self._pairs or curses.COLORS < 256:
            return self._attr(basic_color(shade), bold, dim)
        pair_id = self._pair_for(FAINT[shade] if dim else shade)
        return curses.color_pair(pair_id) | (curses.A_BOLD if bold and not dim else 0)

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
        if color == HEALTH and len(clipped) > 1:
            for dx, ch in enumerate(clipped):
                self.put(x + dx, y, ch, color, bold=bold, dim=dim)
            return
        if color == HEALTH:
            attr = self._glow_attr(GLOW.color_at(x, y), bold, dim)
        else:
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
            return
        self._lift_pointer()
        self._draw_pointer()
        self._stdscr.refresh()

    def _lift_pointer(self) -> None:
        """Put back what the block and its line cover, unless something was drawn there since.

        That waits for the next frame, as ``get_wch`` repaints a changed window by itself.
        """
        covered, self._covered = self._covered, []
        for x, y, drawn, under in covered:
            try:
                if self._stdscr.inch(y, x) == drawn:
                    under.overwrite(self._stdscr)
            except curses.error:
                pass

    def hovered(self) -> tuple[int, int] | None:
        """Return the tile under the mouse, or ``None`` after a key and away from the map."""
        area = self.clicks.map
        if self._pointer is None or area is None or not self.clicks_on:
            return None
        return area.tile_at(*self._pointer)

    def _draw_pointer(self) -> None:
        """Draw a block on the tile that a click would hit, and tell what is there."""
        if self._pointer is None or not self.clicks_on:
            return
        tile = self.hovered()
        self._shape_pointer(over_map=tile is not None)
        if tile is None or self.clicks.typing or self.clicks.aiming:
            return
        self._cover(*self._pointer, TILE_CURSOR)
        if self.clicks.look_row is not None and self.look_at is not None:
            x, y, width = self.clicks.look_row
            self._cover(x, y, self.look_at(tile, width)[:width].ljust(width))

    def _cover(self, x: int, y: int, text: str) -> None:
        try:
            under = curses.newwin(1, len(text), y, x)
            self._stdscr.overwrite(under)
            self.put(x, y, text, "yellow", bold=True)
            self._covered.append((x, y, self._stdscr.inch(y, x), under))
        except curses.error:
            pass

    def _shape_pointer(self, *, over_map: bool) -> None:
        """Thin out the mouse pointer over the block. No code hides it in iTerm2."""
        if over_map != self._thin_pointer:
            self._thin_pointer = over_map
            self._tell_terminal(_POINTER_THIN if over_map else _POINTER_USUAL)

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
                for _ in range(20):
                    try:
                        c = self._stdscr.get_wch()
                    except curses.error:
                        break
                    if not isinstance(c, str):
                        break
                    seq += c
                    if seq == "[<":
                        self._stdscr.timeout(_MOUSE_WAIT_MS)
                    if "@" <= c <= "~":
                        break
                if seq.startswith("[<"):
                    return self._mouse_report(seq)
                return _CSI_SS3_MAP.get(seq)
            try:
                curses.unget_wch(nxt)
            except curses.error:
                pass
            return "ESC"
        finally:
            self._stdscr.timeout(self._timeout_ms)

    def _mouse_report(self, seq: str) -> str | None:
        """Return the key for a report like ``[<0;12;5M``. Releases end with a small m."""
        try:
            button, x, y = (int(part) for part in seq[2:-1].split(";"))
        except ValueError:
            return _NOTHING
        if button & 64:
            return {0: "SCROLL_UP", 1: "SCROLL_DOWN"}.get(button & 3, _NOTHING)
        self._move_pointer(x - 1, y - 1)
        which = button & 3
        if button & 32 or seq[-1] != "M" or which not in (0, 2) or not self.clicks_on:
            return _NOTHING
        self._pointer_news = False
        return self._click(x - 1, y - 1, right=which == 2 or bool(button & 16))

    def _move_pointer(self, x: int, y: int) -> None:
        if self._pointer != (x, y):
            self._pointer, self._pointer_news = (x, y), True

    def _follow_pointer(self) -> str | None:
        """Show where the mouse is now, or return the key that moves the cursor of the map there."""
        if not self._pointer_news:
            return None
        # A fast mouse sends more than can be drawn, so only its last place counts.
        wait, self._timeout_ms = self._timeout_ms, 0
        self._stdscr.timeout(0)
        try:
            while (key := self._read_key()) == _NOTHING:
                pass
        finally:
            self._timeout_ms = wait
            self._stdscr.timeout(wait)
        if key is not None:
            self._queued_keys.appendleft(key)
        self._pointer_news = False
        # A click that came along counts its steps from where the cursor still is.
        if key is None and self._pointer is not None and self.clicks_on:
            row = self.clicks.row_at(*self._pointer)
            if row is not None:
                return f"{HOVER_ROW}:{row}"
        tile = self.hovered()
        if self.clicks.aiming and self.clicks_on:
            return f"{HOVER}:{tile[0]}:{tile[1]}" if tile is not None else None
        self.refresh()
        return HOVER if self.hover_from is not None and (tile,) != self.hover_from else None

    def _click(self, x: int, y: int, *, right: bool) -> str | None:
        """Return the first key that a click stands for, and keep the others for later."""
        self._lift_pointer()  # The line may cover the hint that was clicked.
        try:
            row = self._stdscr.instr(y, 0).decode("utf-8", "replace")
        except curses.error:
            return None
        first, *more = keys_for_click(self, row, x, y, right=right)
        self._queued_keys.extend(more)
        return first

    def _read_key(self) -> str | None:
        """Read one key, returning ``None`` on timeout, resize, or an unmapped function key.

        ``_NOTHING`` stands for news of the mouse that is no key.
        """
        try:
            ch = self._stdscr.get_wch()
        except curses.error:
            return None
        if ch not in ("\x1b", curses.KEY_MOUSE, curses.KEY_RESIZE):
            self._pointer = None
        if isinstance(ch, int):
            if ch == curses.KEY_RESIZE:
                self.refresh()
                return None
            if ch == curses.KEY_MOUSE:
                try:
                    _, x, y, _, bstate = curses.getmouse()
                except curses.error:
                    return None
                if _MOUSE_WHEEL_UP and (bstate & _MOUSE_WHEEL_UP):
                    return "SCROLL_UP"
                if _MOUSE_WHEEL_DOWN and (bstate & _MOUSE_WHEEL_DOWN):
                    return "SCROLL_DOWN"
                self._move_pointer(x, y)
                # Of a quick tap, ncurses only reports the release.
                was_down, self._button_down = self._button_down, False
                if bstate & (_MOUSE_LEFT | _MOUSE_RIGHT):
                    self._button_down = True
                elif was_down or not bstate & (_MOUSE_LEFT_UP | _MOUSE_RIGHT_UP):
                    return _NOTHING
                if not self.clicks_on:
                    return _NOTHING
                left = bstate & (_MOUSE_LEFT | _MOUSE_LEFT_UP)
                return self._click(x, y, right=not left or _held_ctrl(bstate))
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

    def flash_screen(self, color: str = "red", *, duration_ms: int = 140) -> None:
        """Snapshot the current buffer once, display it tinted ``color``, then restore it."""
        if self.is_too_small():
            return
        h, w = self._stdscr.getmaxyx()
        if h <= 0 or w <= 0:
            return
        try:
            saved = curses.newwin(h, w, 0, 0)
            self._stdscr.overwrite(saved)
        except curses.error:
            return
        attr = self._attr(color, bold=False, dim=False)
        try:
            for y in range(h):
                try:
                    self._stdscr.chgat(y, 0, -1, attr)
                except curses.error:
                    pass
            self._stdscr.refresh()
            if duration_ms > 0:
                key = self._poll_raw_key(duration_ms)
                if key is not None:
                    self._queued_keys.append(key)
        finally:
            try:
                saved.overwrite(self._stdscr)
                self._stdscr.refresh()
            except curses.error:
                pass

    def get_key(self) -> str:
        while True:
            if self._queued_keys:
                return self._queued_keys.popleft()
            decoded = self._read_key()
            if decoded == _NOTHING:
                decoded = self._follow_pointer()
            if decoded is not None:
                return decoded

    def _poll_raw_key(self, timeout_ms: int = 0) -> str | None:
        self._timeout_ms = max(0, int(timeout_ms))
        self._stdscr.timeout(self._timeout_ms)
        end = time.monotonic() + self._timeout_ms / 1000
        try:
            while (key := self._read_key()) == _NOTHING:
                key = self._follow_pointer()
                if key is not None:
                    return key
                if self._queued_keys:
                    return self._queued_keys.popleft()
                self._timeout_ms = max(0, round((end - time.monotonic()) * 1000))
                self._stdscr.timeout(self._timeout_ms)
            return key
        finally:
            self._timeout_ms = -1
            self._stdscr.timeout(-1)

    def poll_key(self, timeout_ms: int = 0) -> str | None:
        """Non-blocking/timed key read returning ``None`` on timeout or resize."""
        if self._queued_keys:
            return self._queued_keys.popleft()
        return self._poll_raw_key(timeout_ms)
