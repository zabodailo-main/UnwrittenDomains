"""Hall of Legends view and CLI formatter."""

from __future__ import annotations

from collections.abc import Sequence

from udom.legacy.legends import LegendEntry
from udom.ui.screen import Screen


def render_legends(
    screen: Screen,
    legends: Sequence[LegendEntry],
    offset: int = 0,
) -> None:
    """Render scrollable Hall of Legends screen."""
    screen.clear()
    screen.put(2, 0, "=== Hall of Legends ===", "yellow", bold=True)
    if not legends:
        screen.put(2, 2, "No fallen heroes recorded yet.", "grey")
        screen.put(0, screen.height - 1, "[ESC/L] close", "cyan")
        screen.refresh()
        return

    max_rows = max(1, (screen.height - 4) // 2)
    start = max(0, min(offset, max(0, len(legends) - 1)))
    visible = legends[start : start + max_rows]
    row = 2
    for idx, entry in enumerate(visible, start=start + 1):
        header = (
            f"{idx}. {entry.player_name} ({entry.player_race} {entry.player_class}) "
            f"— {entry.world_name}, {entry.turn} turns"
        )
        screen.put(2, row, header[: screen.width - 4], "white", bold=True)
        detail = f"   Slain by: {entry.cause_of_death}"
        if entry.highlights:
            detail += f" | {entry.highlights[0]}"
        screen.put(2, row + 1, detail[: screen.width - 4], "grey")
        row += 2

    screen.put(0, screen.height - 1, "[j/k] scroll  [ESC/L] close", "cyan")
    screen.refresh()


def format_legends_text(legends: Sequence[LegendEntry]) -> str:
    """Format fallen hero entries as plain text for ``udom --legends``."""
    if not legends:
        return "Hall of Legends is empty — no fallen heroes recorded yet."
    lines = ["=== Hall of Legends ==="]
    for idx, entry in enumerate(legends, start=1):
        lines.append(
            f"{idx}. {entry.player_name} ({entry.player_race} {entry.player_class}) "
            f"— {entry.world_name}, {entry.turn} turns | {entry.cause_of_death}"
        )
        if entry.highlights:
            lines.append(f"   Highlight: {entry.highlights[0]}")
    return "\n".join(lines)
