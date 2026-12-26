"""Inventory and equipment modal view."""

from __future__ import annotations

from typing import TYPE_CHECKING

from udom.ui.screen import Screen

if TYPE_CHECKING:
    from udom.engine.game import GameState


def render_inventory(
    screen: Screen,
    state: GameState,
    *,
    title: str = "Inventory",
    prompt: str = "[letter] select  [ESC] close",
) -> list[int]:
    """Render inventory items with letter hotkeys. Returns ordered list of item IDs."""
    screen.clear()
    player = state.entities.require(state.player_id)
    screen.put(0, 0, f"=== {title} ===", "yellow", bold=True)

    equipped_by_id = {iid: slot for slot, iid in player.equipment.items()}
    item_ids = list(player.inventory)
    if not item_ids:
        screen.put(2, 2, "(Your pack is empty.)", "grey")
    else:
        max_rows = max(1, screen.height - 4)
        for idx, iid in enumerate(item_ids[:max_rows]):
            item = state.entities.get(iid)
            if item is None:
                continue
            letter = chr(ord("a") + idx) if idx < 26 else str(idx)
            eq_tag = f" [equipped: {equipped_by_id[iid]}]" if iid in equipped_by_id else ""
            screen.put(2, 2 + idx, f"{letter}) {item.glyph} {item.name}{eq_tag}", item.color)

    screen.put(0, screen.height - 1, prompt[: screen.width], "cyan")
    screen.refresh()
    return item_ids
