"""Full-screen story text, such as the hero's backstory."""

from __future__ import annotations

import textwrap

from udom.ui.screen import Screen


def show_story(screen: Screen, title: str, text: str) -> None:
    """Show ``text`` wrapped to the screen, one page per key press."""
    width = max(20, min(100, screen.width - 4))
    lines = [ln for para in text.splitlines() for ln in textwrap.wrap(para, width) or [""]]
    per_page = max(1, screen.height - 6)
    pages = [lines[i : i + per_page] for i in range(0, len(lines), per_page)] or [[]]
    for number, page in enumerate(pages, 1):
        last = number == len(pages)
        screen.clear()
        screen.put(2, 1, f"=== {title} ===", "yellow", bold=True)
        for row, line in enumerate(page):
            screen.put(2, 3 + row, line, "white")
        hint = "Press any key to begin." if last else f"[any key] next page ({number}/{len(pages)})"
        screen.put(2, screen.height - 2, hint, "cyan")
        screen.refresh()
        screen.get_key()
