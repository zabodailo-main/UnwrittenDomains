"""Interactive Game Master ('agy' session) chat view with status bar & God Mode."""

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
from udom.rules.client import RulesInterface
from udom.ui.screen import Screen

if TYPE_CHECKING:
    from udom.engine.game import GameState

_SPINNER = "|/-\\"


def _wrap_history(
    state: GameState,
    width: int,
) -> list[tuple[str, str, bool]]:
    out: list[tuple[str, str, bool]] = []
    wrap_w = max(20, width - 4)
    if not state.gm_chat_history:
        intro = [
            ("Welcome to the Game Master session for this world.", "yellow", True),
            ("Ask any UI, control, mechanics, or world-lore question.", "white", False),
            ("Try /comment (screen note), /context (tokens), /lore, or /god on.", "cyan", False),
        ]
        return intro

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
            wrapped = textwrap.wrap(para, width=max(10, wrap_w - len(prefix))) or [""]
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
) -> int:
    """Render the GM session chat panel and ``agy``-style context/token status bar."""
    screen.clear()
    mode_badge = "[GOD MODE]" if state.god_mode else "[GAMER MODE]"
    mode_color = "magenta" if state.god_mode else "cyan"
    conv_short = state.gm_conversation_id[:8] if state.gm_conversation_id else "new"
    title = f"=== Game Master Session ({conv_short}) ==="
    screen.put(1, 0, title[: max(10, screen.width - len(mode_badge) - 3)], "yellow", bold=True)
    if screen.width > len(mode_badge) + 2:
        screen.put(screen.width - len(mode_badge) - 1, 0, mode_badge, mode_color, bold=True)

    est_ctx = (
        context_tokens
        if context_tokens is not None
        else estimate_context_tokens(pack_chat_context(state, rules, god_mode=state.god_mode))
    )
    bar = format_session_status_bar(
        state,
        budget,
        model=model,
        context_tokens=est_ctx,
    )
    screen.put(0, 1, bar[: screen.width], "green" if not state.offline_mode else "grey")

    lines = _wrap_history(state, screen.width)
    body_top = 2
    body_h = max(1, screen.height - 5)
    max_scroll = max(0, len(lines) - body_h)
    scroll = max(0, min(scroll_offset, max_scroll))
    end = len(lines) - scroll
    start = max(0, end - body_h)
    for i, (txt, col, bld) in enumerate(lines[start:end]):
        screen.put(1, body_top + i, txt[: screen.width - 2], col, bold=bld)

    # Divider + input row + footer.
    div_y = max(body_top + 1, screen.height - 3)
    screen.put(0, div_y, "-" * screen.width, "grey", dim=True)
    if thinking:
        spin = _SPINNER[spinner_idx % len(_SPINNER)]
        screen.put(1, div_y + 1, f"{spin} GM is thinking... [ESC to cancel]", "yellow", bold=True)
    else:
        shown = input_buf[-(max(10, screen.width - 5)) :]
        screen.put(1, div_y + 1, f"> {shown}_", "white", bold=True)
    footer = "[ENTER] send  [UP/DN] scroll  [/help /comment /context /god]  [ESC] close"
    screen.put(0, screen.height - 1, footer[: screen.width], "cyan")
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
) -> None:
    if provider is None or state.offline_mode or text.strip().startswith("/"):
        if not text.strip().lower() == "/comment":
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
) -> None:
    """Run the interactive GM chat session overlay until ``ESC`` on empty input."""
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
