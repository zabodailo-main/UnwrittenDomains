"""Docked split-pane Game Master ('agy' session) chat keeping the map visible."""

from __future__ import annotations

import textwrap
import threading
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from udom.ai.budget import BudgetManager
from udom.ai.provider import AIProvider
from udom.gm.chat import (
    estimate_context_tokens,
    format_session_status_bar,
    pack_chat_context,
    send_chat_message,
)
from udom.gm.narrator import render_commentary_strip
from udom.rules.client import RulesInterface
from udom.ui.screen import Screen
from udom.ui.views.log import render_message_bar
from udom.ui.views.map import render_map
from udom.ui.views.status import render_status

if TYPE_CHECKING:
    from udom.engine.game import GameState

_SPINNER = "|/-\\"


def compute_chat_layout(
    screen_w: int,
    screen_h: int,
) -> tuple[str, tuple[int, int, int, int], tuple[int, int, int, int]]:
    """Compute ``(mode, map_rect, chat_rect)`` where rects are ``(x, y, w, h)``."""
    if screen_w >= 106:
        map_w = max(56, int(screen_w * 0.58))
        chat_w = max(24, screen_w - map_w - 1)
        return "side", (0, 0, map_w, screen_h), (map_w + 1, 0, chat_w, screen_h)
    map_h = max(8, screen_h // 2 - 1)
    chat_top = map_h + 2
    chat_h = max(6, screen_h - chat_top)
    return "bottom", (0, 0, screen_w, map_h + 1), (0, chat_top, screen_w, chat_h)


def _wrap_history(
    state: GameState,
    width: int,
) -> list[tuple[str, str, bool]]:
    out: list[tuple[str, str, bool]] = []
    wrap_w = max(16, width - 2)
    if not state.gm_chat_history:
        return [
            ("GM Session ready. Ask UI/lore or /god on.", "yellow", True),
            ("Try: /comment, /context, /lore, /help", "cyan", False),
        ]

    for msg in state.gm_chat_history:
        role = str(msg.get("role", "gm"))
        kind = str(msg.get("kind", "chat"))
        raw = str(msg.get("text", ""))
        if role == "user":
            prefix, color, bold = "You: ", "cyan", True
        elif kind == "god":
            prefix, color, bold = "[God] ", "magenta", True
        elif kind == "lore":
            prefix, color, bold = "[Lore] ", "green", False
        elif kind == "system":
            prefix, color, bold = "[Sys] ", "yellow", False
        else:
            prefix, color, bold = "GM: ", "white", False
        first = True
        for para in raw.splitlines() or [""]:
            wrapped = textwrap.wrap(para, width=max(8, wrap_w - len(prefix))) or [""]
            for line in wrapped:
                lead = prefix if first else " " * len(prefix)
                out.append((f"{lead}{line}", color, bold and first))
                first = False
    return out


def render_gm_chat(
    screen: Screen,
    state: GameState,
    rules: RulesInterface,
    *,
    input_buf: str = "",
    scroll_offset: int = 0,
    budget: BudgetManager | None = None,
    model: str = "offline",
    thinking: bool = False,
    spinner_idx: int = 0,
    context_tokens: int | None = None,
    glyph_mode: str = "ascii",
    theme: str = "default",
) -> int:
    """Render the live map AND the docked GM session chat panel in the same frame."""
    rdef = rules.define()
    screen.clear()
    mode, (mx, my, mw, mh), (cx, cy, cw, ch) = compute_chat_layout(screen.width, screen.height)

    # Left/Top pane: live game map (+ message bar, and status/commentary in side mode).
    render_message_bar(screen, state, max_width=mw)
    if mode == "side":
        use_framed = mh >= 16
        strip_rows = 4 if use_framed else 2
        map_view_h = max(1, mh - (4 + strip_rows))
        render_map(
            screen,
            state,
            rdef,
            top=my + 1,
            left=mx,
            view_height=map_view_h,
            view_width=mw,
            glyph_mode=glyph_mode,
            theme=theme,
            reveal_all=state.god_mode,
        )
        render_commentary_strip(
            screen,
            state,
            top=max(my + 1, mh - 3 - strip_rows),
            left=mx,
            width=mw,
            rows=strip_rows,
            framed=use_framed,
            glyph_mode=glyph_mode,
        )
        render_status(screen, state, rdef, max_width=mw)
        # Vertical divider between map and GM chat.
        for row in range(screen.height):
            screen.put(mw, row, "|", "grey", dim=True)
    else:
        map_view_h = max(1, mh - 1)
        render_map(
            screen,
            state,
            rdef,
            top=my + 1,
            left=mx,
            view_height=map_view_h,
            view_width=mw,
            glyph_mode=glyph_mode,
            theme=theme,
            reveal_all=state.god_mode,
        )
        # Horizontal divider between map and GM chat.
        div_y = mh
        tag = " GM CHAT "
        rule = "-" * max(0, (screen.width - len(tag)) // 2)
        screen.put(0, div_y, (rule + tag + "-" * screen.width)[: screen.width], "cyan", dim=True)

    # Right/Bottom pane: docked GM session chat section.
    mode_badge = "[GOD]" if state.god_mode else "[GAMER]"
    mode_color = "magenta" if state.god_mode else "cyan"
    conv_short = state.gm_conversation_id[:6] if state.gm_conversation_id else "new"
    title = f"Game Master ({conv_short})"
    screen.put(cx, cy, title[: max(6, cw - len(mode_badge) - 1)], "yellow", bold=True)
    if cw > len(mode_badge) + 2:
        screen.put(cx + cw - len(mode_badge), cy, mode_badge, mode_color, bold=True)

    est_ctx = (
        context_tokens
        if context_tokens is not None
        else estimate_context_tokens(pack_chat_context(state, rules, god_mode=state.god_mode))
    )
    bar = format_session_status_bar(state, budget, model=model, context_tokens=est_ctx)
    screen.put(cx, cy + 1, bar.strip()[:cw], "green" if not state.offline_mode else "grey")

    lines = _wrap_history(state, cw)
    body_top = cy + 2
    body_h = max(1, ch - 4)
    max_scroll = max(0, len(lines) - body_h)
    scroll = max(0, min(scroll_offset, max_scroll))
    end = len(lines) - scroll
    start = max(0, end - body_h)
    for i, (txt, col, bld) in enumerate(lines[start:end]):
        screen.put(cx, body_top + i, txt[:cw], col, bold=bld)

    input_y = cy + ch - 2
    if thinking:
        spin = _SPINNER[spinner_idx % len(_SPINNER)]
        screen.put(cx, input_y, f"{spin} GM thinking... [ESC cancel]"[:cw], "yellow", bold=True)
    else:
        shown = input_buf[-(max(6, cw - 4)) :]
        screen.put(cx, input_y, f"> {shown}_"[:cw], "white", bold=True)

    footer = "[ENTER] send [UP/DN] scroll [/god /lore] [ESC] map"
    screen.put(cx, cy + ch - 1, footer[:cw], "cyan")
    screen.refresh()
    return max_scroll


def _send_with_spinner(
    screen: Screen,
    state: GameState,
    text: str,
    rules: RulesInterface,
    *,
    provider: AIProvider | None,
    budget: BudgetManager | None,
    model: str,
    scroll_offset: int,
    on_cancel: Callable[[], None] | None,
    context_tokens: int,
    glyph_mode: str,
    theme: str,
) -> None:
    if provider is None or state.offline_mode or (
        text.strip().startswith("/") and text.strip().lower() != "/comment"
    ):
        send_chat_message(state, text, rules, provider=provider, budget=budget, model=model)
        return

    done_box: dict[str, Any] = {"error": None}

    def _worker() -> None:
        try:
            send_chat_message(state, text, rules, provider=provider, budget=budget, model=model)
        except BaseException as exc:
            done_box["error"] = exc

    thread = threading.Thread(target=_worker, name="udom-gm-chat", daemon=True)
    thread.start()
    poll_fn = getattr(screen, "poll_key", None)
    idx = 0
    while thread.is_alive():
        render_gm_chat(
            screen,
            state,
            rules,
            scroll_offset=scroll_offset,
            budget=budget,
            model=model,
            thinking=True,
            spinner_idx=idx,
            context_tokens=context_tokens,
            glyph_mode=glyph_mode,
            theme=theme,
        )
        idx += 1
        key = poll_fn(120) if callable(poll_fn) else None
        if not callable(poll_fn):
            time.sleep(0.12)
        if key == "ESC" and on_cancel is not None:
            on_cancel()
    thread.join()


def run_gm_chat(
    screen: Screen,
    state: GameState,
    rules: RulesInterface,
    *,
    provider: AIProvider | None = None,
    budget: BudgetManager | None = None,
    model: str = "offline",
    on_cancel: Callable[[], None] | None = None,
    glyph_mode: str = "ascii",
    theme: str = "default",
) -> None:
    """Run the docked GM chat session loop while keeping the live map visible."""
    buf: list[str] = []
    scroll = 0
    est_ctx = estimate_context_tokens(pack_chat_context(state, rules, god_mode=state.god_mode))
    while True:
        max_scroll = render_gm_chat(
            screen,
            state,
            rules,
            input_buf="".join(buf),
            scroll_offset=scroll,
            budget=budget,
            model=model,
            context_tokens=est_ctx,
            glyph_mode=glyph_mode,
            theme=theme,
        )
        key = screen.get_key()
        if key == "ESC":
            if buf:
                buf.clear()
                continue
            return
        if key == "ENTER":
            msg = "".join(buf).strip()
            buf.clear()
            if not msg:
                continue
            _send_with_spinner(
                screen,
                state,
                msg,
                rules,
                provider=provider,
                budget=budget,
                model=model,
                scroll_offset=0,
                on_cancel=on_cancel,
                context_tokens=est_ctx,
                glyph_mode=glyph_mode,
                theme=theme,
            )
            scroll = 0
            est_ctx = estimate_context_tokens(
                pack_chat_context(state, rules, god_mode=state.god_mode)
            )
        elif key in ("BACKSPACE", "BS", "\x7f", "\b"):
            if buf:
                buf.pop()
        elif key in ("UP", "PGUP"):
            step = 5 if key == "PGUP" else 1
            scroll = min(max_scroll, scroll + step)
        elif key in ("DOWN", "PGDN"):
            step = 5 if key == "PGDN" else 1
            scroll = max(0, scroll - step)
        elif len(key) == 1 and key.isprintable() and len(buf) < 200:
            buf.append(key)
