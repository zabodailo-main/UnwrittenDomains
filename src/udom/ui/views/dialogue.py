"""Dialog screen: a conversation with the portraits of the speaker and the hero."""

from __future__ import annotations

import textwrap
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, NamedTuple

from udom.gm.dialogue import DEFAULT_TOPICS, FAREWELL, DialogueResponse, Line
from udom.ui.art import art_wait, current_frame, poll_key_or_art, render_art
from udom.ui.cursor_glitter import (
    cursor_glitter_frame,
    glitter_frame_index,
    resolve_cursor_glitter,
)
from udom.ui.line_edit import LineEditor, visible_window
from udom.ui.screen import Screen
from udom.ui.views.frame import render_fairy_frame, wait_animated_key
from udom.ui.views.inventory import draw_scrollbar
from udom.ui.views.status import format_hint_bar

if TYPE_CHECKING:
    from udom.engine.entities import Entity
    from udom.engine.game import GameState

Portraits = tuple[dict[str, Any] | None, dict[str, Any] | None]

_MAX_WIDTH = 104
_MAX_TEXT = 68  # Longer lines are hard to read.
_ART_ROWS = (6, 12)
_GAP = 2
_BUBBLE = 4  # Columns that the sides of a speech bubble take.
_INPUT_WIDTH = 40
_MAX_CHOICES = 6
_POLL_MS = 120
_NPC_COLOR, _HERO_COLOR = "green", "cyan"
_NPC_ICON = (
    "    .---.    ",
    "   / o o \\   ",
    "   \\  =  /   ",
    "  .-'---'-.  ",
    " /  |   |  \\ ",
    " |__|___|__| ",
)
_HERO_ICON = (
    "    _/^\\_    ",
    "   |-- --|   ",
    "   \\  -  /   ",
    "  /=\\___/=\\  ",
    " | \\  +  / | ",
    " |__\\___/__| ",
)


class Span(NamedTuple):
    """A piece of text at column ``x`` of the conversation."""

    x: int
    text: str
    color: str
    bold: bool = False
    dim: bool = False


Row = list[Span]


@dataclass
class Talk:
    """What the dialog screen shows."""

    npc_name: str
    hero_name: str
    lines: list[Line] = field(default_factory=list)
    topics: list[str] = field(default_factory=lambda: list(DEFAULT_TOPICS))
    choice: int = 0
    scroll: int = 0  # Rows above the end.
    thinking: bool = False
    over: bool = False
    others: bool = False  # Somebody else is near, and nothing was said yet.


def _portrait(
    screen: Screen, thumb: dict[str, Any] | None, icon: Sequence[str], color: str, rows: int, *,
    art_style: str,
) -> list[Row]:
    """Return the rows of a portrait that starts at column 0."""
    art = (
        render_art(
            thumb,
            rows * 2 + 2,
            rows,
            style=art_style,
            frame=current_frame(screen),
            wait=art_wait(screen),
        )
        if thumb is not None
        else ()
    )
    if not art:
        return [[Span(0, line, color)] for line in icon]
    out: list[Row] = []
    for runs in art:
        row, x = [], 0
        for text, tint in runs:
            row.append(Span(x, text, tint))
            x += len(text)
        out.append(row)
    return out


def _width(rows: Sequence[Row]) -> int:
    return max((s.x + len(s.text) for row in rows for s in row), default=0)


def _shift(row: Row, by: int) -> Row:
    return [s._replace(x=s.x + by) for s in row]


def _beside(art: list[Row], text: list[Row], width: int, *, right: bool) -> list[Row]:
    """Put a portrait at one edge and ``text``, which knows its columns, beside its middle."""
    height = max(len(art), len(text))
    art_x = width - _width(art) if right else 0
    art_y, text_y = (height - len(art)) // 2, (height - len(text)) // 2
    out: list[Row] = [[] for _ in range(height)]
    for y, row in enumerate(art, art_y):
        out[y] += _shift(row, art_x)
    for y, row in enumerate(text, text_y):
        out[y] += row
    return out


