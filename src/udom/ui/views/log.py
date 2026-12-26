"""Message log bar with ADOM-style ``--more--`` overflow paging."""

from __future__ import annotations

from typing import TYPE_CHECKING

from udom.ui.screen import Screen

if TYPE_CHECKING:
    from udom.engine.game import GameState


def render_message_bar(
    screen: Screen,
    state: GameState,
    *,
    override_text: str | None = None,
) -> bool:
    """Render top message row. Returns ``True`` if ``--more--`` paging is needed."""
    max_w = max(10, screen.width)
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
