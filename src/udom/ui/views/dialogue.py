"""Dialog screen: a conversation with the portraits of the speaker and the hero."""

from __future__ import annotations

import textwrap
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, NamedTuple

from udom.gm.dialogue import (
    DEFAULT_TOPICS,
    FAREWELL,
    DialogueResponse,
    Line,
    first_topics,
    news,
)
from udom.gm.requests import asks_to_sell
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

_MAX_PORTRAIT_COLS = 80
_MAX_TEXT = 68  # Longer lines are hard to read.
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
    screen: Screen,
    thumb: dict[str, Any] | None,
    icon: Sequence[str],
    color: str,
    max_cols: int,
    max_rows: int,
    *,
    art_style: str,
) -> tuple[list[Row], bool]:
    """Return ``(rows, has_image)`` for a portrait starting at column 0."""
    art = (
        render_art(
            thumb,
            max_cols,
            max_rows,
            style=art_style,
            frame=current_frame(screen),
            wait=art_wait(screen),
        )
        if thumb is not None and max_cols >= 4 and max_rows >= 4
        else ()
    )
    if not art:
        return [[Span(0, line[:max_cols], color)] for line in icon], False
    out: list[Row] = []
    for runs in art:
        row, x = [], 0
        for text, tint in runs:
            row.append(Span(x, text, tint))
            x += len(text)
        out.append(row)
    return out, True


def _width(rows: Sequence[Row]) -> int:
    return max((s.x + len(s.text) for row in rows for s in row), default=0)


def _shift(row: Row, by: int) -> Row:
    return [s._replace(x=s.x + by) for s in row]


