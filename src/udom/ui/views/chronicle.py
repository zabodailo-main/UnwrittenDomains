"""Chronicle event log view inside an animated fairy frame."""

from __future__ import annotations

from typing import TYPE_CHECKING

from udom.ui.screen import Screen
from udom.ui.views.frame import render_fairy_frame
from udom.ui.views.status import format_hint_bar

if TYPE_CHECKING:
    from udom.engine.game import GameState


def render_chronicle(
    screen: Screen,
    state: GameState,
    offset: int = 0,
    *,
    tick: int = 0,
) -> None:
    """Render the player's chronicle entries inside an animated fairy frame."""
    footer = format_hint_bar(("[j/k/UP/DN] scroll", "[ESC/ENTER/q/C] close"), screen.width)
    box = render_fairy_frame(
        screen,
        "Chronicle",
        tick=tick,
        motif="tome",
        accent="yellow",
        show_crest=(screen.height >= 30),
        footer=footer,
    )
    events = list(reversed(state.chronicle))
    if not events:
        screen.put(box.left, box.top, "(Nothing has been written yet.)", "grey")
    else:
        for idx, ev in enumerate(events[offset : offset + box.height]):
            line = f"T{ev.get('turn', 0):>5} [{ev.get('type', '?'):>10}] {ev.get('summary', '')}"
            screen.put(box.left, box.top + idx, line[: box.width], "white")
    screen.refresh()