def _bubble(
    name: str, color: str, body: Sequence[Row], width: int, *, tip: str = "", bright: bool = False
) -> list[Row]:
    """Return a speech bubble with ``width`` columns of text and the name in its top border.

    ``tip`` is ``<`` or ``>``, for a portrait on that side.
    """
    name = name[: width - 2]
    dim = not bright
    end = width + _BUBBLE - 1
    rows = [
        [
            Span(0, "╭─ ", color, dim=dim),
            Span(3, name, color, bold=True),
            Span(3 + len(name), f" {'─' * (end - 4 - len(name))}╮", color, dim=dim),
        ]
    ]
    middle = (len(body) - 1) // 2
    for y, row in enumerate(body):
        left = tip if tip == "<" and y == middle else "│"
        right = tip if tip == ">" and y == middle else "│"
        rows.append(
            [
                Span(0, left, color, bold=left == tip, dim=dim and left != tip),
                *_shift(row, 2),
                Span(end, right, color, bold=right == tip, dim=dim and right != tip),
            ]
        )
    rows.append([Span(0, f"╰{'─' * (end - 1)}╯", color, dim=dim)])
    return rows


def _input_row(screen: Screen, state: GameState, editor: LineEditor, room: int) -> Row:
    """Return the typed text and its cursor, starting at column 0."""
    glyph, color, bold, dim = cursor_glitter_frame(
        resolve_cursor_glitter(state), glitter_frame_index(screen)
    )
    shown, at = visible_window(editor.text, editor.cursor, max(4, room - 4))
    row = [Span(0, "> ", "white", bold=True), Span(2, shown, "white", bold=True)]
    if at < len(shown):
        return [*row, Span(2 + at, shown[at], f"cursor:{color}", bold=True)]
    end = 2 + len(shown)
    return [*row, Span(end, "_", "white", bold=True), Span(end + 1, glyph, color, bold, dim)]


