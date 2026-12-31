"""The screen shown while the hero sleeps."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from udom.engine.needs import NEEDS, levels
from udom.ui.screen import Screen
from udom.ui.views.frame import render_fairy_frame
from udom.ui.views.status import need_color

if TYPE_CHECKING:
    from udom.engine.game import GameState

_DREAM = ("z", "z Z", "z Z z", "z Z z Z")


def render_sleep(
    screen: Screen, state: GameState, rules_def: dict[str, Any], *, tick: int = 0
) -> None:
    """Draw the sleeping hero with the three meters and life."""
    box = render_fairy_frame(
        screen,
        "Sleeping",
        tick=tick,
        motif="stars",
        accent="blue",
        show_crest=True,
        footer="[any key] get up",
    )
    player = state.player()
    life = str(rules_def.get("life_stat", "hp"))
    cur = float(player.stats.get(life, 0))
    top = max(1.0, float(player.stats.get(f"{life}_max", cur)))
    now = levels(player)
    bars = [(n.label, now[n.id], need_color(n.id, now[n.id])) for n in NEEDS]
    bars.append((life.upper(), 100 * cur / top, "green"))
    width = max(10, min(50, box.width - 14))
    box = box.centered(width + 12, len(bars) + 2)
    screen.put(box.left, box.top, f"{player.name}: {_DREAM[tick % 4]}", "cyan", bold=True)
    for i, (label, value, color) in enumerate(bars):
        y = box.top + 2 + i
        full = round(max(0.0, min(100.0, value)) / 100 * width)
        screen.put(box.left, y, f"{label:<6}{value:>4.0f}%", "white")
        screen.put(box.left + 12, y, "█" * full, color)
        screen.put(box.left + 12 + full, y, "░" * (width - full), "grey", dim=True)
    screen.refresh()
