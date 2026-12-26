"""Interactive tile and entity inspection view."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from udom.engine.actions import look_at
from udom.ui.screen import Screen
from udom.ui.views.map import render_map
from udom.ui.views.status import render_status

if TYPE_CHECKING:
    from udom.engine.game import GameState


def render_look(
    screen: Screen,
    state: GameState,
    rules_def: dict[str, Any],
    cursor: tuple[int, int],
) -> str:
    """Render the map with look cursor and display tile summary at row 0."""
    info = look_at(state, cursor[0], cursor[1], rules_def)
    summary = f"Look ({cursor[0]},{cursor[1]}): {info['summary']}  [ESC/ENTER done]"
    screen.clear()
    screen.put(0, 0, summary[: screen.width], "yellow", bold=True)
    render_map(screen, state, rules_def, cursor=cursor)
    render_status(screen, state, rules_def)
    screen.refresh()
    return summary
