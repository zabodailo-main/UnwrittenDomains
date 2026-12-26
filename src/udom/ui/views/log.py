"""Message log bar with ADOM-style ``--more--`` overflow paging."""

from __future__ import annotations

import textwrap
from typing import TYPE_CHECKING

from udom.ui.screen import Screen

if TYPE_CHECKING:
    from udom.engine.game import GameState


def render_message_bar(
    screen: Screen,
    state: GameState,
    *,
    override_text: str | None = None,
    max_width: int | None = None,
) -> bool:
    """Render top message row. Returns ``True`` if ``--more--`` paging is needed."""
    max_w = max(10, max_width if max_width is not None else screen.width)
    if override_text is not None:
        screen.put(0, 0, override_text[:max_w], "yellow", bold=True)
        return False

    if not state.unread_messages:
        if state.messages:
            screen.put(0, 0, state.messages[-1].text[:max_w], "grey", dim=True)
        return False

    more_tag = " --more--"
    combined = ""
    consumed = 0
    for msg in state.unread_messages:
        candidate = f"{combined}  {msg}" if combined else msg
        if len(candidate) <= max_w and consumed == len(state.unread_messages) - 1:
            combined = candidate
            consumed += 1
        elif len(candidate) + len(more_tag) <= max_w:
            combined = candidate
            consumed += 1
        else:
            if consumed == 0:
                combined = msg[: max_w - len(more_tag)]
                consumed = 1
            break

    has_more = consumed < len(state.unread_messages)
    if has_more:
        screen.put(0, 0, combined, "white")
        screen.put(len(combined), 0, more_tag, "yellow", bold=True)
        state.unread_messages = state.unread_messages[consumed:]
    else:
        screen.put(0, 0, combined, "white")
        state.unread_messages = []
    return has_more


def render_message_history(
    screen: Screen,
    state: GameState,
    offset: int = 0,
) -> None:
    """Render scrollable replay of ``state.messages`` (newest at top)."""
    screen.clear()
    screen.put(2, 0, "=== Message Log ===", "yellow", bold=True)
    msgs = list(reversed(state.messages))
    if not msgs:
        screen.put(2, 2, "No messages recorded yet.", "grey")
        screen.put(0, screen.height - 1, "[ESC/M] close", "cyan")
        screen.refresh()
        return

    page_size = max(1, screen.height - 4)
    start = max(0, min(offset, max(0, len(msgs) - 1)))
    row = 0
    width = max(20, screen.width - 4)
    for msg in msgs[start:]:
        color = "yellow" if msg.importance in ("high", "important") else "white"
        head = f"[{msg.turn:>5}] "
        wrapped = textwrap.wrap(
            msg.text,
            width=width,
            initial_indent=head,
            subsequent_indent=" " * len(head),
        ) or [head]
        for line in wrapped:
            if row >= page_size:
                break
            screen.put(2, 2 + row, line, color)
            row += 1
        if row >= page_size:
            break
    screen.put(0, screen.height - 1, "[j/k] scroll  [ESC/M] close", "cyan")
    screen.refresh()
