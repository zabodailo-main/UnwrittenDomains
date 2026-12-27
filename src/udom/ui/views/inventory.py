"""Inventory and equipment modal view."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from udom.engine.items import format_item_stats
from udom.ui.screen import Screen

if TYPE_CHECKING:
    from udom.engine.game import GameState


def render_inventory(
    screen: Screen,
    state: GameState,
    *,
    rules_def: dict[str, Any] | None = None,
    title: str = "Inventory",
    prompt: str = "[letter] select  [ESC] close",
) -> list[int]:
    """Render inventory items with stats and letter hotkeys. Returns ordered item IDs."""
    screen.clear()
    player = state.entities.require(state.player_id)
    screen.put(0, 0, f"=== {title} ===", "yellow", bold=True)

    equipped_by_id = {iid: slot for slot, iid in player.equipment.items()}
    item_ids = list(player.inventory)
    if not item_ids:
        screen.put(2, 2, "(Your pack is empty.)", "grey")
    else:
        max_rows = max(1, screen.height - 4)
        max_w = max(20, screen.width - 3)
        visible_items: list[tuple[int, int, Any]] = []
        for idx, iid in enumerate(item_ids[:max_rows]):
            item = state.entities.get(iid)
            if item is not None:
                visible_items.append((idx, iid, item))
        pad = (
            min(
                22,
                max(
                    len(
                        f"{chr(ord('a') + idx) if idx < 26 else str(idx)}) "
                        f"{item.glyph} {item.name}"
                    )
                    for idx, _, item in visible_items
                ),
            )
            if visible_items
            else 22
        )
        for idx, iid, item in visible_items:
            letter = chr(ord("a") + idx) if idx < 26 else str(idx)
            eq_slot = equipped_by_id.get(iid)
            eq_tag = f" [equipped: {eq_slot}]" if eq_slot else ""
            lead = f"{letter}) {item.glyph} {item.name}"
            full_stats = format_item_stats(
                item, rules_def=rules_def, include_slot=True, include_value=True
            )
            short_stats = format_item_stats(
                item, rules_def=rules_def, include_slot=True, include_value=False
            )
            stats_part = f"  ({full_stats})" if full_stats else ""
            line = f"{lead:<{pad}}{stats_part}{eq_tag}"
            if len(line) > max_w and short_stats:
                stats_part = f"  ({short_stats})"
                line = f"{lead:<{pad}}{stats_part}{eq_tag}"
            if len(line) > max_w and short_stats:
                eq_short = " [eq]" if eq_slot else ""
                line = f"{lead:<{pad}}  ({short_stats}){eq_short}"
            if len(line) > max_w and short_stats:
                eq_short = " [eq]" if eq_slot else ""
                line = f"{lead} ({short_stats}){eq_short}"
            if len(line) > max_w:
                eq_short = " [eq]" if eq_slot else ""
                bare = format_item_stats(
                    item, rules_def=rules_def, include_slot=False, include_value=False
                )
                if bare and len(f"{lead} ({bare}){eq_short}") <= max_w:
                    line = f"{lead} ({bare}){eq_short}"
                else:
                    line = f"{lead}{eq_short}"[:max_w]
            screen.put(2, 2 + idx, line, item.color)

    screen.put(0, screen.height - 1, prompt[: screen.width], "cyan")
    screen.refresh()
    return item_ids
