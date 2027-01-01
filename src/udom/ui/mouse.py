"""Turns a click into the key that does the same, so that no screen has to know the mouse.

Every frame notes what can be clicked in ``Screen.clicks``: the map, the chat, and the rows of
lists. Anything else is read from the screen: ``[b] bag`` presses b, and ``a) Human`` presses a.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from udom.ui.screen import Screen

CLICK = "CLICK"  # A click on nothing. Screens that wait for any key take it.
CHAT_CLICK = "CLICK_CHAT"
HOVER = "HOVER"
HOVER_ROW = "HOVER_ROW"

# Chat texts can quote keys, so beside the map only the last row and these hints count.
_MAP_HINTS = frozenset({"[x] look", "[J] all", "[b] pack"})
_HINT_RE = re.compile(r"\[([^\[\] ]{1,14})\](?:\s*:| ?[^\s\[\]│|])*")
_ROW_RE = re.compile(r"(?:^|(?<=[\s>*]))([0-9A-Za-z])\) \S")
_ANY_OF_RE = re.compile(r".-.|letters?")
_NAMED = {
    "ENTER": "ENTER",
    "ESC": "ESC",
    "TAB": "\t",
    "SPACE": " ",
    "UP": "UP",
    "DOWN": "DOWN",
    "DN": "DOWN",
    "LEFT": "LEFT",
    "RIGHT": "RIGHT",
    "PGUP": "PGUP",
    "PGDN": "PGDN",
}


@dataclass(frozen=True, slots=True)
class MapArea:
    """Where the map stands on the screen, and which of its tiles is at its top left."""

    left: int
    top: int
    width: int
    height: int
    cam_x: int
    cam_y: int

    def tile_at(self, x: int, y: int) -> tuple[int, int] | None:
        if 0 <= x - self.left < self.width and 0 <= y - self.top < self.height:
            return self.cam_x + x - self.left, self.cam_y + y - self.top
        return None


@dataclass(slots=True)
class Clicks:
    """What can be clicked in the current frame."""

    map: MapArea | None = None
    aiming: bool = False  # The map has a cursor, which follows the mouse with ``HOVER:x:y``.
    look_row: tuple[int, int, int] | None = None  # Left, row, width: free to tell what is there.
    chat: tuple[int, int, int, int] | None = None  # Left, top, width, height.
    typing: bool = False  # Letters go into the text of the chat.
    spots: list[tuple[int, int, int, tuple[str, ...]]] = field(default_factory=list)
    # Left, row, width and item of each row whose cursor follows the mouse with ``HOVER_ROW:item``.
    rows: list[tuple[int, int, int, int]] = field(default_factory=list)

    def row_at(self, x: int, y: int) -> int | None:
        """Return the item of the row under the mouse, if the cursor follows the mouse there."""
        for left, top, width, item in self.rows:
            if y == top and left <= x < left + width:
                return item
        return None


def click_row(
    screen: Screen, x: int, y: int, width: int, steps: int, *, across: bool = False
) -> None:
    """Let a click on a row move the cursor there, ``steps`` further, or choose the row with it.

    With ``across``, the choices stand side by side, and the one with the cursor does nothing.
    """
    ahead, back = ("RIGHT", "LEFT") if across else ("DOWN", "UP")
    keys = (ahead if steps > 0 else back,) * abs(steps) or (CLICK if across else "ENTER",)
    screen.clicks.spots.append((x, y, width, keys))


def keys_for_click(screen: Screen, row: str, x: int, y: int, *, right: bool) -> list[str]:
    """Return the keys that a click stands for. ``row`` is the text of the row ``y``.

    On the map that is ``CLICK:x:y`` or ``RCLICK:x:y`` with the tile.
    """
    clicks = screen.clicks
    tile = clicks.map.tile_at(x, y) if clicks.map is not None else None
    if tile is not None:
        if clicks.typing:
            return ["\t"]
        return [f"{'R' * right}{CLICK}:{tile[0]}:{tile[1]}"]
    if right:
        return [CLICK if clicks.map is not None else "ESC"]
    for left, top, width, keys in clicks.spots:
        if y == top and left <= x < left + width:
            return list(keys)
    beside_map = clicks.map is not None
    key = _hint_key(row, x, only=_MAP_HINTS if beside_map and y < screen.height - 1 else None)
    if key is None and not beside_map and not clicks.typing:
        key = _row_key(row, x)
    if key is not None:
        # The chat would take the letter as text, so it is left first. The draft stays.
        return ["\t", key] if clicks.typing and len(key) == 1 and key != "\t" else [key]
    if clicks.chat is not None and not clicks.typing:
        left, top, width, height = clicks.chat
        if left <= x < left + width and top <= y < top + height:
            return [CHAT_CLICK]
    return [CLICK]


def clicked_tile(key: str) -> tuple[int, int] | None:
    """Return the tile of a click on the map, or ``None`` for any other key."""
    return _tile_of(key, CLICK, f"R{CLICK}")


def hovered_tile(key: str) -> tuple[int, int] | None:
    """Return the tile that the mouse moved to while the map has a cursor."""
    return _tile_of(key, HOVER)


def hovered_row(key: str) -> int | None:
    """Return the item of a list that the mouse moved to."""
    kind, _, item = key.partition(":")
    return int(item) if kind == HOVER_ROW else None


def _tile_of(key: str, *kinds: str) -> tuple[int, int] | None:
    parts = key.split(":")
    if len(parts) == 3 and parts[0] in kinds:
        return int(parts[1]), int(parts[2])
    return None


def _hint_key(row: str, x: int, only: frozenset[str] | None) -> str | None:
    for hint in _HINT_RE.finditer(row):
        if hint.start() <= x < hint.end() and (only is None or hint.group() in only):
            return _key_of(hint.group(1), x - hint.start(1))
    return None


def _key_of(names: str, at: int) -> str | None:
    """Return the key of a hint like ``ENTER/j``: the one under the click, or else the first."""
    if len(names) == 1:
        return names
    found, start, clicked = [], 0, None
    for name in names.split("/"):
        key = name if len(name) == 1 else _NAMED.get(name.upper())
        if key is None and not _ANY_OF_RE.fullmatch(name):
            return None  # Not a key, but something like [2/10].
        if start <= at < start + len(name):
            clicked = key
        found.append(key)
        start += len(name) + 1
    if clicked is not None:
        return clicked
    # Nobody should say yes by clicking on a question.
    return None if {"y", "n"} <= set(found) else next((key for key in found if key), None)


def _row_key(row: str, x: int) -> str | None:
    starts = [m for m in _ROW_RE.finditer(row) if m.start() <= x]
    if not starts:
        return None
    end = re.compile(r"\s*(?:[│|]|$|\s{8})").search(row, starts[-1].end())
    return starts[-1].group(1) if end is None or x < end.start() else None
