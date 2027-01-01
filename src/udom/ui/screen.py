"""Screen protocol and in-memory BufferScreen for headless UI tests."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from udom.ui.health_glow import GLOW, HEALTH
from udom.ui.mouse import Clicks

if TYPE_CHECKING:
    from udom.ui.quest_marker import QuestMarker


@dataclass
class Cell:
    ch: str = " "
    color: str = "white"
    bold: bool = False
    dim: bool = False


class Screen(Protocol):
    """Minimal terminal abstraction implemented by ``CursesScreen`` and ``BufferScreen``."""

    quest_marker: QuestMarker | None  # Set by the map, for its animation.
    clicks: Clicks  # What can be clicked in this frame.
    clicks_on: bool
    look_at: Callable[[tuple[int, int], int], str] | None  # Tells of a tile, within a width.
    # With the tile under the mouse in it, the key ``HOVER`` comes when the mouse leaves that.
    hover_from: tuple[tuple[int, int] | None] | None

    @property
    def width(self) -> int: ...
    @property
    def height(self) -> int: ...
    def clear(self) -> None: ...
    def put(
        self,
        x: int,
        y: int,
        text: str,
        color: str = "white",
        *,
        bold: bool = False,
        dim: bool = False,
    ) -> None: ...
    def refresh(self) -> None: ...
    def hovered(self) -> tuple[int, int] | None: ...
    def get_key(self) -> str: ...


# Fills the tile that is looked at, so the system's mouse pointer can't hide it.
TILE_CURSOR = "█"


class BufferScreen:
    """In-memory text screen with scripted key queue for snapshot and flow tests."""

    supports_animation: bool = False
    quest_marker: QuestMarker | None = None
    clicks_on: bool = True
    look_at: Callable[[tuple[int, int], int], str] | None = None
    hover_from: tuple[tuple[int, int] | None] | None = None
    pointer_tile: tuple[int, int] | None = None

    def __init__(self, width: int = 80, height: int = 25, keys: list[str] | None = None) -> None:
        self._width = width
        self._height = height
        self._cells: list[list[Cell]] = [[Cell() for _ in range(width)] for _ in range(height)]
        self._keys: deque[str] = deque(keys or ())
        self.refresh_count = 0
        self.clicks = Clicks()
        self.flashes: list[tuple[str, str]] = []

    @property
    def width(self) -> int:
        return self._width

    @property
    def height(self) -> int:
        return self._height

    def push_keys(self, *keys: str) -> None:
        self._keys.extend(keys)

    def clear(self) -> None:
        self.clicks = Clicks()
        for row in self._cells:
            for cell in row:
                cell.ch = " "
                cell.color = "white"
                cell.bold = False
                cell.dim = False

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
        if not (0 <= y < self._height):
            return
        for offset, ch in enumerate(text):
            tx = x + offset
            if tx < 0:
                continue
            if tx >= self._width:
                break
            cell = self._cells[y][tx]
            cell.ch = ch
            cell.color = GLOW.color_at(tx, y, soft=False) if color == HEALTH else color
            cell.bold = bold
            cell.dim = dim

    def refresh(self) -> None:
        self.refresh_count += 1

    def hovered(self) -> tuple[int, int] | None:
        return self.pointer_tile

    def close(self) -> None:
        pass

    def flash_screen(self, color: str = "red", *, duration_ms: int = 140) -> None:
        """Record a snapshot flash without sleeping in headless tests."""
        _ = duration_ms
        self.flashes.append((color, self.render_text()))

    def get_key(self) -> str:
        if not self._keys:
            raise EOFError("BufferScreen key queue exhausted")
        return self._keys.popleft()

    def poll_key(self, timeout_ms: int = 0) -> str | None:
        """Return next queued key if available, else ``None``."""
        _ = timeout_ms
        if not self._keys:
            return None
        return self._keys.popleft()

    def row_text(self, y: int) -> str:
        """Return text content of row ``y``."""
        return "".join(cell.ch for cell in self._cells[y])

    def render_text(self) -> str:
        """Return full screen contents joined by newlines."""
        return "\n".join(self.row_text(y) for y in range(self._height))