def _draw_stage_portrait(
    screen: Screen,
    art: Sequence[Row],
    *,
    has_image: bool,
    name: str,
    color: str,
    slot_left: int,
    slot_w: int,
    box_top: int,
    box_h: int,
    align_right: bool,
    active: bool,
) -> None:
    """Draw a portrait anchored in its flanking stage slot, with a caption for real images."""
    if not art or slot_w <= 0 or box_h <= 0:
        return
    show_caption = has_image and len(art) + 1 <= box_h
    block_h = len(art) + int(show_caption)
    top_y = box_top + max(0, (box_h - block_h) // 2)
    art_w = _width(art)
    art_x = slot_left + max(0, slot_w - art_w) if align_right else slot_left
    slot_right = slot_left + slot_w
    for dy, row in enumerate(art):
        y = top_y + dy
        if y >= box_top + box_h:
            break
        for span in row:
            sx = art_x + span.x
            if sx >= slot_right:
                continue
            text = span.text
            if sx < slot_left:
                cut = slot_left - sx
                text = text[cut:]
                sx = slot_left
            clipped = text[: slot_right - sx]
            if clipped:
                screen.put(sx, y, clipped, span.color, bold=span.bold, dim=span.dim)
    if show_caption:
        label = name[:slot_w]
        lx = slot_left + max(0, (slot_w - len(label)) // 2)
        screen.put(lx, top_y + len(art), label, color, bold=active, dim=not active)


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
    chat_w: int,
    *,
    show_tips: bool,
    tick: int,
) -> list[list[Row]]:
    """Return the center speech-bubble conversation, ``chat_w`` columns wide."""
    inner_max = max(12, min(_MAX_TEXT, chat_w - _BUBBLE))

    def _npc(text: Sequence[str], *, dim: bool = False) -> list[Row]:
        body = [[Span(0, line, "white", dim=dim)] for line in text]
        inner = min(inner_max, max(_width(body), len(talk.npc_name) + 2))
        tip = "<" if show_tips else ""
        return _bubble(talk.npc_name, _NPC_COLOR, body, inner, tip=tip)

    def _hero(body: list[Row], least: int = 0, *, bright: bool = False) -> list[Row]:
        inner = min(inner_max, max(_width(body), len(talk.hero_name) + 2, least))
        tip = ">" if show_tips else ""
        rows = _bubble(talk.hero_name, _HERO_COLOR, body, inner, tip=tip, bright=bright)
        by = max(0, chat_w - inner - _BUBBLE)
        return [_shift(row, by) for row in rows]

    blocks: list[list[Row]] = []
    for line in talk.lines:
        if line.who == "note":
            rows = [
                [Span((chat_w - len(t)) // 2, t, "yellow")]
                for t in _even_lines(f"* {line.text} *", min(_MAX_TEXT, chat_w))
            ]
            blocks.append(rows)
        elif line.who == "npc":
            blocks.append(_npc(_wrap(line.text, inner_max)))
        else:
            blocks.append(_hero([[Span(0, t, "white")] for t in _wrap(line.text, inner_max)]))
    if talk.thinking:
        blocks.append(_npc(["." * (1 + tick % 3)], dim=True))
    elif not talk.over:
        body = [_input_row(screen, state, editor, inner_max), []]
        for i, topic in enumerate(talk.topics):
            here = i == talk.choice and not editor.text
            text = textwrap.shorten(topic, inner_max - 4, placeholder="...")
            number = Span(0, f"[{i + 1}]", "yellow" if here else "cyan", bold=here)
            body.append([number, Span(4, text, "yellow" if here else "grey", bold=here)])
        # Growing with each letter would move the bubble, so it grows once.
        fits = len(editor.text) + 4 <= max(_INPUT_WIDTH, _width(body[1:]))
        blocks.append(_hero(body, _INPUT_WIDTH if fits else inner_max, bright=True))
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
    # Reserve room for the scrollbar beside the frame while keeping both flanks balanced.
    avail_w = max(20, box.width - 2)
    npc_art: list[Row] = []
    hero_art: list[Row] = []
    npc_has_img = False
    hero_has_img = False
    if avail_w >= 60 and box.height >= 6:
        base_chat_w = min(_MAX_TEXT + _BUBBLE, max(42, min(68, 42 + (avail_w - 72) * 26 // 140)))
        max_side_w = min(_MAX_PORTRAIT_COLS, max(0, (avail_w - base_chat_w - 2 * _GAP) // 2))
        max_art_rows = max(6, box.height - 2) if box.height >= 8 else box.height
        npc_art, npc_has_img = _portrait(
            screen,
            portraits[0],
            _NPC_ICON,
            _NPC_COLOR,
            max_side_w,
            max_art_rows,
            art_style=art_style,
        )
        hero_art, hero_has_img = _portrait(
            screen,
            portraits[1],
            _HERO_ICON,
            _HERO_COLOR,
            max_side_w,
            max_art_rows,
            art_style=art_style,
        )
        side_w = max(_width(npc_art), _width(hero_art))
        # Reclaim unused flank columns for the center conversation up to _MAX_TEXT + _BUBBLE.
        chat_w = min(_MAX_TEXT + _BUBBLE, max(base_chat_w, avail_w - 2 * (side_w + _GAP)))
    else:
        side_w = 0
        chat_w = min(_MAX_TEXT + _BUBBLE, avail_w)

    stage_w = chat_w + (2 * (side_w + _GAP) if side_w else 0)
    stage_left = box.left + max(0, (box.width - stage_w) // 2)
    chat_x = stage_left + (side_w + _GAP if side_w else 0)
    right_x = chat_x + chat_w + _GAP

    if side_w:
        _draw_stage_portrait(
            screen,
            npc_art,
            has_image=npc_has_img,
            name=talk.npc_name,
            color=_NPC_COLOR,
            slot_left=stage_left,
            slot_w=side_w,
            box_top=box.top,
            box_h=box.height,
            align_right=True,
            active=talk.thinking,
        )
        _draw_stage_portrait(
            screen,
            hero_art,
            has_image=hero_has_img,
            name=talk.hero_name,
            color=_HERO_COLOR,
            slot_left=right_x,
            slot_w=side_w,
            box_top=box.top,
            box_h=box.height,
            align_right=False,
            active=(not talk.over and not talk.thinking),
        )

    blocks = _conversation(
        screen,
        state,
        talk,
        editor,
        chat_w,
        show_tips=bool(side_w),
        tick=tick,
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
    if not talk.scroll:  # Half a bubble at the top is ugly, so start with a whole block.
        shown = rows[next((at for at in starts if at >= first), first) :]
    top = box.top + max(0, (box.height - len(shown)) // 2)
    for y, row in enumerate(shown, top):
        for span in row:
            screen.put(chat_x + span.x, y, span.text, span.color, bold=span.bold, dim=span.dim)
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
    trade: Callable[[bool], bool] | None = None,
    slow: bool = False,
    others: bool = False,
    art_style: str = "blocks",
) -> str:
    """Talk until the player leaves. Returns ``talked``, ``left`` without a word, or ``next``.

    ``say`` answers a line and gets the conversation before it. If it is ``slow``, it runs in a
    thread while the screen goes on. ``tell`` receives the finished lines for the chat history.
    ``trade`` opens the trade screen when an answer asks for it, and is told if the hero buys.
    """
    talk = Talk(npc.name, state.player().name, list(first), _choices(first_topics(npc)))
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
        if answer.action == "trade" and trade is not None:
            before = list(state.messages)
            trade(not asks_to_sell(text))
            talk.lines += [Line("note", n) for n in news(state, before)]
        tell(talk.lines[told:])
        told = len(talk.lines)
        talk.topics, talk.choice = _choices(answer.topics), 0
        talk.over = answer.end_dialogue or npc.pos is None or state.entities.get(npc.id) is None
