"""Death screen with animated candlelit grave frame, cause, turn count, and highlights."""

from __future__ import annotations

from typing import TYPE_CHECKING

from udom.story.chronicle import top_highlights
from udom.ui.screen import Screen
from udom.ui.views.frame import render_fairy_frame

if TYPE_CHECKING:
    from udom.engine.game import GameState


def render_death(
    screen: Screen,
    state: GameState,
    money: str = "Gold",
    *,
    tick: int = 0,
) -> None:
    """Render the permadeath summary screen inside an animated fairy frame."""
    box = render_fairy_frame(
        screen,
        "HERE LIES AN UNWRITTEN LEGEND",
        tick=tick,
        motif="grave",
        accent="red",
        show_crest=(screen.height >= 25),
        footer="This run has passed into the graveyard. Press any key.",
    )
    player = state.entities.get(state.player_id)
    name = player.name if player is not None else "Wanderer"
    lvl = int(player.stats.get("level", 1)) if player is not None else 1
    gold = int(player.stats.get("gold", 0)) if player is not None else 0

    y = box.top
    screen.put(
        box.left,
        y,
        f"Name:  {name} ({state.player_race} {state.player_class})"[: box.width],
        "white",
        bold=True,
    )
    screen.put(
        box.left,
        y + 1,
        f"Cause: {state.cause_of_death or 'Unknown peril'}"[: box.width],
        "red",
    )
    screen.put(
        box.left,
        y + 2,
        f"Turns: {state.turn}   Level: {lvl}   {money}: {gold}"[: box.width],
        "cyan",
    )
    screen.put(
        box.left,
        y + 3,
        f"World: {state.world_name} (seed {state.seed})"[: box.width],
        "grey",
    )

    deeds_y = y + 5
    screen.put(box.left, deeds_y, "Deeds remembered:", "yellow", bold=True)
    max_rows = max(1, box.height - 7)
    top_events = top_highlights(state.chronicle, limit=max_rows)
    if not top_events:
        screen.put(box.left + 2, deeds_y + 1, "(A brief tale, soon forgotten.)", "grey")
    else:
        for idx, ev in enumerate(top_events[:max_rows]):
            line = f". T{ev.get('turn', 0)}: {ev.get('summary', '')}"
            screen.put(box.left + 2, deeds_y + 1 + idx, line[: max(1, box.width - 2)], "white")

    screen.refresh()