def _conversation(
    screen: Screen,
    state: GameState,
    talk: Talk,
    editor: LineEditor,
    portraits: Portraits,
    width: int,
    art_rows: int,
    *,
    art_style: str,
    tick: int,
) -> list[list[Row]]:
    """Return the conversation, ``width`` columns wide, as the rows of each line said."""
    npc_art: list[Row] = []
    hero_art: list[Row] = []
    if art_rows:
        npc_art = _portrait(
            screen, portraits[0], _NPC_ICON, _NPC_COLOR, art_rows, art_style=art_style
        )
        hero_art = _portrait(
            screen, portraits[1], _HERO_ICON, _HERO_COLOR, art_rows, art_style=art_style
        )
    npc_x = _width(npc_art) + _GAP if npc_art else 0
    hero_end = width - (_width(hero_art) + _GAP if hero_art else 0)
    npc_w = min(_MAX_TEXT, width - npc_x - _BUBBLE)
    hero_w = min(_MAX_TEXT, hero_end - _BUBBLE)

    def _npc(text: Sequence[str], *, dim: bool = False) -> list[Row]:
        body = [[Span(0, line, "white", dim=dim)] for line in text]
        inner = min(npc_w, max(_width(body), len(talk.npc_name) + 2))
        tip = "<" if npc_art else ""
        rows = _bubble(talk.npc_name, _NPC_COLOR, body, inner, tip=tip)
        return _beside(npc_art, [_shift(row, npc_x) for row in rows], width, right=False)

    def _hero(body: list[Row], least: int = 0, *, bright: bool = False) -> list[Row]:
        inner = min(hero_w, max(_width(body), len(talk.hero_name) + 2, least))
        tip = ">" if hero_art else ""
        rows = _bubble(talk.hero_name, _HERO_COLOR, body, inner, tip=tip, bright=bright)
        by = hero_end - inner - _BUBBLE
        return _beside(hero_art, [_shift(row, by) for row in rows], width, right=True)

    blocks: list[list[Row]] = []
    for line in talk.lines:
        if line.who == "note":
            rows = [
                [Span((width - len(t)) // 2, t, "yellow")]
                for t in _even_lines(f"* {line.text} *", min(_MAX_TEXT, width))
            ]
            blocks.append(rows)
        elif line.who == "npc":
            blocks.append(_npc(_wrap(line.text, npc_w)))
        else:
            blocks.append(_hero([[Span(0, t, "white")] for t in _wrap(line.text, hero_w)]))
    if talk.thinking:
        blocks.append(_npc(["." * (1 + tick % 3)], dim=True))
    elif not talk.over:
        body = [_input_row(screen, state, editor, hero_w), []]
        for i, topic in enumerate(talk.topics):
            here = i == talk.choice and not editor.text
            text = textwrap.shorten(topic, hero_w - 4, placeholder="...")
            number = Span(0, f"[{i + 1}]", "yellow" if here else "cyan", bold=here)
            body.append([number, Span(4, text, "yellow" if here else "grey", bold=here)])
        # Growing with each letter would move the bubble, so it grows once.
        fits = len(editor.text) + 4 <= max(_INPUT_WIDTH, _width(body[1:]))
        blocks.append(_hero(body, _INPUT_WIDTH if fits else hero_w, bright=True))
    return blocks


def _even_lines(text: str, width: int) -> list[str]:
    """Wrap ``text`` into as few lines as possible, all of about the same length."""
    lines = textwrap.wrap(text, width)
    while width > 20 and len(shorter := textwrap.wrap(text, width - 1)) == len(lines):
        lines, width = shorter, width - 1
    return lines


def _wrap(text: str, width: int) -> list[str]:
    return [t for para in text.splitlines() for t in textwrap.wrap(para, max(8, width))] or [""]


def render_dialogue(
    screen: Screen,
    state: GameState,
    talk: Talk,
    editor: LineEditor,
    portraits: Portraits = (None, None),
    *,
    art_style: str = "blocks",
    tick: int = 0,
) -> int:
    """Draw the conversation and return how many rows it can be scrolled up."""
    if talk.thinking:
        hints = ["[ESC] stop waiting"]
    elif talk.over:
        hints = ["[any key] leave"]
    else:
        leave = "[ESC] leave"
        keys = [f"[UP/DOWN] or [1-{len(talk.topics)}] choose", "[PGUP/PGDN] scroll"]
        hints = ["type or choose, [ENTER] say", leave, *keys]
        if talk.others:
            hints.insert(2, "[TAB] next person")
    box = render_fairy_frame(
        screen,
        f"Talking to {talk.npc_name}",
        tick=tick,
        footer=format_hint_bar(hints, screen.width),
    )
    # The scrollbar stands at the frame, and the other side gets the same room for balance.
    area = box.centered(min(_MAX_WIDTH, box.width - 4))
    # Three speakers fit on a high screen, and two on a low one.
    room = box.height // (3 if box.height >= 24 else 2) - 1
    low, high = _ART_ROWS
    art_rows = min(high, room) if room >= low and area.width >= 60 else 0
    blocks = _conversation(
        screen, state, talk, editor, portraits, area.width, art_rows,
        art_style=art_style, tick=tick,
    )
    rows: list[Row] = []
    starts = []
    for block in blocks:
        rows += [[]] if rows else []
        starts.append(len(rows))
        rows += block
    limit = max(0, len(rows) - box.height)
    talk.scroll = max(0, min(talk.scroll, limit))
    first = limit - talk.scroll
    shown = rows[first : first + box.height]
    if not talk.scroll:  # Half a portrait at the top is ugly, so start with a whole line.
        shown = rows[next((at for at in starts if at >= first), first) :]
    top = box.top + max(0, (box.height - len(shown)) // 2)
    for y, row in enumerate(shown, top):
        for span in row:
            screen.put(area.left + span.x, y, span.text, span.color, bold=span.bold, dim=span.dim)
    draw_scrollbar(screen, box.left + box.width, box.top, box.height, first, len(rows))
    screen.refresh()
    return limit


def _choices(topics: Sequence[str]) -> list[str]:
    """Return what the hero can say next. Saying farewell is always the last choice."""
    kept = [t.strip() for t in topics if t.strip() and "farewell" not in t.lower()]
    return [*kept[: _MAX_CHOICES - 1], FAREWELL]


def run_dialogue(
    screen: Screen,
    state: GameState,
    npc: Entity,
    first: Sequence[Line],
    say: Callable[[str, Sequence[Line]], DialogueResponse],
    *,
    tell: Callable[[Sequence[Line]], None],
    portraits: Callable[[], Portraits] = lambda: (None, None),
    on_cancel: Callable[[], None] | None = None,
    slow: bool = False,
    others: bool = False,
    art_style: str = "blocks",
) -> str:
    """Talk until the player leaves. Returns ``talked``, ``left`` without a word, or ``next``.

    ``say`` answers a line and gets the conversation before it. If it is ``slow``, it runs in a
    thread while the screen goes on. ``tell`` receives the finished lines for the chat history.
    """
    talk = Talk(npc.name, state.player().name, list(first), _choices(DEFAULT_TOPICS))
    talk.others = others
    editor = LineEditor()
    pictures: Portraits = (None, None)
    tick = 0
    spoken = any(line.who == "note" for line in first)  # Something was handed over.
    told = 0
    if spoken:
        tell(talk.lines)
        told = len(talk.lines)

    def _draw(t: int) -> None:
        nonlocal pictures
        if not talk.thinking:  # Meanwhile the other thread uses the game state.
            pictures = portraits()
        render_dialogue(screen, state, talk, editor, pictures, art_style=art_style, tick=t)

    def _answer(text: str) -> DialogueResponse:
        nonlocal tick
        earlier = tuple(talk.lines)
        talk.lines.append(Line("hero", text))
        if not slow:
            return say(text, earlier)
        talk.thinking = True
        box: dict[str, Any] = {}

        def _work() -> None:
            try:
                box["answer"] = say(text, earlier)
            except BaseException as exc:
                box["error"] = exc

        worker = threading.Thread(target=_work, name="udom-dialogue", daemon=True)
        worker.start()
        poll = getattr(screen, "poll_key", None)
        live = bool(getattr(screen, "supports_animation", False)) and callable(poll)
        while live and worker.is_alive():
            _draw(tick)
            key, art_ready = poll_key_or_art(poll, _POLL_MS)
            tick += not art_ready
            if key == "ESC" and on_cancel is not None:
                on_cancel()
        worker.join()
        talk.thinking = False
        if "error" in box:
            raise box["error"]
        return box["answer"]

    while True:
        key, tick = wait_animated_key(screen, _draw, start_tick=tick)
        page = max(1, screen.height // 2)
        moves = {"PGUP": page, "PGDN": -page, "SCROLL_UP": 3, "SCROLL_DOWN": -3}
        if key in moves:
            talk.scroll = max(0, talk.scroll + moves[key])
            continue
        if talk.over or key == "ESC":
            return "talked" if spoken else "left"
        if key == "TAB":
            if talk.others and not spoken:
                return "next"
            continue
        talk.scroll = 0
        text = ""
        if key == "ENTER":
            text = editor.text.strip() or talk.topics[talk.choice]
        elif not editor.text and key.isdecimal() and 1 <= int(key) <= len(talk.topics):
            text = talk.topics[int(key) - 1]
        elif not editor.text and key in ("UP", "DOWN"):
            talk.choice = (talk.choice + (1 if key == "DOWN" else -1)) % len(talk.topics)
        elif not editor.handle_key(key) and len(key) == 1 and key.isprintable():
            editor.insert(key)
        if not text:
            continue
        editor.record_history(text)
        editor.clear()
        spoken, talk.others = True, False
        answer = _answer(text)
        shown = {line.text for line in talk.lines if line.who == "note"}
        talk.lines.append(Line("npc", answer.reply))
        talk.lines += [Line("note", n) for n in answer.notes if n not in shown]
        tell(talk.lines[told:])
        told = len(talk.lines)
        talk.topics, talk.choice = _choices(answer.topics), 0
        talk.over = answer.end_dialogue or npc.pos is None or state.entities.get(npc.id) is None
