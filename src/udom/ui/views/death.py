"""Death screen with animated candlelit grave frame, cause, turn count, and highlights."""

from __future__ import annotations

import textwrap
from typing import TYPE_CHECKING

from udom.story.chronicle import top_highlights
from udom.ui.screen import Screen
from udom.ui.views.frame import render_fairy_frame

if TYPE_CHECKING:
    from udom.engine.game import GameState
    from udom.story.epilogue import Epilogue

_TEXT_WIDTH = 76


def render_death(
    screen: Screen,
    state: GameState,
    money: str = "Gold",
    *,
    tick: int = 0,
    epilogue: Epilogue | None = None,
) -> None:
    """Render the summary of the run, and the narrator's closing words once they are there."""
    box = render_fairy_frame(
        screen,
        "HERE LIES AN UNWRITTEN LEGEND",
        tick=tick,
        motif="grave",
        accent="red",
        show_crest=screen.height >= (30 if epilogue is not None and epilogue.text else 25),
        footer="This run has passed into the graveyard. Press any key.",
    )
    player = state.entities.get(state.player_id)
    name = player.name if player is not None else "Wanderer"
    lvl = int(player.stats.get("level", 1)) if player is not None else 1
    gold = int(player.stats.get("gold", 0)) if player is not None else 0

    lines = [
        (f"Name:  {name} ({state.player_race} {state.player_class})", "white", True),
        (f"Cause: {state.cause_of_death or 'Unknown peril'}", "red", False),
        (f"Turns: {state.turn}   Level: {lvl}   {money}: {gold}", "cyan", False),
        (f"World: {state.world_name} (seed {state.seed})", "grey", False),
        ("", "white", False),
        ("Deeds remembered:", "yellow", True),
    ]
    tale: list[tuple[str, str, bool]] = []
    if epilogue is not None and epilogue.text:
        width = min(_TEXT_WIDTH, box.width)
        tale = [("", "white", False), (epilogue.title, "yellow", True)]
        for part in epilogue.text.splitlines():
            tale += [(row, "white", False) for row in textwrap.wrap(part, width)]
    elif epilogue is not None and epilogue.pending:
        dots = "." * (1 + tick % 3)
        tale = [("", "white", False), (f"The narrator writes the end{dots:<3}", "grey", False)]
    # At least two deeds stay. What is too long for a small window ends with the tale.
    events = top_highlights(state.chronicle, limit=max(2, box.height - 7 - len(tale)))
    for ev in events:
        lines.append((f"  . T{ev.get('turn', 0)}: {ev.get('summary', '')}", "white", False))
    if not events:
        lines.append(("  (A brief tale, soon forgotten.)", "grey", False))
    lines += tale

    box = box.centered(max(len(text) for text, _, _ in lines), len(lines))
    for y, (text, color, bold) in enumerate(lines[: box.height], box.top):
        screen.put(box.left, y, text[: box.width], color, bold=bold)
    screen.refresh()
