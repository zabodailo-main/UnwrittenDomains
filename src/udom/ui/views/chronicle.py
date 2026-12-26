"""Chronicle event log view."""

from __future__ import annotations

from typing import TYPE_CHECKING

from udom.ui.screen import Screen

if TYPE_CHECKING:
    from udom.engine.game import GameState


def render_chronicle(screen: Screen, state: GameState, offset: int = 0) -> None:
    """Render the player's chronicle entries."""
    screen.clear()
    screen.put(0, 0, "=== Chronicle ===", "yellow", bold=True)
    events = list(reversed(state.chronicle))
    if not events:
        screen.put(2, 2, "(Nothing has been written yet.)", "grey")
    else:
        max_rows = max(1, screen.height - 4)
        for idx, ev in enumerate(events[offset : offset + max_rows]):
            line = f"T{ev.get('turn', 0):>5} [{ev.get('type', '?'):>10}] {ev.get('summary', '')}"
            screen.put(1, 2 + idx, line[: screen.width - 2], "white")
    screen.put(0, screen.height - 1, "[j/k] scroll  [ESC] close", "cyan")
    screen.refresh()
