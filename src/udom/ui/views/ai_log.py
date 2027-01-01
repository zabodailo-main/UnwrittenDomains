"""The log of AI calls: which jobs ran, and the full text of each request and answer."""

from __future__ import annotations

import re
import textwrap
import time
from collections.abc import Sequence
from functools import partial
from typing import TYPE_CHECKING

from udom.ai.agy_info import model_display_name
from udom.ai.ollama_backend import is_local_model, strip_local_prefix
from udom.config import ROLE_DEFAULTS, role_label
from udom.ui.keymap import menu_key
from udom.ui.mouse import click_row
from udom.ui.views.frame import render_fairy_frame, wait_animated_key
from udom.ui.views.status import format_hint_bar

if TYPE_CHECKING:
    from udom.ai.call_log import Call, CallLog
    from udom.ui.screen import Screen

_WIDTH = 110
_CONTROL = re.compile(r"[\x00-\x09\x0b-\x1f\x7f-\x9f]")
_LIST_HINTS = (
    "[ENTER] full text",
    "[ESC] back",
    "[LEFT/RIGHT] task",
    "[a] all tasks",
    "[UP/DOWN] job",
)
_CALL_HINTS = (
    "[UP/DOWN] scroll",
    "[TAB] answer",
    "[ESC] back",
    "[LEFT/RIGHT] other job",
    "[PGUP/PGDN] page",
)
Line = tuple[str, str]
Catalog = Sequence[tuple[str, str]]


def _model(call: Call, catalog: Catalog) -> str:
    if is_local_model(call.model):
        return f"Local: {strip_local_prefix(call.model).removesuffix(':latest')}"
    return model_display_name(call.model, list(catalog)) if call.model else "?"


def _stopped(call: Call) -> bool:
    return call.error.lower().startswith("cancelled")


def _tokens(call: Call) -> int:
    parts = ("input_tokens", "output_tokens", "thinking_tokens")
    return call.usage.get("total_tokens") or sum(call.usage.get(p, 0) for p in parts)


def _row(call: Call, catalog: Catalog, width: int) -> str:
    when = time.localtime(call.at)
    today = time.localtime()[:3] == when[:3]
    stamp = time.strftime("%H:%M:%S" if today else "%b %d %H:%M", when)
    result = f"{_tokens(call)} tok" if _tokens(call) else "ok"
    if call.error:
        result = "stopped" if _stopped(call) else "FAILED"
    head = f"{stamp:<12} {call.job[:18]:<18}"
    tail = f"{call.seconds:>6.1f}s {result:>10}"
    room = max(1, width - len(head) - len(tail) - 2)
    return f"{head} {_model(call, catalog)[:room]:<{room}} {tail}"


def _wrap(text: str, width: int) -> list[str]:
    lines: list[str] = []
    for raw in _CONTROL.sub("", text.expandtabs(4)).split("\n"):
        indent = " " * min(len(raw) - len(raw.lstrip()), width // 2)
        lines += textwrap.wrap(
            raw.strip(), width, initial_indent=indent, subsequent_indent=indent
        ) or [""]
    return lines


def call_lines(call: Call, catalog: Catalog, width: int) -> tuple[list[Line], int]:
    """Return the full text of ``call`` as colored lines, and where the answer starts."""
    names = (
        ("input_tokens", "in"),
        ("output_tokens", "out"),
        ("thinking_tokens", "thinking"),
        ("cache_read_tokens", "cached"),
    )
    used = ", ".join(f"{call.usage[k]} {what}" for k, what in names if call.usage.get(k))
    when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(call.at))
    lines: list[Line] = [
        (f"{role_label(call.role)}: {call.job} ({call.kind})", "yellow"),
        (f"{when}, {call.seconds:.1f} s, {_model(call, catalog)}", "white"),
        (f"Tokens: {used or 'not reported'}", "white"),
    ]
    if call.error:
        lines += [(line, "red") for line in _wrap(f"No answer: {call.error}", width)]
    lines += [("", "white"), ("REQUEST", "cyan")]
    lines += [(line, "white") for line in _wrap(call.prompt or "(empty)", width)]
    lines.append(("", "white"))
    answer_at = len(lines)
    lines.append(("ANSWER", "cyan"))
    lines += [(line, "white") for line in _wrap(call.answer or "(none)", width)]
    return lines, answer_at


