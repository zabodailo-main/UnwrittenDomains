"""Message log bar with ADOM-style ``--more--`` overflow paging."""

from __future__ import annotations

from typing import TYPE_CHECKING

from udom.ui.deco import get_active_deco
from udom.ui.screen import Screen
from udom.ui.views.console import (
    ALERT_TAGS,
    HARM_TAGS,
    alert_style,
    put_log_text,
    wrap_message,
)
from udom.ui.views.frame import render_fairy_frame
from udom.ui.views.status import format_hint_bar

if TYPE_CHECKING:
    from udom.engine.game import GameState

_HEAD_COLS = 10  # turn number and alert mark before each message
_READABLE_COLS = 110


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
        story = state.story_messages()
        if story:
            screen.put(0, 0, story[-1].text[:max_w], "grey", dim=True)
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
        put_log_text(screen, 0, 0, combined, "white")
        screen.put(len(combined), 0, more_tag, "yellow", bold=True)
        state.unread_messages = state.unread_messages[consumed:]
    else:
        put_log_text(screen, 0, 0, combined, "white")
        state.unread_messages = []
    return has_more


def render_message_history(
    screen: Screen,
    state: GameState,
    offset: int = 0,
    *,
    tick: int = 0,
) -> None:
    """Render scrollable replay of ``state.messages`` inside an animated fairy frame."""
    msgs = list(reversed(state.messages))
    footer = format_hint_bar(
        ("[ESC/ENTER/q/M] close",)
        if not msgs
        else ("[UP/DN] scroll", "[ESC/ENTER/q/M] close"),
        screen.width,
    )
    box = render_fairy_frame(
        screen,
        "Message Log",
        tick=tick,
        motif="lantern",
        accent="yellow",
        show_crest=(screen.height >= 30),
        footer=footer,
    )
    if not msgs:
        text = "No messages recorded yet."
        box = box.centered(len(text))
        screen.put(box.left, box.top, text, "grey")
        screen.refresh()
        return

    longest = _HEAD_COLS + max(len(msg.text) for msg in msgs)
    box = box.centered(min(_READABLE_COLS, longest))
    page_size = box.height
    start = max(0, min(offset, max(0, len(msgs) - 1)))
    deco = get_active_deco()
    wc = getattr(state, "world_concept", None)
    row = 0
    width = max(20, box.width)
    for i, msg in enumerate(msgs[start:]):
        msg_tag = str(getattr(msg, "tag", "") or "")
        is_alert = msg_tag in ALERT_TAGS
        is_math = msg.importance == "math"
        style = alert_style(msg_tag, deco, wc) if is_alert else None
        if style is not None:
            color = style.text_dim if is_math else style.text_fresh
        else:
            color = "yellow" if msg.importance in ("high", "important") else "white"
            if is_math:
                color = "cyan"
            elif msg.importance == "content":
                color = "grey"
        # ``msgs`` is newest-first, so the preceding chronological entry is at start + i + 1.
        paired_harm_math = False
        if is_math and msg_tag in HARM_TAGS and start + i + 1 < len(msgs):
            prev = msgs[start + i + 1]
            if (
                prev.importance != "math"
                and getattr(prev, "tag", "") in HARM_TAGS
                and prev.turn == msg.turn
            ):
                paired_harm_math = True
        mark = (
            f"{style.static_glyph} "
            if (style is not None and not paired_harm_math)
            else ""
        )
        head = f"[{msg.turn:>5}] {mark}"
        wrapped = wrap_message(msg, width, head, " " * len(head)) or [head]
        for line in wrapped:
            if row >= page_size:
                break
            put_log_text(
                screen, box.left, box.top + row, line[: box.width], color, skip=len(head)
            )
            row += 1
        if row >= page_size:
            break
    screen.refresh()
