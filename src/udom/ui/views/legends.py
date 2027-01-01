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
        ("[ESC/ENTER/q/H] close",)
        if not legends
        else ("[UP/DN] scroll", "[ESC/ENTER/q/H] close"),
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
        text = "No fallen heroes recorded yet."
        box = box.centered(len(text))
        screen.put(box.left, box.top, text, "grey")
        screen.refresh()
        return

    rows: list[tuple[str, str]] = []
    for idx, entry in enumerate(legends, start=1):
        header = (
            f"{idx}. {entry.player_name} ({entry.player_race} {entry.player_class}) "
            f"— {entry.world_name}, {entry.turn} turns"
        )
        detail = "   WON THE GAME" if entry.won else f"   Slain by: {entry.cause_of_death}"
        if entry.highlights:
            detail += f" | {entry.highlights[0]}"
        rows.append((header, detail))
    box = box.centered(max(len(text) for row in rows for text in row))
    max_rows = max(1, box.height // 2)
    start = max(0, min(offset, len(rows) - 1))
    for i, (header, detail) in enumerate(rows[start : start + max_rows]):
        y = box.top + 2 * i
        screen.put(box.left, y, header[: box.width], "white", bold=True)
        screen.put(box.left, y + 1, detail[: box.width], "grey")

    screen.refresh()


def format_legends_text(legends: Sequence[LegendEntry]) -> str:
    """Format fallen hero entries as plain text for ``udom --legends``."""
    if not legends:
        return "Hall of Legends is empty — no fallen heroes recorded yet."
    lines = ["=== Hall of Legends ==="]
    for idx, entry in enumerate(legends, start=1):
        lines.append(
            f"{idx}. {entry.player_name} ({entry.player_race} {entry.player_class}) "
            f"— {entry.world_name}, {entry.turn} turns | "
            + ("WON THE GAME" if entry.won else entry.cause_of_death)
        )
        if entry.highlights:
            lines.append(f"   Highlight: {entry.highlights[0]}")
    return "\n".join(lines)
