"""Death screen with cause, turn count, and chronicle highlights."""

from __future__ import annotations

from typing import TYPE_CHECKING

from udom.story.chronicle import top_highlights
from udom.ui.screen import Screen

if TYPE_CHECKING:
    from udom.engine.game import GameState


def render_death(screen: Screen, state: GameState, money: str = "Gold") -> None:
    """Render the permadeath summary screen."""
    screen.clear()
    player = state.entities.get(state.player_id)
    name = player.name if player is not None else "Wanderer"
    lvl = int(player.stats.get("level", 1)) if player is not None else 1
    gold = int(player.stats.get("gold", 0)) if player is not None else 0

    screen.put(2, 1, "=== HERE LIES AN UNWRITTEN LEGEND ===", "red", bold=True)
    screen.put(
        2, 3, f"Name:  {name} ({state.player_race} {state.player_class})", "white", bold=True
    )
    screen.put(2, 4, f"Cause: {state.cause_of_death or 'Unknown peril'}", "red")
    screen.put(2, 5, f"Turns: {state.turn}   Level: {lvl}   {money}: {gold}", "cyan")
    screen.put(2, 6, f"World: {state.world_name} (seed {state.seed})", "grey")

    screen.put(2, 8, "Deeds remembered:", "yellow", bold=True)
    top_events = top_highlights(state.chronicle, limit=max(1, screen.height - 12))
    max_rows = max(1, screen.height - 12)
    if not top_events:
        screen.put(4, 10, "(A brief tale, soon forgotten.)", "grey")
    else:
        for idx, ev in enumerate(top_events[:max_rows]):
            line = f"- T{ev.get('turn', 0)}: {ev.get('summary', '')}"
            screen.put(4, 10 + idx, line[: screen.width - 6], "white")

    screen.put(
        2, screen.height - 2, "This run has passed into the graveyard. Press any key.", "cyan"
    )
    screen.refresh()
