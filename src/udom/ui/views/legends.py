"""Hall of Legends view and CLI formatter."""

from __future__ import annotations

from collections.abc import Sequence

from udom.legacy.legends import LegendEntry
from udom.ui.screen import Screen
from udom.ui.views.frame import render_fairy_frame
from udom.ui.views.status import format_hint_bar


def render_legends(
    screen: Screen,
    legends: Sequence[LegendEntry],
    offset: int = 0,
    *,
    tick: int = 0,
) -> None:
    """Render scrollable Hall of Legends screen inside an animated fairy frame."""
    footer = format_hint_bar(
        ("[ESC/ENTER/q/L] close",)
        if not legends
        else ("[j/k/UP/DN] scroll", "[ESC/ENTER/q/L] close"),
        screen.width,
    )
    box = render_fairy_frame(
        screen,
        "Hall of Legends",
        tick=tick,
        motif="stars",
        accent="cyan",
        show_crest=(screen.height >= 28),
        footer=footer,
    )
    if not legends:
        screen.put(box.left, box.top, "No fallen heroes recorded yet.", "grey")
        screen.refresh()
        return

    max_rows = max(1, box.height // 2)
    start = max(0, min(offset, max(0, len(legends) - 1)))
    visible = legends[start : start + max_rows]
    row = box.top
    for idx, entry in enumerate(visible, start=start + 1):
        header = (
            f"{idx}. {entry.player_name} ({entry.player_race} {entry.player_class}) "
            f"— {entry.world_name}, {entry.turn} turns"
        )
        screen.put(box.left, row, header[: box.width], "white", bold=True)
        detail = f"   Slain by: {entry.cause_of_death}"
        if entry.highlights:
            detail += f" | {entry.highlights[0]}"
        screen.put(box.left, row + 1, detail[: box.width], "grey")
        row += 2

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