def _render_list(
    screen: Screen,
    calls: Sequence[Call],
    role: str,
    selected: int,
    catalog: Catalog,
    tick: int = 0,
) -> None:
    frame = render_fairy_frame(
        screen, "AI log", tick=tick, footer=format_hint_bar(_LIST_HINTS, screen.width)
    )
    box = frame.centered(_WIDTH)
    failed = sum(bool(c.error) and not _stopped(c) for c in calls)
    count = f"{len(calls)} job{'s' * (len(calls) != 1)}" + (f", {failed} failed" if failed else "")
    head = f"{role_label(role) if role else 'All tasks'}: {count}, newest first"
    screen.put(box.left, box.top, head[: box.width], "yellow", bold=True)
    if not calls:
        text = "No jobs of this task in this game. a shows all tasks." if role else "No jobs yet."
        screen.put(box.left, box.top + 2, text[: box.width], "grey")
        screen.refresh()
        return
    shown = max(1, box.height - 2)
    start = max(0, min(selected - shown // 2, len(calls) - shown))
    for y, idx in enumerate(range(start, min(len(calls), start + shown)), box.top + 2):
        call, chosen = calls[idx], idx == selected
        click_row(screen, box.left, y, box.width, idx - selected)
        color = "yellow" if chosen else "red" if call.error and not _stopped(call) else "white"
        text = f"{'>' if chosen else ' '} {_row(call, catalog, box.width - 2)}"
        screen.put(box.left, y, text[: box.width], color, bold=chosen)
    screen.refresh()


def _show_call(
    screen: Screen, calls: Sequence[Call], selected: int, catalog: Catalog, tick: int
) -> tuple[int, int]:
    """Show one call in full. Returns the call shown last, and the tick."""
    offset = answer_at = last = 0
    page = 1
    wrapped: tuple[int, int] | None = None
    lines: list[Line] = []

    def _draw(tick: int) -> None:
        nonlocal offset, page, last, answer_at, lines, wrapped
        frame = render_fairy_frame(
            screen,
            f"AI log {selected + 1}/{len(calls)}",
            tick=tick,
            footer=format_hint_bar(_CALL_HINTS, screen.width),
        )
        box = frame.centered(_WIDTH)
        if wrapped != (selected, box.width):
            lines, answer_at = call_lines(calls[selected], catalog, box.width)
            wrapped = (selected, box.width)
        page = max(1, box.height - 1)
        last = max(0, len(lines) - page)
        offset = min(offset, last)
        for y, (text, color) in enumerate(lines[offset : offset + page], box.top):
            screen.put(box.left, y, text[: box.width], color, bold=color in ("yellow", "cyan"))
        if last:
            where = f"Lines {offset + 1}-{min(len(lines), offset + page)} of {len(lines)}"
            screen.put(box.left, box.top + page, where[: box.width], "grey")
        screen.refresh()

    while True:
        key, tick = wait_animated_key(screen, _draw, start_tick=tick)
        key = menu_key(key)
        if key in ("ESC", "q", "ENTER"):
            return selected, tick
        if key in ("LEFT", "RIGHT"):
            selected = max(0, min(len(calls) - 1, selected + (1 if key == "RIGHT" else -1)))
            offset = 0
        elif key in ("TAB", "\t"):
            target = min(answer_at, last)
            offset = 0 if offset >= target else target
        else:
            steps = {
                "UP": -1,
                "DOWN": 1,
                "SCROLL_UP": -3,
                "SCROLL_DOWN": 3,
                "PGUP": -page,
                "PGDN": page,
                " ": page,
            }
            offset = max(0, min(last, offset + steps.get(key, 0)))


def run_ai_log(
    screen: Screen, log: CallLog, *, role: str = "", models_catalog: Catalog = ()
) -> None:
    """List the calls of ``role``, or of all tasks, until the player goes back."""
    everything = log.read()
    roles = ["", *ROLE_DEFAULTS]
    steps = {"UP": -1, "SCROLL_UP": -1, "DOWN": 1, "SCROLL_DOWN": 1, "PGUP": -10, "PGDN": 10}
    selected = tick = 0
    while True:
        calls = [c for c in everything if role in ("", c.role)]
        draw = partial(_render_list, screen, calls, role, selected, models_catalog)
        key, tick = wait_animated_key(screen, draw, start_tick=tick)
        key = menu_key(key)
        if key in ("ESC", "q", "i"):
            return
        if key in ("LEFT", "RIGHT"):
            role = roles[(roles.index(role) + (1 if key == "RIGHT" else -1)) % len(roles)]
            selected = 0
        elif key == "a":
            role, selected = "", 0
        elif key == "ENTER" and calls:
            selected, tick = _show_call(screen, calls, selected, models_catalog, tick)
        elif calls:
            selected = max(0, min(len(calls) - 1, selected + steps.get(key, 0)))
