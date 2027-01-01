"""Docked split-pane Game Master ('agy' session) chat with colored block meters."""

from __future__ import annotations

import copy
import textwrap
import threading
import time
from bisect import bisect_left, insort
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from functools import lru_cache, partial
from itertools import pairwise
from typing import TYPE_CHECKING, Any, NamedTuple, Protocol

from udom.ai.agy_info import (
    FALLBACK_MODELS,
    AgyStatusCache,
    format_reset_countdown,
    model_context_window,
    model_display_name,
    model_quota_group,
    render_block_bar,
)
from udom.ai.budget import BudgetManager
from udom.ai.ollama_backend import (
    DEFAULT_LOCAL_HOST,
    IMAGE_ROLES,
    TEXT_ROLES,
    check_ollama_health,
    format_local_model_id,
    is_local_model,
    list_local_model_catalog,
    strip_local_prefix,
)
from udom.ai.presets import match_model_preset
from udom.ai.provider import MODEL_OFF, ROLES, AIProvider
from udom.config import (
    DEFAULT_LOCAL_MODEL,
    MIN_CHAT_PANE_WIDTH,
    MIN_TERM_WIDTH,
    PANE_DIVIDER_WIDTH,
    RETIRED_ROLES,
    ROLE_DEFAULTS,
    ROOMY_MAP_PANE_WIDTH,
    role_label,
    save_settings,
)
from udom.engine.entities import Entity
from udom.engine.trade import sell_price
from udom.gm.autopilot import (
    Autopilot,
    Order,
    OrderError,
    WalkFn,
    in_sight,
    looks_like_order,
    parse_item_order,
    parse_order_from_ai,
    refers_to_it,
    run_facts,
    without_question,
)
from udom.gm.chat import (
    _append_chat,
    _fmt_k,
    estimate_model_context_tokens,
    format_role_models,
    handover_model,
    item_note,
    repair_order,
    send_chat_message,
)
from udom.gm.chat_subjects import ART_MARKER, is_picture, subject_of, timeline
from udom.gm.illustrator import Illustrator, scene_subject
from udom.gm.narrator import render_commentary_strip
from udom.gm.self_play import Decision, SelfPlay
from udom.rules.client import RulesInterface
from udom.rules.content import stat_name
from udom.ui.art import (
    ART_FRAME_MS,
    ArtRow,
    art_size,
    art_wait,
    current_frame,
    is_moving,
    poll_key_or_art,
    render_art,
)
from udom.ui.cursor_glitter import (
    GLITTER_FRAME_MS,
    CursorGlitterGenerator,
    cursor_glitter_frame,
    glitter_frame_index,
    resolve_cursor_glitter,
)
from udom.ui.deco import (
    WorldDeco,
    all_deco_themes,
    deco_label,
    get_active_deco,
    is_visual_deco,
    normalize_deco_name,
    resolve_world_deco,
    set_active_deco,
)
from udom.ui.health_glow import HEALTH
from udom.ui.keymap import ROW_LETTERS, letter_row, menu_key, row_letter
from udom.ui.line_edit import LineEditor, visible_window
from udom.ui.screen import Screen
from udom.ui.themes import DEFAULT_THEME
from udom.ui.views.console import (
    LogLine,
    folded_chat_height,
    log_style,
    put_divider,
    put_log_line,
    put_rule,
    put_rule_motion,
    roll_places,
    ruler,
    ruler_glyph,
    styled_rows,
)
from udom.ui.views.frame import render_fairy_frame, wait_animated_key
from udom.ui.views.inventory import pack_sections
from udom.ui.views.log import render_message_bar
from udom.ui.views.map import render_map, render_map_and_status
from udom.ui.views.status import (
    BAR_ROWS,
    SideStatus,
    format_hint_bar,
    format_status_lines,
    hud_rows,
    meta_without_needs,
    render_stats,
    render_status,
    render_vitals,
    side_status,
)
from udom.ui.views.surroundings import MIN_PANEL_ROWS, render_surroundings
from udom.ui.world_theme import world_theme

if TYPE_CHECKING:
    from udom.engine.game import GameMessage, GameState
    from udom.sound.desk import MusicDesk

_SPINNER = "|/-\\"
_THINKING = "GM thinking... [ESC cancel]"
_PLAYING = "GM decides... [any key] stop"
# Below this pane height an inline picture is too small to recognize.
_MIN_INLINE_ART_ROWS = 14
_MAX_INLINE_ART_ROWS = 20  # /view shows the whole size.
# From this share of its full size on, a picture beside text may take the height of the chat.
_NEARLY_FULL = 0.75
# Text and picture share the rows only if both keep at least this many columns.
_MIN_TEXT_BESIDE_ART = 28
_MIN_ART_BESIDE_TEXT = 40
_ART_GAP = 2
_MIN_WIDTH_BESIDE_ART = _MIN_TEXT_BESIDE_ART + _MIN_ART_BESIDE_TEXT + _ART_GAP
# Marks pictures in the chat history, where saves and lookups rely on it. Never shown.
# A sale of at most this many kinds of items is spelled out before it happens.
_MAX_NAMED_GOODS = 6
_CHAT_SLASH_CMDS: tuple[str, ...] = (
    "/draw",
    "/model",
    "/think",
    "/god",
    "/compact",
    "/clear",
    "/view",
    "/context",
    "/lore",
    "/help",
    "/autopilot",
    "/killemall",
    "/quests",
    "/difficulty",
    "/library",
    "/music",
    "/web",
    "/import",
    "/save-universe",
)
# Commands that can be shortened too, but have no place in the footer.
_MORE_SLASH_CMDS: tuple[str, ...] = (
    "/comment", "/autoart", "/pixelart", "/deco", "/reasoning",
    "/reveal", "/heal", "/tile", "/spawn", "/give", "/stat",
)  # fmt: skip
_NEVER_SHORT = frozenset({"/clear", "/killemall"})  # They can't be undone.
_CHAT_FOCUSED_EXTRAS: tuple[str, ...] = (
    "[PgUp/Dn] scroll",
    "[\\] fold",
)
_CHAT_UNFOCUSED_HINTS: tuple[str, ...] = (
    "[MAP FOCUS]",
    "[/] chat",
    "[\\] fold",
)


def complete_command(msg: str) -> tuple[str, str]:
    """Write out a shortened command: ``/lib sync`` is ``/library sync``.

    Returns the message, and a question if it isn't clear enough which command is meant.
    """
    word, *_ = msg.split(maxsplit=1)
    short = word.lower()
    known = _CHAT_SLASH_CMDS + _MORE_SLASH_CMDS
    if not short.startswith("/") or len(short) < 3 or short in known:
        return msg, ""
    fits = [cmd for cmd in known if cmd.startswith(short)]
    if len(fits) == 1 and fits[0] not in _NEVER_SHORT:
        return fits[0] + msg[len(word) :], ""
    return msg, f"Did you mean {' or '.join(fits)}?" if fits else ""


def _format_focused_chat_footer(cw: int, *, drawing_s: int | None = None) -> str:
    """Pack slash commands inside one compact ``[/draw /model ...]`` group for the chat footer."""
    lead = f"Drawing... {drawing_s}s [ENTER] send" if drawing_s is not None else "[ENTER] send"
    tail = "[Tab/ESC] map" if cw >= 60 else "[ESC] map"
    if len(lead) + 1 + len(tail) > cw:
        return format_hint_bar((lead, tail), cw, sep=" ")
    budget = cw - len(lead) - len(tail) - 4
    cmds: list[str] = []
    used = 0
    for cmd in _CHAT_SLASH_CMDS:
        cost = len(cmd) if not cmds else 1 + len(cmd)
        if used + cost <= budget:
            cmds.append(cmd)
            used += cost
    parts = [lead]
    if cmds:
        parts.append(f"[{' '.join(cmds)}]")
    parts.append(tail)
    out = " ".join(parts)
    for extra in _CHAT_FOCUSED_EXTRAS:
        if len(out) + 1 + len(extra) <= cw:
            out = f"{out} {extra}"
    return out


class ChatLine(NamedTuple):
    """One chat row: text, a slice of a picture, or text with a picture to its right."""

    text: str = ""
    color: str = "white"
    bold: bool = False
    dim: bool = False
    art: ArtRow = ()
    art_x: int = 0
    log: LogLine | None = None  # Styles the text.


_WHEEL_ROWS = {"SCROLL_UP": 3, "SCROLL_DOWN": -3}


@dataclass
class ChatScroll:
    """How far the chat is scrolled up. The map and the chat share it."""

    offset: int = 0
    limit: int = 0
    newest: tuple[Any, Any] = (None, None)

    def move(self, rows: int) -> None:
        self.offset = max(0, min(self.limit, self.offset + rows))

    def wheel(self, key: str) -> bool:
        """Scroll if ``key`` is the mouse wheel, and return whether it was."""
        rows = _WHEEL_ROWS.get(key)
        if rows is not None:
            self.move(rows)
        return rows is not None

    def follow(self, state: GameState) -> None:
        """Go back to the end if there is a new message."""
        newest = (
            state.gm_chat_history[-1] if state.gm_chat_history else None,
            state.messages[-1] if state.messages else None,
        )
        if any(new is not old for new, old in zip(newest, self.newest, strict=True)):
            self.newest = newest
            self.offset = 0



def compute_chat_layout(
    screen_w: int,
    screen_h: int,
) -> tuple[str, tuple[int, int, int, int], tuple[int, int, int, int]]:
    """Compute ``(mode, map_rect, chat_rect)``.

    Beyond the minimum, the map pane grows first, up to its roomy width. The chat gets the rest.
    """
    if screen_w >= MIN_TERM_WIDTH:
        map_w = min(ROOMY_MAP_PANE_WIDTH, screen_w - PANE_DIVIDER_WIDTH - MIN_CHAT_PANE_WIDTH)
        chat_w = screen_w - map_w - PANE_DIVIDER_WIDTH
        return (
            "side",
            (0, 0, map_w, screen_h),
            (map_w + PANE_DIVIDER_WIDTH, 0, chat_w, screen_h),
        )
    if screen_w >= 106:
        map_w = max(56, int(screen_w * 0.58))
        chat_w = max(24, screen_w - map_w - PANE_DIVIDER_WIDTH)
        return (
            "side",
            (0, 0, map_w, screen_h),
            (map_w + PANE_DIVIDER_WIDTH, 0, chat_w, screen_h),
        )
    map_h = max(8, screen_h // 2 - 1)
    chat_top = map_h + 2
    chat_h = max(6, screen_h - chat_top)
    return "bottom", (0, 0, screen_w, map_h + 1), (0, chat_top, screen_w, chat_h)


def _ctx_color(pct: int) -> str:
    if pct >= 85:
        return "red"
    if pct >= 60:
        return "yellow"
    return "green"


def _quota_color(pct: int) -> str:
    if pct < 20:
        return "red"
    if pct < 40:
        return "yellow"
    return "green"


def _draw_segment(
    screen: Screen,
    x: int,
    y: int,
    text: str,
    color: str,
    *,
    bold: bool = False,
    dim: bool = False,
    max_x: int,
) -> int:
    if x >= max_x or not text:
        return x
    clipped = text[: max(0, max_x - x)]
    screen.put(x, y, clipped, color, bold=bold, dim=dim)
    return x + len(clipped)


def _draw_block_meter(
    screen: Screen,
    x: int,
    y: int,
    prefix: str,
    fraction: float,
    suffix: str,
    *,
    color: str,
    bar_w: int = 8,
    max_x: int,
) -> int:
    """Draw ``prefix ████░░░░ suffix`` with colored filled blocks."""
    filled, empty = render_block_bar(fraction, width=bar_w)
    cx = _draw_segment(screen, x, y, prefix, "grey", max_x=max_x)
    cx = _draw_segment(screen, cx, y, filled, color, bold=True, max_x=max_x)
    cx = _draw_segment(screen, cx, y, empty, "grey", dim=True, max_x=max_x)
    cx = _draw_segment(screen, cx, y, suffix, color, max_x=max_x)
    return cx


def _draw_credits(
    screen: Screen,
    x: int,
    y: int,
    usage_buckets: dict[str, dict[str, Any]] | None,
    *,
    max_x: int,
) -> None:
    """Draw the AI credit balance in the longest form that fits, or nothing."""
    info = (usage_buckets or {}).get("credits")
    if not info:
        return
    left = int(info.get("remaining", 0))
    if info.get("enabled"):
        labels, color = (f"{left} credits", f"{left}cr"), "cyan" if left else "red"
    else:
        labels, color = ("credits off", "cr off"), "grey"
    for label in labels:
        if x + 3 + len(label) <= max_x:
            x = _draw_segment(screen, x, y, " | ", "grey", dim=True, max_x=max_x)
            _draw_segment(screen, x, y, label, color, max_x=max_x)
            return


def _header_rows(cw: int, ch: int, model: str, *, offline: bool) -> int:
    """Return the height of the chat header. A local GM gets another row for what agy uses."""
    rows = 2 if cw >= 52 else 3
    return rows + (is_local_model(model) and not offline and ch >= 14)


def _draw_agy_usage(
    screen: Screen,
    x: int,
    y: int,
    budget: BudgetManager | None,
    usage_buckets: dict[str, dict[str, Any]] | None,
    *,
    max_x: int,
) -> None:
    """Draw what the run uses online while the GM is local: pictures still need Gemini."""
    if budget is not None:
        text = f"Online {_fmt_k(budget.total_tokens_all())} tokens"
        x = _draw_segment(screen, x, y, text, "cyan", max_x=max_x)
        x = _draw_segment(screen, x, y, " | ", "grey", dim=True, max_x=max_x)
    bucket = (usage_buckets or {}).get("gemini-5h")
    if bucket is None:
        _draw_segment(screen, x, y, "Gemini 5h ...", "grey", dim=True, max_x=max_x)
        return
    fraction = float(bucket.get("remaining_fraction", 0.0))
    pct = max(0, min(100, round(fraction * 100)))
    reset = format_reset_countdown(str(bucket.get("reset_time", "")))
    label, suffix, color = "Gemini 5h ", f"{pct}% {reset}".rstrip(), _quota_color(pct)
    if x + len(label) + 9 + len(suffix) <= max_x:
        x = _draw_block_meter(
            screen, x, y, label, fraction, f" {suffix}", color=color, bar_w=8, max_x=max_x
        )
    else:
        x = _draw_segment(screen, x, y, label + suffix, color, max_x=max_x)
    _draw_credits(screen, x, y, usage_buckets, max_x=max_x)


def _render_status_rows(
    screen: Screen,
    state: GameState,
    *,
    cx: int,
    cy: int,
    cw: int,
    budget: BudgetManager | None,
    model: str,
    context_tokens: int,
    usage_buckets: dict[str, dict[str, Any]] | None,
    models_catalog: list[tuple[str, str]] | None,
    show_reasoning: bool,
    focused: bool = True,
    scroll_offset: int = 0,
    agy_row: bool = False,
) -> int:
    """Render header + colored ``agy``-style status bars. Returns row count consumed."""
    max_x = cx + cw
    mode_badge = "[GOD]" if state.god_mode else "[GAMER]"
    mode_color = "magenta" if state.god_mode else "cyan"
    conv_short = state.gm_conversation_id[:6] if state.gm_conversation_id else "new"
    think_badge = "[Think:ON]" if show_reasoning else "[Think:off]"
    think_color = "magenta" if show_reasoning else "grey"

    badges_w = len(mode_badge) + len(think_badge) + 1
    avail = max(2, cw - badges_w - 1)
    scroll_tag = f"[+{scroll_offset}]" if scroll_offset > 0 else ""
    scroll_w = (len(scroll_tag) + 1) if scroll_tag else 0
    candidates = (f"Game Master ({conv_short})", f"GM ({conv_short})", "GM")
    title_clip = next((c for c in candidates if len(c) + scroll_w <= avail), None)
    if title_clip is None:
        title_clip = next((c for c in candidates if len(c) <= avail), "GM"[:avail])
    screen.put(cx, cy, title_clip, "yellow" if focused else "grey", bold=focused)
    if scroll_tag and len(title_clip) + scroll_w <= avail:
        screen.put(cx + len(title_clip) + 1, cy, scroll_tag, "yellow", bold=True)
    if cw > badges_w + 10:
        bx = cx + cw - badges_w
        screen.put(bx, cy, think_badge, think_color, bold=(focused and show_reasoning))
        screen.put(cx + cw - len(mode_badge), cy, mode_badge, mode_color, bold=True)
    elif cw > len(mode_badge) + 2:
        screen.put(cx + cw - len(mode_badge), cy, mode_badge, mode_color, bold=True)

    # Compute context utilization metrics.
    win = model_context_window(model)
    last_usage = (
        state.gm_last_usage
        if is_local_model(model)
        else (state.gm_last_usage or (budget.last_usage if budget is not None else {}))
    )
    in_tok = int(last_usage.get("input_tokens", 0) or 0)
    ctx_used = in_tok if in_tok > 0 else max(0, int(context_tokens))
    ctx_frac = max(0.0, min(1.0, ctx_used / max(1, win)))
    ctx_pct = min(100, int(round(ctx_frac * 100)))
    ctx_rem_k = _fmt_k(max(0, win - ctx_used))
    ctx_col = _ctx_color(ctx_pct)

    # Compute 5h quota metrics for active model group.
    bucket_id, group_name = model_quota_group(model)
    bucket = (usage_buckets or {}).get(bucket_id)
    _ = models_catalog  # Model name is inspected/changed via /model.
    local_label = f"Local · {strip_local_prefix(model)}"
    if budget is not None:
        local_label += f" · {_fmt_k(budget.total_local_tokens_all())} tokens"
    if agy_row:
        agy_y = cy + (2 if cw >= 52 else 3)
        _draw_agy_usage(screen, cx, agy_y, budget, usage_buckets, max_x=max_x)

    if cw >= 52:
        # Clean 1-line agy-style meters:
        # ctx ██░░░░░░ 27% 729k | Gemini 5h █░░░░░░░ 9% 49m
        px = _draw_block_meter(
            screen,
            cx,
            cy + 1,
            "ctx ",
            ctx_frac,
            f" {ctx_pct}% {ctx_rem_k}",
            color=ctx_col,
            bar_w=8,
            max_x=max_x,
        )
        px = _draw_segment(screen, px, cy + 1, " | ", "grey", dim=True, max_x=max_x)
        if is_local_model(model):
            _draw_segment(
                screen,
                px,
                cy + 1,
                local_label,
                "cyan",
                max_x=max_x,
            )
        elif bucket is not None:
            q_frac = float(bucket.get("remaining_fraction", 0.0))
            q_pct = max(0, min(100, int(round(q_frac * 100))))
            reset = format_reset_countdown(str(bucket.get("reset_time", "")))
            suffix = f" {q_pct}% {reset}".rstrip()
            px = _draw_block_meter(
                screen,
                px,
                cy + 1,
                f"{group_name} 5h ",
                q_frac,
                suffix,
                color=_quota_color(q_pct),
                bar_w=8,
                max_x=max_x,
            )
            _draw_credits(screen, px, cy + 1, usage_buckets, max_x=max_x)
        else:
            lbl = f"{group_name} 5h offline" if state.offline_mode else f"{group_name} 5h ..."
            _draw_segment(screen, px, cy + 1, lbl, "grey", dim=True, max_x=max_x)
        return 2 + agy_row

    # Ultra-narrow pane: stack the two meters cleanly.
    _draw_block_meter(
        screen,
        cx,
        cy + 1,
        "ctx ",
        ctx_frac,
        f" {ctx_pct}% {ctx_rem_k}",
        color=ctx_col,
        bar_w=8,
        max_x=max_x,
    )
    if is_local_model(model):
        _draw_segment(
            screen,
            cx,
            cy + 2,
            local_label,
            "cyan",
            max_x=max_x,
        )
    elif bucket is not None:
        q_frac = float(bucket.get("remaining_fraction", 0.0))
        q_pct = max(0, min(100, int(round(q_frac * 100))))
        reset = format_reset_countdown(str(bucket.get("reset_time", "")))
        suffix = f" {q_pct}% {reset}".rstrip()
        px = _draw_block_meter(
            screen,
            cx,
            cy + 2,
            f"{group_name} 5h ",
            q_frac,
            suffix,
            color=_quota_color(q_pct),
            bar_w=8,
            max_x=max_x,
        )
        _draw_credits(screen, px, cy + 2, usage_buckets, max_x=max_x)
    else:
        lbl = f"{group_name} 5h offline" if state.offline_mode else f"{group_name} 5h ..."
        _draw_segment(screen, cx, cy + 2, lbl, "grey", dim=True, max_x=max_x)
    return 3 + agy_row


def _message_style(msg: dict[str, Any]) -> tuple[str, str, bool]:
    """Return ``(prefix, color, bold)`` for a chat message."""
    if str(msg.get("role", "gm")) == "user":
        return "You: ", "cyan", True
    if msg.get("alarm"):
        return "GM: ", "red", True
    if msg.get("kind") == "dialogue":  # The text starts with the name of the speaker.
        return "", "cyan" if msg.get("role") == "hero" else "green", False
    return {
        "god": ("[God] ", "magenta", True),
        "lore": ("[Lore] ", "green", False),
        "narrator": ("GM: ", "yellow", False),
        "system": ("[Sys] ", "yellow", False),
        "art": ("", "green", False),
        "look": ("", "yellow", True),
        "about": ("", "white", False),
    }.get(str(msg.get("kind", "chat")), ("GM: ", "white", False))


@lru_cache(maxsize=8192)
def _wrap_text(
    prefix: str, raw: str, first: int, rest: int, first_rows: int
) -> tuple[str, ...]:
    """Wrap ``raw`` to ``first`` columns for ``first_rows`` rows and to ``rest`` columns after."""
    first = max(8, first - len(prefix))
    rest = max(8, rest - len(prefix))
    lines: list[str] = []
    for para in raw.splitlines() or [""]:
        left = para.expandtabs()
        room = first_rows - len(lines)
        if room > 0:
            wrapped = textwrap.wrap(left, width=first) or [""]
            lines += wrapped[:room]
            if len(wrapped) <= room:
                continue
            for line in wrapped[:room]:
                left = left[left.index(line) + len(line) :]
            left = left.lstrip()
        lines += textwrap.wrap(left, width=rest) or [""]
    return tuple(f"{' ' * len(prefix) if i else prefix}{line}" for i, line in enumerate(lines))


@lru_cache(maxsize=8192)
def _wrap_log_text(
    text: str, lead: str, math: bool, first: int, rest: int, first_rows: int
) -> tuple[tuple[str, tuple[tuple[int, int], ...]], ...]:
    """Return the rows of a message of the log, and where the dice rolls are in each.

    The parts of fight math stay whole if the column is wide enough for them.
    """
    raw = text
    if math:
        room = (min(first, rest) if first_rows > 0 else rest) - len(lead)
        raw = "\xa0| ".join(
            part.replace(" ", "\xa0") if len(part) + 2 <= room else part
            for part in text.split(" | ")
        )
    rows = [
        row.replace("\xa0", " ") for row in _wrap_text(lead, raw, first, rest, first_rows)
    ]
    return tuple(zip(rows, roll_places(text, rows), strict=True))


def _wrap_log(
    msg: GameMessage, style: LogLine, first: int, rest: int = 0, first_rows: int = 0
) -> list[ChatLine]:
    text = " ".join(msg.text.split())
    # A message shorter than the picture wraps the same way anywhere beside it.
    beside = min(first_rows, len(text))
    rows = _wrap_log_text(text, style.text, style.is_math, first, rest or first, beside)
    lines = styled_rows(style, [row for row, _ in rows])
    return [
        ChatLine(line.text, log=replace(line, rolls=rolls))
        for line, (_, rolls) in zip(lines, rows, strict=True)
    ]


def _wrap_message(
    msg: dict[str, Any], raw: str, first: int, rest: int = 0, first_rows: int = 0
) -> list[ChatLine]:
    prefix, color, bold = _message_style(msg)
    raw = raw.removeprefix(ART_MARKER)
    return [
        ChatLine(line, color, bold and (not i or bool(msg.get("alarm"))))
        for i, line in enumerate(_wrap_text(prefix, raw, first, rest or first, first_rows))
    ]


def _goes_beside(msg: dict[str, Any]) -> bool:
    """Return whether ``msg`` belongs beside a picture that comes right after it."""
    return "art" not in msg and str(msg.get("kind", "chat")) not in ("system", "art", "log")


def _beside_art_rows(body_h: int) -> int:
    """Return the most rows of a picture beside text if there is no room for its full size.

    That is half of the chat, within limits.
    """
    half = max(_MIN_INLINE_ART_ROWS, min(_MAX_INLINE_ART_ROWS, body_h // 2))
    return min(body_h - 1, half)


# Takes the columns of the first rows, the columns of the others, and how many are first.
WrapFn = Callable[[int, int, int], list[ChatLine]]


#: A message is only divided by the name of a picture if this many rows of it come before.
_MIN_ROWS_BEFORE_NAME = 4


class _ChatFlow:
    """Chat rows with pictures at the right edge and the messages flowing around them.

    As in a newspaper article, messages fill the column to the left of a picture first and
    continue in full width below it.
    """

    def __init__(self, width: int) -> None:
        self.width = width
        self.wrap_w = max(16, width - 2)
        self.lines: list[ChatLine] = []
        self._next = 0  # The row of the next text. Later rows hold only a picture.
        self._art_x = 0
        self._caption_y = 0

    def clear(self) -> None:
        """Continue below the picture."""
        self._next = len(self.lines)

    def add(self, wrap: WrapFn) -> None:
        """Add text. ``wrap`` takes the columns beside a picture, those below it, and the rows."""
        room = max(0, self._caption_y - self._next)
        lines = wrap(self._art_x - _ART_GAP, self.wrap_w, room)
        if room < min(len(lines), _MIN_ROWS_BEFORE_NAME):
            self.clear()
            lines = wrap(self._art_x - _ART_GAP, self.wrap_w, 0)
        for line in lines:
            if self._next >= self._caption_y:
                self._next = max(self._next, len(self.lines))
            if self._next < len(self.lines):
                beside = self.lines[self._next]
                self.lines[self._next] = line._replace(art=beside.art, art_x=beside.art_x)
            else:
                self.lines.append(line)
            self._next += 1

    def add_picture(
        self,
        rows: tuple[ArtRow, ...],
        art_x: int,
        picture: dict[str, Any],
        wraps: Sequence[WrapFn] = (),
    ) -> None:
        """Add a picture with its name at its foot, and the messages that belong beside it.

        Text longer than the picture starts above it in full width, so that both end together
        and the whole picture is on screen with the end of the text.
        """
        self.clear()
        self._art_x = art_x
        column = art_x - _ART_GAP
        caption = [
            line._replace(text=line.text.rjust(column))
            for line in _wrap_message(picture, str(picture.get("text", "")), column)
        ]
        rows += ((),) * (len(caption) - len(rows))
        free = len(rows) - len(caption)

        def _text(above: int) -> list[ChatLine]:
            text: list[ChatLine] = []
            for wrap in wraps:
                text += wrap(self.wrap_w, column, max(0, above - len(text)))
            return text

        # The fewest rows above that let the rest fit beside the picture.
        text = _text(0)
        sizes = range(max(0, len(text) - free) + 1)
        above = bisect_left(sizes, True, key=lambda n: len(_text(n)) <= n + free)
        text = _text(above)
        self.lines += text[:above]
        beside = text[above:] + [ChatLine()] * (above + free - len(text)) + caption
        self._next = len(self.lines) + max(0, len(text) - above)
        self.lines += [
            line._replace(art=row, art_x=art_x) for line, row in zip(beside, rows, strict=True)
        ]
        self._caption_y = len(self.lines) - len(caption)


def _picture_groups(history: Sequence[dict[str, Any]]) -> dict[int, tuple[int, list[int]]]:
    """Return the position of each picture and of the messages beside it.

    These are the ones about the same creature or item, and the one that the picture came with.
    The keys are the places in the chat: where the newest of it was said.
    """
    pictures = {subject_of(m): i for i, m in enumerate(history) if "art" in m}
    groups: dict[int, list[int]] = {i: [] for i, m in enumerate(history) if "art" in m}
    for i, msg in enumerate(history):
        subject = subject_of(msg)
        at = pictures.get(subject) if subject is not None else None
        if at is not None and "art" not in msg:
            groups[at].append(i)
    for at, about in groups.items():
        before = history[at - 1] if at else None
        if (
            before is not None
            and history[at].get("npc") is None
            and _goes_beside(before)
            and pictures.get(subject_of(before)) is None
        ):
            insort(about, at - 1)
    return {max([at, *about[-1:]]): (at, about) for at, about in groups.items()}


def _fresh_from(state: GameState) -> int:
    """Return the ``seq`` of the first message that is new. Seen ones grow old with the turns."""
    count = len(state.unread_messages)
    if count:
        state.unread_messages = []
        for msg in reversed(state.messages):
            if msg.is_story:
                state.fresh_seq = msg.seq
                count -= 1
                if not count:
                    break
    return state.fresh_seq


def _wrap_history(
    state: GameState,
    width: int,
    *,
    show_reasoning: bool = False,
    art_rows: int = 0,
    beside_rows: int | None = None,
    art_style: str = "blocks",
    frame: int = 0,
    wait: bool = True,
    log: bool = False,
) -> list[ChatLine]:
    """Return the wrapped chat. In wide panes the messages flow around the pictures.

    With ``log``, the messages of the game stand in it too.

    Pictures get up to ``art_rows`` rows. Where text stands beside them, those that would be
    much smaller than their full size, and that the player did not ask for, get ``beside_rows``.
    Without ``wait``, those that are not ready are left blank.
    """
    # The GM thread may add a message meanwhile.
    history = timeline(state) if log else list(state.gm_chat_history)
    intro: list[ChatLine] = []
    if not state.gm_chat_history:
        intro = [
            ChatLine("GM Session ready. Ask UI/lore or /god on.", "yellow", True),
            ChatLine("Try: /model, /think, /comment, /context, /lore", "cyan"),
        ]
    fresh_from = _fresh_from(state) if log else 0
    told_before: dict[int, GameMessage] = {}
    if log:
        told_before = {m.seq: prev for prev, m in pairwise(state.messages)}

    def _art(msg: dict[str, Any], cols: int, rows: int = art_rows) -> tuple[ArtRow, ...]:
        return render_art(msg["art"], cols, rows, style=art_style, frame=frame, wait=wait)

    def _beside(msg: dict[str, Any]) -> tuple[tuple[ArtRow, ...], int]:
        """Return the rows of a picture at the right edge, and the column where they start.

        One that the player asked for keeps its size, so there may be no room for it.
        """
        if msg.get("full"):
            art = _art(msg, width)
        else:
            rows = art_rows
            cols, _ = art_size(msg["art"], beside_cols, rows)
            if beside_rows is not None and cols and cols < msg["art"]["w"] * _NEARLY_FULL:
                rows = beside_rows
            art = _art(msg, beside_cols, rows)
        cols = max((sum(len(text) for text, _ in row) for row in art), default=0)
        return (art, width - cols) if cols <= beside_cols else ((), 0)

    def _wraps(msg: dict[str, Any], raw: str) -> list[WrapFn]:
        """Return the parts of a message: the model's reasoning, if it is shown, and the text."""
        told: GameMessage | None = msg.get("message")
        if told is not None:
            fresh = told.seq >= fresh_from > 0 and told.turn >= state.turn - 1
            style = log_style(told, told_before.get(told.seq), fresh, state.turn)
            return [partial(_wrap_log, told, style)]
        parts: list[WrapFn] = [partial(_wrap_message, msg, raw)]
        if show_reasoning and str(msg.get("role", "gm")) == "gm":
            reasoning = str(msg.get("reasoning", "")).strip()
            t_toks = int(msg.get("thinking_tokens", 0) or 0)
            if reasoning or t_toks > 0:
                head = f"[Think {t_toks}t] " if t_toks > 0 else "[Think] "
                thought = reasoning or "(model used internal reasoning)"
                parts.insert(
                    0,
                    lambda first, rest, rows: [
                        ChatLine(line, "magenta", dim=True)
                        for line in _wrap_text(head, thought, first, rest, rows)
                    ],
                )
        return parts

    flow = _ChatFlow(width)
    flow.lines += intro
    flow.clear()
    show_art = art_rows >= _MIN_INLINE_ART_ROWS
    beside_cols = width - _ART_GAP - _MIN_TEXT_BESIDE_ART
    beside = show_art and beside_cols >= _MIN_ART_BESIDE_TEXT

    def _add_picture(picture: dict[str, Any], wraps: Sequence[WrapFn] = ()) -> None:
        """Add a picture with the messages beside it, or above it if there is no room."""
        if beside:
            rows, art_x = _beside(picture)
            if rows:
                flow.add_picture(rows, art_x, picture, wraps)
                return
        for wrap in wraps:
            flow.add(wrap)
        flow.clear()
        flow.lines += [ChatLine(art=row) for row in _art(picture, width)]
        flow.clear()
        flow.add(partial(_wrap_message, picture, str(picture.get("text", ""))))

    # What is said about a creature or an item stands with its picture.
    blocks = _picture_groups(history) if show_art else {}
    grouped = {i for at, about in blocks.values() for i in (at, *about)}
    for i, msg in enumerate(history):
        if i in blocks:
            at, about = blocks[i]
            wraps: list[WrapFn] = []
            for j in about:
                if not is_picture(history[j]):  # An expired one has the same name.
                    wraps += _wraps(history[j], str(history[j].get("text", "")))
            _add_picture(history[at], wraps)
        if i in grouped:
            continue
        raw = str(msg.get("text", ""))
        if str(msg.get("kind", "chat")) == "system":
            flow.clear()  # Tables need the width.
        if "art" in msg:
            raw += " (/view to see it)"
        for wrap in _wraps(msg, raw):
            flow.add(wrap)
    return flow.lines


def _put_art_row(screen: Screen, x: int, y: int, row: ArtRow) -> None:
    for text, color in row:
        screen.put(x, y, text, color)
        x += len(text)


def _put_chat_line(
    screen: Screen,
    state: GameState,
    x: int,
    y: int,
    line: ChatLine,
    width: int,
    deco: WorldDeco | None,
    tick: int,
) -> None:
    if line.log is not None:
        put_log_line(
            screen,
            x,
            y,
            line.log,
            width,
            deco=deco,
            world_concept=state.world_concept,
            tick=tick,
        )
    elif line.text:
        screen.put(x, y, line.text[:width], line.color, bold=line.bold, dim=line.dim)
    _put_art_row(screen, x + line.art_x, y, line.art)


def render_folded_chat(
    screen: Screen,
    state: GameState,
    *,
    top: int,
    rows: int,
    show_reasoning: bool = False,
    deco: WorldDeco | None = None,
    tick: int = 0,
    scroll_offset: int = 0,
    art_style: str = "blocks",
    focused: bool = False,
    drawing_s: int | None = None,
    prompt: Callable[[int], None] | None = None,
) -> int:
    """Draw the chat, with the log in it, between two rulers below the map.

    ``rows`` are those between the rulers. Pictures follow the rules of the sided chat, so they
    are only named if there are too few rows. ``prompt`` draws the input or what the GM does in
    the given row, instead of the lower ruler: so nothing moves when the player starts to type.
    Returns how far the chat can be scrolled.
    """
    deco = deco if deco is not None else get_active_deco()
    god = bool(getattr(state, "god_mode", False))
    width = screen.width
    inner = width - 2
    lines = _wrap_history(
        state,
        inner,
        show_reasoning=show_reasoning,
        # The name stands beside a picture if there is room, and else needs a row below it.
        art_rows=rows if inner >= _MIN_WIDTH_BESIDE_ART else rows - 1,
        beside_rows=_beside_art_rows(rows + 1),
        art_style=art_style,
        frame=current_frame(screen),
        wait=art_wait(screen),
        log=True,
    )
    limit = max(0, len(lines) - rows)
    scroll = max(0, min(scroll_offset, limit))
    hints = [f"[+{scroll}]"] if scroll else []
    hints += [f"Drawing... {drawing_s}s"] if drawing_s is not None else []
    hints += ["[GOD]"] if god else []
    hints += ["[ESC] map" if focused else "[/] chat", "[\\] side"]
    put_rule(
        screen,
        0,
        top,
        ruler(width, "Game Master", " ".join(hints), deco),
        deco=deco,
        god=god,
        glow=True,
    )
    lines = lines[max(0, len(lines) - scroll - rows) : len(lines) - scroll]
    first = top + 1 + rows - len(lines)
    for i, line in enumerate(lines):
        _put_chat_line(screen, state, 1, first + i, line, inner, deco, tick)
    if prompt is not None:
        prompt(top + 1 + rows)
    else:
        bottom = ruler_glyph(deco) * width
        put_rule(screen, 0, top + 1 + rows, bottom, deco=deco, god=god, tick=tick, glow=True)
    return limit


def folded_layout(
    screen: Screen, state: GameState, rules_def: dict[str, Any]
) -> tuple[int, int, SideStatus | None]:
    """Return the rows of the folded chat with its rulers, those of the status, and its columns.

    The chat has no rows if the screen is too low for it.
    """
    side = side_status(screen, state, rules_def)
    hud = hud_rows(screen.height) - (BAR_ROWS if side is not None else 0)
    return folded_chat_height(screen.height, state.current_level().height, hud), hud, side


def chat_shows_pictures(
    screen: Screen, state: GameState, rules_def: dict[str, Any], *, folded: bool
) -> bool:
    """Return whether the chat beside or below the map has the rows for pictures."""
    if not folded:
        return True
    rows = folded_layout(screen, state, rules_def)[0] - 2
    return rows - (screen.width - 2 < _MIN_WIDTH_BESIDE_ART) >= _MIN_INLINE_ART_ROWS


def _latest_art(state: GameState) -> dict[str, Any] | None:
    """Return the lowest picture in the chat."""
    history = timeline(state)
    blocks = _picture_groups(history)
    return history[blocks[max(blocks)][0]] if blocks else None


def has_moving_art(screen: Screen, state: GameState) -> bool:
    """Return whether the chat's newest picture has to be redrawn regularly."""
    entry = _latest_art(state)
    return (
        entry is not None
        and is_moving(entry["art"])
        and bool(getattr(screen, "supports_animation", False))
    )


def view_illustration(
    screen: Screen,
    entry: dict[str, Any],
    *,
    art_style: str = "blocks",
    back: str = "back to chat",
) -> str:
    """Show one picture full screen until a key is pressed, and return that key."""
    art = entry.get("art")

    def _draw() -> None:
        screen.clear()
        rows = render_art(
            art,
            screen.width - 2,
            screen.height - 2,
            style=art_style,
            frame=current_frame(screen),
            wait=art_wait(screen),
        )
        cols = max((sum(len(text) for text, _ in row) for row in rows), default=0)
        left = max(0, (screen.width - cols) // 2)
        top = 1 + max(0, (screen.height - 2 - len(rows)) // 2)
        name = str(entry.get("text", "")).removeprefix(ART_MARKER)
        screen.put(1, 0, name[: screen.width - 2], "yellow", bold=True)
        for i, row in enumerate(rows):
            _put_art_row(screen, left, top + i, row)
        screen.put(1, screen.height - 1, f"[any key] {back}", "cyan")
        screen.refresh()

    while True:
        if is_moving(art) or not art_wait(screen):
            key, _ = wait_animated_key(screen, lambda _tick: _draw(), tick_ms=ART_FRAME_MS)
        else:
            _draw()
            key = screen.get_key()
        if key not in ("SCROLL_UP", "SCROLL_DOWN"):
            return key


def _chat_body_rows(screen: Screen, model: str, *, offline: bool) -> int:
    _, _, (_, _, cw, ch) = compute_chat_layout(screen.width, screen.height)
    return max(1, ch - _header_rows(cw, ch, model, offline=offline) - 2)


def _draw_input(
    screen: Screen,
    state: GameState,
    x: int,
    y: int,
    width: int,
    text: str,
    cursor: int | None = None,
    tick: int | None = None,
) -> None:
    g_tick = glitter_frame_index(screen) if tick is None else tick
    g_ch, g_col, g_bold, g_dim = cursor_glitter_frame(resolve_cursor_glitter(state), g_tick)
    avail = max(4, width - 4)
    pos = (
        len(text)
        if cursor is None
        else max(0, min(cursor, len(text)))
    )
    vis, rel = visible_window(text, pos, avail)
    screen.put(x, y, "> ", "white", bold=True)
    if vis:
        screen.put(x + 2, y, vis[: max(0, width - 2)], "white", bold=True)
    cur_x = x + 2 + rel
    if cur_x < x + width:
        if pos >= len(text):
            screen.put(cur_x, y, "_", "white", bold=True)
            if cur_x + 1 < x + width:
                screen.put(cur_x + 1, y, g_ch, g_col, bold=g_bold, dim=g_dim)
        else:
            screen.put(cur_x, y, text[pos], f"cursor:{g_col}", bold=True)


class ChatPage(Protocol):
    """A full-screen page with its own text-only chat. The GM knows which item it shows."""

    item: Entity
    closed: bool

    def draw(self, *, focused: bool, busy: bool = False) -> tuple[int, int, int, int]:
        """Draw all but the chat, and return its place. ``busy``: the GM thread is running."""
        ...

    def refresh(self) -> bool:
        """Return whether the page still has an item to show."""
        ...

    def subject(self) -> dict[str, Any]:
        """Describe the item to the GM."""
        ...


def render_page_chat(
    screen: Screen,
    state: GameState,
    rect: tuple[int, int, int, int],
    *,
    input_buf: str = "",
    input_cursor: int | None = None,
    scroll_offset: int = 0,
    model: str = "offline",
    thinking: bool = False,
    thinking_text: str = _THINKING,
    spinner_idx: int = 0,
    show_reasoning: bool = False,
    focused: bool = False,
    status: str | None = None,
) -> int:
    """Draw the chat of a ``ChatPage``: a title, the messages without pictures, the input."""
    x, y, width, height = rect
    name = "offline" if state.offline_mode else model_display_name(model)
    title = f"-- GM chat ({name}) "
    color = "cyan" if focused else "grey"
    screen.put(x, y, title.ljust(width, "-")[:width], color, bold=focused, dim=not focused)
    body_h = max(1, height - 2)
    if state.gm_chat_history:
        lines = _wrap_history(state, width, show_reasoning=show_reasoning)
    else:
        lines = [
            ChatLine(line, "grey")
            for line in textwrap.wrap(
                'Ask about this item, or say what to do with it: "is it worth keeping?", '
                '"equip it", "sell it".',
                width,
            )
        ]
    limit = max(0, len(lines) - body_h)
    end = len(lines) - max(0, min(scroll_offset, limit))
    for i, line in enumerate(lines[max(0, end - body_h) : end]):
        screen.put(x, y + 1 + i, line.text[:width], line.color, bold=line.bold, dim=line.dim)
    input_y = y + height - 1
    if status is not None:
        screen.put(x, input_y, status[:width], "yellow", bold=True)
    elif thinking:
        spin = _SPINNER[spinner_idx % len(_SPINNER)]
        screen.put(x, input_y, f"{spin} {thinking_text}"[:width], "yellow", bold=True)
    elif focused:
        _draw_input(screen, state, x, input_y, width, input_buf, input_cursor)
    else:
        shown = f"(draft) {input_buf}" if input_buf else "[/] ask the GM about this item"
        screen.put(x, input_y, shown[:width], "grey", dim=True)
    return limit


def _render_folded(
    screen: Screen,
    state: GameState,
    rdef: dict[str, Any],
    *,
    input_buf: str,
    input_cursor: int | None,
    glitter_tick: int | None,
    scroll_offset: int,
    busy: str,
    show_reasoning: bool,
    drawing_s: int | None,
    focused: bool,
    status: str | None,
    tick: int,
    art_style: str,
    header: str | None,
    footer: str | None,
    map_options: dict[str, Any],
) -> int:
    """Draw the map with the status, and the folded chat below it."""
    width, height = screen.width, screen.height
    box_h, hud, side = folded_layout(screen, state, rdef)
    limit = 0
    top = int(header is not None)
    if box_h:
        chat_top = height - hud - box_h
        screen.clicks.chat = (0, chat_top, width, box_h)
        render_map_and_status(
            screen,
            state,
            rdef,
            side=side,
            top=top,
            height=max(1, chat_top - top),
            tick=tick,
            **map_options,
        )

        def _prompt(y: int) -> None:
            if busy:
                screen.put(1, y, busy[: width - 2], "yellow", bold=True)
            elif focused:
                _draw_input(
                    screen, state, 1, y, width - 2, input_buf, input_cursor, glitter_tick
                )
            else:
                shown = input_buf[-(width - 13) :]
                screen.put(1, y, f"  (draft) {shown}", "grey", dim=True)

        limit = render_folded_chat(
            screen,
            state,
            top=chat_top,
            rows=box_h - 2,
            show_reasoning=show_reasoning,
            tick=tick,
            scroll_offset=scroll_offset,
            art_style=art_style,
            focused=focused,
            drawing_s=drawing_s,
            prompt=_prompt if busy or focused or input_buf else None,
        )
    else:
        # Very low terminals: one line of the log above the map, and one of the GM below it.
        strip_rows = 2 if height >= 12 and header is None else 0
        if header is None:
            render_message_bar(screen, state)
            state.unread_messages = []
        map_h = max(1, height - (1 + hud + strip_rows))
        render_map(screen, state, rdef, top=1, view_height=map_h, **map_options)
        if strip_rows:
            render_commentary_strip(
                screen,
                state,
                top=height - hud - strip_rows,
                rows=strip_rows,
                framed=False,
                glyph_mode=str(map_options["glyph_mode"]),
            )
        render_status(screen, state, rdef, tick=tick)
    if header is not None:
        screen.put(0, 0, header[:width], str(map_options["cursor_color"]), bold=True)
    if status is None and footer is None and focused:
        footer = _format_focused_chat_footer(width, drawing_s=drawing_s)
        footer = footer.replace("[\\] fold", "[\\] side")
    last = status if status is not None else footer
    if last is None:
        screen.clicks.look_row = (0, height - 1, width)
    else:
        color = "yellow" if status is not None else "cyan"
        screen.put(0, height - 1, last[:width].ljust(width), color, bold=status is not None)
    screen.refresh()
    return limit


def render_gm_chat(
    screen: Screen,
    state: GameState,
    rules: RulesInterface,
    *,
    input_buf: str = "",
    input_cursor: int | None = None,
    glitter_tick: int | None = None,
    scroll_offset: int = 0,
    budget: BudgetManager | None = None,
    model: str = "offline",
    thinking: bool = False,
    thinking_text: str = _THINKING,
    spinner_idx: int = 0,
    context_tokens: int | None = None,
    glyph_mode: str = "ascii",
    theme: str = "default",
    usage_buckets: dict[str, dict[str, Any]] | None = None,
    models_catalog: list[tuple[str, str]] | None = None,
    show_reasoning: bool = False,
    drawing_s: int | None = None,
    focused: bool = True,
    folded: bool = False,
    status_override: str | None = None,
    hud_tick: int = 0,
    art_style: str = "blocks",
    map_cursor: tuple[int, int] | None = None,
    map_cursor_color: str = "yellow",
    map_keep_view: tuple[int, int] | None = None,
    map_header: str | None = None,
    map_footer: str | None = None,
    page: ChatPage | None = None,
    card: Sequence[dict[str, Any]] = (),
) -> int:
    """Draw the map and the GM chat in one frame: beside the map, or below it if ``folded``.

    The entries of a ``card`` lie over the top of the chat for now, without being a part of it.

    With a ``page``, draw that with its own chat instead. Returns how far the chat can be scrolled.
    """
    if page is not None:
        screen.clicks.typing = focused
        limit = render_page_chat(
            screen,
            state,
            page.draw(focused=focused, busy=thinking),
            input_buf=input_buf,
            input_cursor=input_cursor,
            scroll_offset=scroll_offset,
            model=model,
            thinking=thinking,
            spinner_idx=spinner_idx,
            show_reasoning=show_reasoning,
            focused=focused,
            status=status_override,
        )
        screen.refresh()
        return limit
    rdef = rules.define()
    screen.clear()
    screen.clicks.typing = focused
    if folded and (not focused or folded_layout(screen, state, rdef)[0]):
        return _render_folded(
            screen,
            state,
            rdef,
            input_buf=input_buf,
            input_cursor=input_cursor,
            glitter_tick=glitter_tick,
            scroll_offset=scroll_offset,
            busy=f"{_SPINNER[spinner_idx % len(_SPINNER)]} {thinking_text}" if thinking else "",
            show_reasoning=show_reasoning,
            drawing_s=drawing_s,
            focused=focused,
            status=status_override,
            tick=hud_tick,
            art_style=art_style,
            header=map_header,
            footer=map_footer,
            map_options={
                "glyph_mode": glyph_mode,
                "theme": theme,
                "reveal_all": state.god_mode,
                "cursor": map_cursor,
                "cursor_color": map_cursor_color,
                "keep_view": map_keep_view,
            },
        )
    mode, (mx, my, mw, mh), (cx, cy, cw, ch) = compute_chat_layout(screen.width, screen.height)

    screen.clicks.chat = (cx, cy, cw, ch)
    # Left/Top pane: live game map (+ what is around in side mode; the log is in the chat).
    deco = get_active_deco()
    is_tech_deco = deco is not None and deco.theme == "tech"
    # The line around the chat shows the hero's health.
    glows = deco is not None and deco.outer_color == HEALTH
    if mode == "side":
        # The whole level and the header of look mode come first. The panel gets what is left.
        panel_h = mh - hud_rows(mh) - state.current_level().height - 1
        if panel_h < MIN_PANEL_ROWS:
            panel_h = 0
        if map_header is not None:
            screen.put(mx, my, map_header[:mw], "yellow", bold=True)
        map_top = my + (map_header is not None)
        render_map(
            screen,
            state,
            rdef,
            top=map_top,
            left=mx,
            view_height=max(1, mh - hud_rows(mh) - panel_h - map_top),
            view_width=mw,
            glyph_mode=glyph_mode,
            theme=theme,
            reveal_all=state.god_mode,
            cursor=map_cursor,
            cursor_color=map_cursor_color,
            keep_view=map_keep_view,
        )
        if panel_h:
            render_surroundings(
                screen,
                state,
                rdef,
                top=mh - hud_rows(mh) - panel_h,
                left=mx,
                width=mw,
                rows=panel_h - 1,
                deco=deco,
                tick=hud_tick,
            )
            put_rule(
                screen,
                mx,
                mh - hud_rows(mh) - 1,
                ruler_glyph(deco) * mw,
                deco=deco,
                god=state.god_mode,
                tick=hud_tick,
                glow=True,
            )
        render_status(screen, state, rdef, max_width=mw, tick=hud_tick)
        if map_footer is not None:
            screen.put(mx, screen.height - 1, " " * mw, "cyan")
            screen.put(mx, screen.height - 1, map_footer[:mw], "cyan")
        else:
            screen.clicks.look_row = (mx, screen.height - 1, mw)
        put_divider(screen, mw, 0, screen.height, deco, hud_tick, bright=focused)
    else:
        if map_header is not None:
            screen.put(mx, my, map_header[:mw], "yellow", bold=True)
        else:
            render_message_bar(screen, state, max_width=mw)
        if not focused and mh >= 6:
            if map_header is None:
                state.unread_messages = []
            bars = mh >= 9
            map_view_h = max(1, mh - 3 - bars)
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
                cursor=map_cursor,
                cursor_color=map_cursor_color,
                keep_view=map_keep_view,
            )
            stat_line, meta_line = format_status_lines(state, rdef)
            if bars:
                render_vitals(screen, state, rdef, mh - 3, mw, hud_tick)
                render_stats(screen, state, rdef, mh - 2, mw, hud_tick)
                meta_line = meta_without_needs(state.player(), meta_line)
            else:
                screen.put(mx, mh - 2, stat_line[:mw], "white", bold=True)
            if map_footer is not None:
                screen.put(mx, mh - 1, " " * mw, "cyan")
                screen.put(mx, mh - 1, map_footer[:mw], "cyan")
            else:
                screen.put(mx, mh - 1, meta_line[:mw], "cyan")
                screen.clicks.look_row = (mx, mh - 1, mw)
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
                cursor=map_cursor,
                cursor_color=map_cursor_color,
                keep_view=map_keep_view,
            )
        div_y = mh
        if is_tech_deco and deco is not None:
            tag = "[ GM CHAT ]"
            pad = max(0, (screen.width - len(tag)) // 2)
            bar = ("═" * pad + tag + "═" * screen.width)[: screen.width]
            screen.put(
                0,
                div_y,
                bar,
                HEALTH if glows else (deco.inner_color if focused else "grey"),
                bold=focused,
                dim=not focused and not glows,
            )
            edge = "░▒▓▒░   "
            for dx in range(min(8, screen.width)):
                ch_l = edge[(dx - hud_tick) % len(edge)]
                if ch_l != " ":
                    screen.put(dx, div_y, ch_l, deco.outer_color, dim=(ch_l == "░"))
            for dx in range(max(0, screen.width - 8), screen.width):
                ch_r = edge[(dx + hud_tick) % len(edge)]
                if ch_r != " ":
                    screen.put(dx, div_y, ch_r, deco.outer_color, dim=(ch_r == "░"))
        elif deco is not None and is_visual_deco(deco.theme):
            fill = ruler_glyph(deco)
            world = world_theme(deco.theme)
            tag = " GM CHAT ".join(world.frame.caps) if world is not None else {
                "pipboy": "┤ [ GM CHAT ] ├",
                "mojave": "◀━ GM CHAT ━▶",
                "vault": "╟═╣ GM CHAT ╠═╢",
                "ashland": "╢░ GM CHAT ░╟",
                "castle": "╡▌ GM CHAT ▐╞",
            }[deco.theme]
            pad = max(0, (screen.width - len(tag)) // 2)
            bar = (fill * pad + tag + fill * screen.width)[: screen.width]
            screen.put(
                0,
                div_y,
                bar,
                HEALTH if glows else (deco.inner_color if focused else "grey"),
                bold=focused,
                dim=not focused and not glows,
            )
            if world is not None or deco.theme in ("ashland", "castle"):
                put_rule_motion(screen, 0, div_y, screen.width, deco, hud_tick)
            elif deco.theme == "pipboy":
                cycle = max(1, 2 * max(0, screen.width - 1))
                pos = (hud_tick * 2) % cycle
                head = pos if pos < screen.width else cycle - pos
                for dx, gch in ((head, "█"), (head - 1, "▓"), (head + 1, "▓")):
                    if 0 <= dx < screen.width:
                        screen.put(dx, div_y, gch, deco.outer_color, bold=True)
            elif deco.theme == "mojave":
                mid = screen.width // 2
                wave = (hud_tick * 2) % max(1, mid)
                for dx, gch in ((mid - wave, "«"), (mid + wave, "»")):
                    if 0 <= dx < screen.width:
                        screen.put(dx, div_y, gch, deco.outer_color, bold=True)
            else:
                teeth = ("▀", "▄", "▄", "▀")[hud_tick % 4 :] + ("▀", "▄", "▄", "▀")[: hud_tick % 4]
                for dx in range(min(6, screen.width)):
                    screen.put(dx, div_y, teeth[dx % 4], deco.outer_color, bold=True)
                    screen.put(
                        screen.width - 1 - dx,
                        div_y,
                        teeth[(dx + 2) % 4],
                        deco.outer_color,
                        bold=True,
                    )
        else:
            tag = " GM CHAT "
            rule = "." * max(0, (screen.width - len(tag)) // 2)
            screen.put(
                0,
                div_y,
                (rule + tag + "." * screen.width)[: screen.width],
                HEALTH if glows else ("cyan" if focused else "grey"),
                bold=focused,
                dim=not focused and not glows,
            )

    est_ctx = (
        context_tokens
        if context_tokens is not None
        else estimate_model_context_tokens(state, rules, model)
    )
    header_rows = _header_rows(cw, ch, model, offline=state.offline_mode)
    body_top = cy + header_rows
    body_h = max(1, ch - header_rows - 2)
    lines = _wrap_history(
        state,
        cw,
        show_reasoning=show_reasoning,
        art_rows=body_h - 1,  # The caption stays visible together with its picture.
        beside_rows=_beside_art_rows(body_h),
        art_style=art_style,
        frame=current_frame(screen),
        wait=art_wait(screen),
        log=mode == "side",
    )
    max_scroll = max(0, len(lines) - body_h)
    scroll = max(0, min(scroll_offset, max_scroll))
    _render_status_rows(
        screen,
        state,
        cx=cx,
        cy=cy,
        cw=cw,
        budget=budget,
        model=model,
        context_tokens=est_ctx,
        usage_buckets=usage_buckets,
        models_catalog=models_catalog,
        show_reasoning=show_reasoning,
        focused=focused,
        scroll_offset=scroll,
        agy_row=header_rows > (2 if cw >= 52 else 3),
    )
    end = len(lines) - scroll
    start = max(0, end - body_h)
    for i, line in enumerate(lines[start:end]):
        _put_chat_line(screen, state, cx, body_top + i, line, cw, deco, hud_tick)
    if card and body_h > 3:
        shown = copy.copy(state)
        shown.gm_chat_history = list(card)
        over = _wrap_history(
            shown,
            cw,
            art_rows=min(body_h - 2, max(_MIN_INLINE_ART_ROWS, body_h // 2)),
            art_style=art_style,
            frame=current_frame(screen),
            wait=art_wait(screen),
        )[: body_h - 1]
        for i, line in enumerate(over):
            screen.put(cx, body_top + i, " " * cw)
            _put_chat_line(screen, state, cx, body_top + i, line, cw, deco, hud_tick)
        screen.put(cx, body_top + len(over), "─" * cw, "yellow")

    input_y = cy + ch - 2
    if thinking:
        spin = _SPINNER[spinner_idx % len(_SPINNER)]
        screen.put(cx, input_y, f"{spin} {thinking_text}"[:cw], "yellow", bold=True)
    elif focused:
        _draw_input(screen, state, cx, input_y, cw, input_buf, input_cursor, glitter_tick)
    elif input_buf:
        shown = input_buf[-(max(6, cw - 11)) :]
        screen.put(cx, input_y, f"  (draft) {shown}"[:cw], "grey", dim=True)
    else:
        screen.put(cx, input_y, "  (map focused — press / to chat)"[:cw], "grey", dim=True)

    if status_override is not None:
        screen.put(cx, cy + ch - 1, status_override[:cw], "yellow", bold=True)
    elif focused:
        footer = _format_focused_chat_footer(cw, drawing_s=drawing_s)
        screen.put(cx, cy + ch - 1, footer, "cyan")
    else:
        prefix_items = (f"Drawing... {drawing_s}s",) if drawing_s is not None else ()
        footer = format_hint_bar(prefix_items + _CHAT_UNFOCUSED_HINTS, cw, sep="  ")
        screen.put(cx, cy + ch - 1, footer, "grey", dim=True)
    screen.refresh()
    return max_scroll


def _combined_model_catalog(
    agy_catalog: list[tuple[str, str]] | tuple[tuple[str, str], ...],
    settings: dict[str, Any] | None,
    *,
    include_local: bool = True,
) -> list[tuple[str, str]]:
    """Combine discovered local Ollama models (first) and ``agy`` models without duplicates."""
    seen: set[str] = set()
    out: list[tuple[str, str]] = []
    if include_local:
        lai = (settings or {}).get("local_ai")
        host = (
            str(lai.get("host") or DEFAULT_LOCAL_HOST)
            if isinstance(lai, dict)
            else DEFAULT_LOCAL_HOST
        )
        chosen = lai.get("model") if isinstance(lai, dict) else None
        pref = str(chosen or DEFAULT_LOCAL_MODEL)
        for mid, lbl in list_local_model_catalog(host, preferred=pref):
            if mid not in seen:
                seen.add(mid)
                out.append((mid, lbl))
    for mid, lbl in agy_catalog:
        if mid not in seen:
            seen.add(mid)
            out.append((mid, lbl))
    return out


def run_model_picker(
    screen: Screen,
    models: list[tuple[str, str]] | tuple[tuple[str, str], ...],
    current_model: str,
    *,
    role_label: str = "GM",
) -> str | None:
    """Interactive model selector returning chosen ``model_id``, or ``None`` on cancel."""
    catalog = list(models) or list(FALLBACK_MODELS)
    sel = next((i for i, (mid, _) in enumerate(catalog) if mid == current_model), 0)
    offset = tick = 0
    visible: list[tuple[str, str]] = []

    def _draw(t: int) -> None:
        nonlocal offset, visible
        box = render_fairy_frame(
            screen,
            f"Model for {role_label}",
            tick=t,
            motif="tome",
            accent="yellow",
            footer="[UP/DN] select  [ENTER/letter] apply  [ESC] cancel",
        )
        page_size = max(1, min(len(ROW_LETTERS), box.height - 2))
        offset = min(max(offset, sel - page_size + 1), sel)
        visible = catalog[offset : offset + page_size]
        box = box.centered(86)
        now = f"Current: {model_display_name(current_model, catalog)}"
        screen.put(box.left, box.top, now[: box.width], "cyan")
        for idx, (mid, label) in enumerate(visible):
            chosen, active = offset + idx == sel, mid == current_model
            line = (
                f"{'>' if chosen else ' '} {row_letter(idx)}) {label:<28} {mid:<30}"
                f" ({_fmt_k(model_context_window(mid))}){' [active]' if active else ''}"
            )
            color = "yellow" if chosen else ("cyan" if active else "white")
            screen.put(box.left, box.top + 2 + idx, line[: box.width], color, bold=chosen)
        screen.refresh()

    while True:
        key, tick = wait_animated_key(screen, _draw, start_tick=tick)
        key = menu_key(key)
        if key == "ESC":
            return None
        if key == "DOWN":
            sel = (sel + 1) % len(catalog)
        elif key == "UP":
            sel = (sel - 1) % len(catalog)
        elif key in ("ENTER", " "):
            return catalog[sel][0]
        elif (idx := letter_row(key)) is not None:
            if idx < len(visible):
                return visible[idx][0]


def _resolve_model_alias(
    target_role: str,
    raw_model: str,
    settings: dict[str, Any] | None,
) -> str:
    low = raw_model.strip().lower()
    if low == "local":
        lai = (settings or {}).get("local_ai")
        chosen = lai.get("model") if isinstance(lai, dict) else None
        pref = str(chosen or DEFAULT_LOCAL_MODEL)
        return format_local_model_id(pref)
    if low == "agy":
        ref_role = "gm" if target_role == "all" else target_role
        return str((ROLE_DEFAULTS.get(ref_role) or ROLE_DEFAULTS["gm"])["model"])
    return raw_model.strip()


def _apply_role_model_change(
    state: GameState,
    role: str,
    new_model: str,
    old_gm_model: str,
    settings: dict[str, Any] | None,
    status_cache: AgyStatusCache | None,
    catalog: list[tuple[str, str]],
) -> str:
    """Assign ``new_model`` to ``role`` (or all ``TEXT_ROLES`` when ``role == 'all'``)."""
    resolved = _resolve_model_alias(role, new_model, settings)
    if role in IMAGE_ROLES and is_local_model(resolved):
        _append_chat(
            state,
            "gm",
            f"Cannot assign local LLM ({resolved}) to image role '{role}'; "
            "agy is required for illustrations.",
            kind="system",
        )
        return old_gm_model
    targets = TEXT_ROLES if role == "all" else (role,)
    new_gm = old_gm_model
    if settings is not None:
        roles = settings.setdefault("roles", {})
        if isinstance(roles, dict):
            for rname in targets:
                rcfg = roles.setdefault(rname, {})
                if isinstance(rcfg, dict):
                    if role == "all" and new_model.strip().lower() == "agy":
                        rcfg["model"] = str(ROLE_DEFAULTS[rname]["model"])
                    else:
                        rcfg["model"] = resolved
                if rname == "gm":
                    new_gm = str(rcfg["model"]) if isinstance(rcfg, dict) else resolved
        settings["model_preset"] = match_model_preset(settings)
        save_settings(settings)
    elif role in ("gm", "all"):
        new_gm = resolved

    if (
        new_gm != old_gm_model
        and model_quota_group(new_gm)[0] != model_quota_group(old_gm_model)[0]
    ):
        state.gm_conversation_id = None
        state.gm_last_usage = {}
    if status_cache is not None and not state.offline_mode and not is_local_model(new_gm):
        status_cache.refresh_async(force=True)
    if role == "all":
        lbl = "default agy models" if new_model.strip().lower() == "agy" else resolved
        _append_chat(
            state,
            "gm",
            f"Switched all text aspects ({', '.join(TEXT_ROLES)}) to {lbl}.",
            kind="system",
        )
    else:
        _append_chat(
            state,
            "gm",
            f"Switched the model for {role_label(role)} to "
            f"{model_display_name(resolved, catalog)} ({resolved}).",
            kind="system",
        )
    if is_local_model(resolved):
        lai = (settings or {}).get("local_ai")
        host = (
            str(lai.get("host") or DEFAULT_LOCAL_HOST)
            if isinstance(lai, dict)
            else DEFAULT_LOCAL_HOST
        )
        tag = strip_local_prefix(resolved)
        ok, pulled, _ = check_ollama_health(host, timeout_s=0.6)
        if not ok:
            _append_chat(
                state,
                "gm",
                f"Warning: Ollama is not running at {host}. "
                f"Run 'python3 tools/dev.py local-ai --model {tag}' first, "
                "or switch back with '/model agy'.",
                kind="system",
            )
        elif not any(
            m.lower() == tag.lower()
            or m.lower() == f"{tag.lower()}:latest"
            or m.lower().split(":", 1)[0] == tag.lower()
            for m in pulled
        ):
            _append_chat(
                state,
                "gm",
                f"Warning: '{tag}' is not pulled yet. "
                f"Run 'ollama pull {tag}' (or 'python3 tools/dev.py local-ai --model {tag}').",
                kind="system",
            )
    return new_gm


def _apply_model_change(
    state: GameState,
    new_model: str,
    old_model: str,
    settings: dict[str, Any] | None,
    status_cache: AgyStatusCache | None,
    catalog: list[tuple[str, str]],
) -> str:
    return _apply_role_model_change(
        state, "gm", new_model, old_model, settings, status_cache, catalog
    )


def _send_with_spinner(
    screen: Screen,
    state: GameState,
    text: str,
    rules: RulesInterface,
    *,
    provider: AIProvider | None,
    budget: BudgetManager | None,
    model: str,
    view: ChatScroll,
    on_cancel: Callable[[], None] | None,
    context_tokens: int,
    glyph_mode: str,
    theme: str,
    usage_buckets: dict[str, dict[str, Any]] | None,
    models_catalog: list[tuple[str, str]] | None,
    show_reasoning: bool,
    can_illustrate: bool,
    can_draw: bool = True,
    picture_status: str = "",
    can_walk: bool = False,
    folded: bool = False,
    art_style: str = "blocks",
    handover: bool = False,
    last_run: dict[str, Any] | None = None,
    job: Callable[[], dict[str, Any]] | None = None,
    open_item: dict[str, Any] | None = None,
    page: ChatPage | None = None,
    music_now: str | None = None,
    any_key_cancels: bool = False,
) -> dict[str, Any]:
    """Send ``text`` to the GM, or run ``job``, while the chat shows that it thinks."""
    if (
        provider is None
        or state.offline_mode
        or (text.strip().startswith("/") and text.strip().lower() != "/comment")
    ):
        return send_chat_message(
            state,
            text,
            rules,
            provider=provider,
            budget=budget,
            model=model,
            show_reasoning=show_reasoning,
            open_item=open_item,
        )

    done_box: dict[str, Any] = {"error": None, "result": {}}
    # An earlier ESC leaves the backend cancelled, which would reject every later call.
    reset_cancel = getattr(provider, "reset_cancel", None)
    if callable(reset_cancel):
        reset_cancel()

    def _worker() -> None:
        try:
            if job is not None:
                done_box["result"] = job()
                return
            done_box["result"] = send_chat_message(
                state,
                text,
                rules,
                provider=provider,
                budget=budget,
                model=model,
                show_reasoning=show_reasoning,
                can_illustrate=can_illustrate,
                can_draw=can_draw,
                picture_status=picture_status,
                can_walk=can_walk,
                handover=handover,
                last_run=last_run,
                open_item=open_item,
                music_now=music_now,
            )
        except BaseException as exc:
            done_box["error"] = exc

    thread = threading.Thread(target=_worker, name="udom-gm-chat", daemon=True)
    thread.start()
    poll_fn = getattr(screen, "poll_key", None)
    idx = 0
    while thread.is_alive():
        view.follow(state)
        view.limit = render_gm_chat(
            screen,
            state,
            rules,
            scroll_offset=view.offset,
            budget=budget,
            model=model,
            thinking=True,
            thinking_text=_PLAYING if any_key_cancels else _THINKING,
            spinner_idx=idx,
            context_tokens=context_tokens,
            glyph_mode=glyph_mode,
            theme=theme,
            usage_buckets=usage_buckets,
            models_catalog=models_catalog,
            show_reasoning=show_reasoning,
            focused=True,
            folded=folded,
            art_style=art_style,
            page=page,
        )
        idx += 1
        key = poll_key_or_art(poll_fn, 120)[0] if callable(poll_fn) else None
        if not callable(poll_fn):
            time.sleep(0.12)
        wheeled = key is not None and view.wheel(key)
        if any_key_cancels and key is not None and not wheeled:
            key = "ESC"
            done_box["cancelled"] = True
        if key == "ESC" and on_cancel is not None:
            on_cancel()
            done_box["cancelled"] = True
    thread.join()
    if callable(reset_cancel):
        reset_cancel()
    if done_box.get("cancelled"):
        return {**done_box["result"], "cancelled": True}
    return done_box["result"]


_NUMPAD_MOVE_KEYS: frozenset[str] = frozenset("123456789")
# Orders that take one turn and stay in the pack. All others need a view of the map.
_PAGE_ORDERS = frozenset({"equip", "unequip", "use", "drink", "drop"})


def _runs_on_page(order: Order) -> bool:
    return all(o.kind in _PAGE_ORDERS for o in (order.queue or (order,)))


def _hostile_ids(state: GameState, rules: RulesInterface) -> set[int]:
    return {e["id"] for e in in_sight(state, rules.define()) if e.get("hostile")}


def _sale_steps(order: Order) -> list[Order]:
    return [o for o in (order, *order.queue) if o.kind == "sell_many"]


def _sale_question(state: GameState, order: Order, rules: RulesInterface) -> str:
    """Return what to ask before ``order`` sells several items, or an empty string."""
    sale = next(iter(_sale_steps(order)), None)
    merchant = state.entities.get(sale.entity_id or 0) if sale is not None else None
    if sale is None or merchant is None:
        return ""
    player = state.player()
    prices = {
        i: price
        for i in sale.items
        if i in player.inventory and (price := sell_price(state, state.entities.require(i), rules))
    }
    if len(prices) < 2:
        return ""
    rdef = rules.define()
    sections = pack_sections(state, player, rdef, item_filter=lambda e: e.id in prices)
    piles = [pile for _, _, part in sections for pile in part]
    if len(piles) <= _MAX_NAMED_GOODS:
        parts = [p[0].name + (f" x{len(p)}" if len(p) > 1 else "") for p in piles]
    else:
        parts = [f"{name} ({sum(map(len, part))})" for name, _, part in sections]
    money = stat_name(rdef, "gold").lower()
    return (
        f"Sell {len(prices)} items to {merchant.name} for about {sum(prices.values())} {money}? "
        f"{', '.join(parts)}. ENTER sells, ESC cancels."
    )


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
    settings: dict[str, Any] | None = None,
    status_cache: AgyStatusCache | None = None,
    illustrator: Illustrator | None = None,
    draft_buf: list[str] | None = None,
    input_history: list[str] | None = None,
    cursor_glitter_gen: CursorGlitterGenerator | None = None,
    flavor_model: str | None = None,
    autopilot: Autopilot | None = None,
    walk: WalkFn | None = None,
    universe_sync: Any = None,
    view: ChatScroll | None = None,
    page: ChatPage | None = None,
    music: MusicDesk | None = None,
) -> str | None:
    """Run the docked GM chat session loop while keeping the live map visible.

    ``walk`` carries out autopilot orders. Without it the GM can't move the hero.
    With a ``page``, the chat runs there until the player leaves it. If the item is gone or the
    map matters, the page is closed and the chat goes on beside the map.
    """
    illustrator = illustrator or Illustrator(provider, budget)
    poll_fn = getattr(screen, "poll_key", None)
    buf = draft_buf if draft_buf is not None else []
    editor = LineEditor(buf=buf, history=input_history if input_history is not None else [])
    editor.seed_history(
        str(m.get("text", "")) for m in state.gm_chat_history if m.get("role") == "user"
    )
    view = view or ChatScroll()
    unconfirmed: Order | None = None  # A sale that waits for the player's yes.
    active_model = model
    show_reasoning = bool((settings or {}).get("show_reasoning", False))
    # Saved settings know the sided chat as "pinned".
    folded = not (settings or {}).get("gm_chat_pinned", True)
    auto_art = bool((settings or {}).get("auto_illustrate_mentions", True))
    art_style = str((settings or {}).get("art_style", "blocks"))
    glitter_gen = cursor_glitter_gen or CursorGlitterGenerator(provider, budget)
    from udom.engine.universe import why_nothing_new

    if not why_nothing_new(state, rules, settings or {}):
        glitter_gen.ensure_started(state, rules.define(), model=flavor_model)
    est_ctx = estimate_model_context_tokens(state, rules, active_model)
    if status_cache is not None and provider is not None and not state.offline_mode:
        status_cache.refresh_async()

    def _close_page() -> None:
        nonlocal page
        if page is not None:
            page.closed = True
            page = None

    def _tell(words: str) -> None:
        """Say in the chat why the hero stopped."""
        _append_chat(state, "gm", words, kind="chat")
        view.offset = 0

    def _walk(order: Order) -> str:
        """Carry out ``order``, and return the closing words."""
        assert walk is not None
        if not _runs_on_page(order):
            _close_page()
        known = _hostile_ids(state, rules) if page is not None else set()

        illustrator.show_graves(state, rules.define(), show=auto_art, always=page is None)

        def _draw(status: str) -> None:
            buckets, models = (
                status_cache.snapshot() if status_cache is not None else ({}, list(FALLBACK_MODELS))
            )
            if auto_art and page is None and _art_fits():
                illustrator.illustrate_log(state, rules.define())
            view.follow(state)
            view.limit = render_gm_chat(
                screen,
                state,
                rules,
                scroll_offset=view.offset,
                budget=budget,
                model=active_model,
                context_tokens=est_ctx,
                glyph_mode=glyph_mode,
                theme=theme,
                usage_buckets=buckets,
                models_catalog=models,
                show_reasoning=show_reasoning,
                focused=True,
                folded=folded,
                status_override=status,
                art_style=art_style,
                page=page,
            )

        words = walk(order, _draw)
        # The answer goes beside the grave if the creature is dead now.
        illustrator.show_graves(state, rules.define(), show=auto_art, always=page is None)
        if page is not None and state.alive and _hostile_ids(state, rules) - known:
            _close_page()
        if autopilot is not None:
            rdef = rules.define()
            life = stat_name(rdef, str(rdef.get("life_stat", "hp")))
            facts = run_facts(autopilot.report(state, rdef), life)
            words += f" [{facts}]" if words and facts else ""
        return words

    def _obey(order: Order) -> bool:
        """Carry out the player's order. Return whether it broke off, so that he takes over."""
        words = _walk(order)
        broke_off = autopilot is not None and autopilot.broke_off
        if words and broke_off:
            _tell(words)
        elif words:
            _append_chat(state, "gm", words, kind="chat")
        view.offset = 0
        if broke_off:
            _close_page()
        return broke_off

    def _play(goal: str) -> bool:
        """Let the GM play the hero until the goal, a key or a problem ends it.

        Returns whether the player has to take over on the map.
        """
        cfg = ((settings or {}).get("roles") or {}).get("autopilot") or {}
        play_model = str(cfg.get("model") or active_model)
        if play_model == MODEL_OFF:
            words = "The autopilot has no AI model: Off is set for it in Settings (=)."
            _append_chat(state, "gm", words, kind="system")
            return False
        no_ai = provider is None or state.offline_mode
        if no_ai or walk is None or autopilot is None:
            words = "The GM needs an AI model to play for you, and none is available now."
            _append_chat(state, "gm", words, kind="system")
            return False
        game = SelfPlay(state, rules, goal)
        over = game.finished()
        if over:
            _append_chat(state, "gm", f"{over} There is nothing to do.", kind="system")
            return False
        _close_page()
        start = f"Autopilot on: {game.goal.text}. Any key stops it."
        _append_chat(state, "gm", start, kind="system")
        while not over:
            view.offset = 0
            if budget is not None and not budget.can_spend("autopilot"):
                over = "The calls for the autopilot are used up."
                break
            buckets, models = (
                status_cache.snapshot() if status_cache is not None else ({}, list(FALLBACK_MODELS))
            )
            answer = _send_with_spinner(
                screen,
                state,
                "",
                rules,
                provider=provider,
                budget=budget,
                model=play_model,
                view=view,
                on_cancel=on_cancel,
                context_tokens=est_ctx,
                glyph_mode=glyph_mode,
                theme=theme,
                usage_buckets=buckets,
                models_catalog=models,
                show_reasoning=show_reasoning,
                can_illustrate=False,
                folded=folded,
                art_style=art_style,
                job=partial(game.decide, provider, budget, play_model),
                any_key_cancels=True,
            )
            if answer.get("cancelled"):
                over = "You took over."
                break
            decision = answer.get("decision") or Decision(error="no answer")
            if decision.error:
                over = game.call_failed(decision.error)
                continue
            if decision.thought:
                _append_chat(state, "gm", decision.thought, kind="chat", aloud=False)
            if decision.goal_reached and game.goal.kind == "free":
                over = f"Goal reached: {game.goal.text}."
                break
            order, problem = parse_order_from_ai(state, rules.define(), decision.steps)
            outcome = ""
            if order is not None:
                outcome = without_question(_walk(order))
                if not state.alive:
                    return True
                if autopilot.last_report.get("reason") == "user_interrupt":
                    over = "You took over."
            if problem is not None:
                outcome = f"{outcome} Refused: {problem}".strip()
            stuck = game.record(decision, outcome)
            over = over or game.finished() or stuck
        _tell(game.summary(over))
        if status_cache is not None:
            status_cache.refresh_async()
        return True

    def _art_fits() -> bool:
        if folded:
            return chat_shows_pictures(screen, state, rules.define(), folded=True)
        return _body_rows() - 1 >= _MIN_INLINE_ART_ROWS

    def _body_rows() -> int:
        if page is not None:
            return max(1, screen.height // 2)
        if folded:
            rows = folded_layout(screen, state, rules.define())[0] - 2
            if rows > 0:
                return rows
        return _chat_body_rows(screen, active_model, offline=state.offline_mode)

    while True:
        if not state.alive:
            return
        if illustrator.collect(state):
            view.offset = 0
        if page is not None and not page.refresh():
            _close_page()
        view.follow(state)
        glitter_gen.collect(state)
        usage_buckets, catalog = (
            status_cache.snapshot() if status_cache is not None else ({}, list(FALLBACK_MODELS))
        )
        view.limit = render_gm_chat(
            screen,
            state,
            rules,
            input_buf=editor.text,
            input_cursor=editor.cursor,
            scroll_offset=view.offset,
            budget=budget,
            model=active_model,
            context_tokens=est_ctx,
            glyph_mode=glyph_mode,
            theme=theme,
            usage_buckets=usage_buckets,
            models_catalog=catalog,
            show_reasoning=show_reasoning,
            drawing_s=illustrator.elapsed_s if illustrator.pending else None,
            focused=True,
            folded=folded,
            art_style=art_style,
            page=page,
        )
        art_entry = _latest_art(state)
        if page is None and illustrator.unseen and art_entry is not None and not buf:
            illustrator.unseen = False
            if not _art_fits():
                key = view_illustration(screen, art_entry, art_style=art_style)
                # Keep a letter typed just as the picture opened.
                if len(key) == 1 and key.isprintable() and key != " ":
                    editor.insert(key)
                continue
        moving = has_moving_art(screen, state)
        anim_screen = bool(getattr(screen, "supports_animation", False))
        waiting = (
            illustrator.pending
            or glitter_gen.pending
            or (illustrator.watching and anim_screen)
        )
        if (waiting or moving or anim_screen) and callable(poll_fn):
            wait_ms = GLITTER_FRAME_MS if anim_screen else 250
            if moving:
                wait_ms = min(wait_ms, ART_FRAME_MS)
            polled, _ = poll_key_or_art(poll_fn, wait_ms)
            if polled is None:
                continue
            key = polled
        else:
            key = screen.get_key()
        if unconfirmed is not None:
            typed = editor.text.strip().lower()
            if key == "ENTER":
                order, unconfirmed = unconfirmed, None
                if typed in ("", "y", "yes"):
                    editor.clear()
                    if _obey(order):
                        return None
                    continue
            elif key in ("ESC", "\t") or (not editor.buf and key in _NUMPAD_MOVE_KEYS):
                merchant_id = next((o.entity_id for o in _sale_steps(unconfirmed)), None)
                unconfirmed = None
                _append_chat(state, "gm", "Nothing sold.", kind="system", npc=merchant_id)
                view.offset = 0
                if key == "ESC":
                    editor.clear()
                    continue
        if key == "\\" and page is None and not editor.buf:
            folded = not folded
            view.offset = 0
            if settings is not None:
                settings["gm_chat_pinned"] = not folded
                save_settings(settings)
            continue
        if key == "\t":
            return
        if key == "ESC":
            if editor.buf:
                editor.clear()
                continue
            return None
        if page is None and not editor.buf and key in _NUMPAD_MOVE_KEYS:
            return key
        if key == "ENTER":
            msg = editor.text.strip()
            editor.clear()
            if not msg:
                continue
            editor.record_history(msg)
            msg, unclear = complete_command(msg)
            if unclear:
                _append_chat(state, "user", msg, kind="chat")
                _append_chat(state, "gm", unclear, kind="system")
                view.offset = 0
                continue

            parts = msg.split()
            low_cmd = parts[0].lower()
            if low_cmd == "/model":
                _append_chat(state, "user", msg, kind="chat")
                args = parts[1:]
                if args and args[0].lower() in ("roles", "status", "list"):
                    _append_chat(state, "gm", format_role_models(settings), kind="system")
                    view.offset = 0
                    continue
                if args and args[0].lower() in RETIRED_ROLES:
                    words = f"There is no task '{args[0]}' any more. /model roles lists them all."
                    _append_chat(state, "gm", words, kind="system")
                    view.offset = 0
                    continue
                valid_aspects = set(ROLES) | {"all"}
                if args and args[0].lower() in valid_aspects:
                    target_role = args[0].lower()
                    chosen_raw = args[1].strip() if len(args) >= 2 else ""
                else:
                    target_role = "gm"
                    chosen_raw = args[0].strip() if args else ""
                include_local = target_role not in IMAGE_ROLES
                merged_catalog = _combined_model_catalog(
                    catalog, settings, include_local=include_local
                )
                if chosen_raw:
                    new_m = chosen_raw
                else:
                    roles_map = (settings or {}).get("roles") or {}
                    cur_cfg = (
                        roles_map.get(target_role)
                        if isinstance(roles_map, dict)
                        and isinstance(roles_map.get(target_role), dict)
                        else {}
                    )
                    cur_role_model = (
                        active_model
                        if target_role in ("gm", "all")
                        else str(
                            cur_cfg.get(
                                "model",
                                (ROLE_DEFAULTS.get(target_role) or {}).get("model", ""),
                            )
                        )
                    )
                    lbl = (
                        "All Text"
                        if target_role == "all"
                        else role_label(target_role)
                    )
                    picked = run_model_picker(
                        screen, merged_catalog, cur_role_model, role_label=lbl
                    )
                    new_m = picked or ""
                if new_m:
                    active_model = _apply_role_model_change(
                        state,
                        target_role,
                        new_m,
                        active_model,
                        settings,
                        status_cache,
                        merged_catalog,
                    )
                view.offset = 0
                continue

            if low_cmd in ("/reasoning", "/think"):
                _append_chat(state, "user", msg, kind="chat")
                if len(parts) >= 2 and parts[1].lower() in ("on", "true", "1"):
                    show_reasoning = True
                elif len(parts) >= 2 and parts[1].lower() in ("off", "false", "0"):
                    show_reasoning = False
                else:
                    show_reasoning = not show_reasoning
                if settings is not None:
                    settings["show_reasoning"] = show_reasoning
                    save_settings(settings)
                state_lbl = "ON" if show_reasoning else "OFF"
                _append_chat(
                    state,
                    "gm",
                    f"Model reasoning view is now {state_lbl}.",
                    kind="system",
                )
                view.offset = 0
                continue

            if low_cmd == "/autoart":
                _append_chat(state, "user", msg, kind="chat")
                if len(parts) >= 2 and parts[1].lower() in ("on", "true", "1"):
                    auto_art = True
                elif len(parts) >= 2 and parts[1].lower() in ("off", "false", "0"):
                    auto_art = False
                else:
                    auto_art = not auto_art
                if settings is not None:
                    settings["auto_illustrate_mentions"] = auto_art
                    save_settings(settings)
                state_lbl = "ON" if auto_art else "OFF"
                _append_chat(
                    state,
                    "gm",
                    f"Auto-illustrate mentioned creatures/items is now {state_lbl}.",
                    kind="system",
                )
                view.offset = 0
                continue

            if low_cmd == "/deco":
                _append_chat(state, "user", msg, kind="chat")
                arg = normalize_deco_name(parts[1]) if len(parts) >= 2 else ""
                borders = all_deco_themes()
                if arg in borders:
                    chosen = arg
                else:
                    cur = normalize_deco_name((settings or {}).get("deco_theme", "auto"))
                    idx = (borders.index(cur) + 1) % len(borders) if cur in borders else 0
                    chosen = borders[idx]
                if settings is not None:
                    settings["deco_theme"] = chosen
                    save_settings(settings)
                active_deco = resolve_world_deco(
                    state,
                    setting=chosen,
                    color_theme=str((settings or {}).get("theme", DEFAULT_THEME)),
                )
                set_active_deco(active_deco)
                _append_chat(
                    state,
                    "gm",
                    f"Decoration theme set to {deco_label(chosen)} "
                    f"(active: {deco_label(active_deco.theme)}, "
                    f"{active_deco.inner_color}/{active_deco.outer_color}).",
                    kind="system",
                )
                view.offset = 0
                continue

            if low_cmd in ("/pixelart", "/artstyle"):
                _append_chat(state, "user", msg, kind="chat")
                arg = parts[1].lower() if len(parts) >= 2 else ""
                if arg in ("on", "true", "1", "pixel", "blocks", "block"):
                    art_style = "blocks"
                elif arg in ("off", "false", "0", "ascii"):
                    art_style = "ascii"
                else:
                    art_style = "ascii" if art_style == "blocks" else "blocks"
                if settings is not None:
                    settings["art_style"] = art_style
                    save_settings(settings)
                state_lbl = "ON" if art_style == "blocks" else "OFF (classic ASCII)"
                _append_chat(
                    state,
                    "gm",
                    f"Half-block pixel art is now {state_lbl}.",
                    kind="system",
                )
                view.offset = 0
                continue

            if low_cmd == "/draw":
                _append_chat(state, "user", msg, kind="chat")
                fresh = len(parts) >= 2 and parts[1].lower() == "new"
                subject = " ".join(parts[2:] if fresh else parts[1:])
                illustrator.request(
                    state, rules.define(), subject or scene_subject(state), fresh=fresh
                )
                view.offset = 0
                continue

            if low_cmd in ("/web", "/import"):
                _append_chat(state, "user", msg, kind="chat")
                rest = msg[len(low_cmd) :].strip()
                if low_cmd == "/web":
                    illustrator.make_web_prompt(state, rules.define(), rest)
                else:
                    illustrator.import_web_sheet(state, rules.define(), rest)
                view.offset = 0
                continue

            if low_cmd == "/music":
                _append_chat(state, "user", msg, kind="chat")
                text = (
                    music.command(msg[len(low_cmd) :])
                    if music is not None
                    else "There is no way to play music here."
                )
                _append_chat(state, "gm", text, kind="system")
                view.offset = 0
                continue

            if low_cmd == "/view":
                art_entry = _latest_art(state)
                if art_entry is not None:
                    view_illustration(screen, art_entry, art_style=art_style)
                else:
                    _append_chat(
                        state, "gm", "No illustrations yet. Try /draw <subject>.", kind="system"
                    )
                view.offset = 0
                continue

            if low_cmd in ("/save-universe", "/universe"):
                from udom.engine.universe import save_universe

                _append_chat(state, "user", msg, kind="chat")
                rest = msg[len(low_cmd) :].strip()
                if rest.lower() == "sync":
                    if universe_sync is not None:
                        universe_sync.start()
                        reply = f"Universe git sync started ({universe_sync.status})."
                    else:
                        reply = "Universe git sync is unavailable (offline or not a git install)."
                    _append_chat(state, "gm", reply, kind="system")
                    view.offset = 0
                    continue
                saved = save_universe(
                    state,
                    rules.define(),
                    name=rest or None,
                    gallery_dir=illustrator._gallery_dir,
                )
                sync_note = ""
                if universe_sync is not None:
                    universe_sync.start()
                    sync_note = " Syncing to git..."
                c = saved["counts"]
                _append_chat(
                    state,
                    "gm",
                    f"Saved universe '{saved['name']}' "
                    f"({c['creatures']} foes, {c['items']} items, "
                    f"{c['maps']} maps, {c['pictures']} pics).{sync_note} "
                    f"Reuse with `udom --universe {saved['universe_id']}` or [u] in Genesis.",
                    kind="system",
                )
                view.offset = 0
                continue

            if low_cmd == "/autopilot" and parts[1:2] and parts[1].lower() in ("go", "start"):
                _append_chat(state, "user", msg, kind="chat")
                if _play(" ".join(parts[2:])):
                    return None
                view.offset = 0
                continue

            if low_cmd == "/library":
                args = [p.lower() for p in parts[1:]]
                sync = illustrator.sync
                if args[:1] == ["share"] and args[1:2] in (["on"], ["off"]):
                    share = args[1] == "on"
                    if settings is not None:
                        settings["share_pictures"] = share
                        save_settings(settings)
                    if sync is not None:
                        sync.share = share
                if args and sync is not None:
                    sync.start()
                if args:
                    text = illustrator.sync_summary()
                else:
                    text = f"{illustrator.library_summary()}\n"
                    text += illustrator.status(state, rules.define())
                _append_chat(state, "gm", text, kind="system")
                view.offset = 0
                continue

            order = None
            if walk is not None and autopilot is not None:
                if page is not None:
                    order = parse_item_order(state, rules.define(), msg, page.item)
                # On a page "it" is that item, but the parser would look for one on the floor.
                if order is None and not (page is not None and refers_to_it(msg)):
                    order = autopilot.parse(state, rules.define(), msg)
            if order is not None:
                _append_chat(state, "user", msg, kind="chat")
                if _obey(order):
                    return None
                est_ctx = estimate_model_context_tokens(state, rules, active_model)
                continue
            if walk is not None and state.offline_mode and looks_like_order(msg):
                _append_chat(state, "user", msg, kind="chat")
                _append_chat(state, "gm", "I can't see that from here. What next?", kind="chat")
                view.offset = 0
                continue

            open_item = page.subject() if page is not None else None
            ask = partial(
                _send_with_spinner,
                screen,
                state,
                msg,
                rules,
                provider=provider,
                budget=budget,
                view=view,
                on_cancel=on_cancel,
                context_tokens=est_ctx,
                glyph_mode=glyph_mode,
                theme=theme,
                usage_buckets=usage_buckets,
                models_catalog=catalog,
                show_reasoning=show_reasoning,
                can_illustrate=page is None and illustrator.can_show(state),
                can_draw=not illustrator.unavailable_reason(state),
                picture_status=illustrator.status(state, rules.define()) if page is None else "",
                can_walk=walk is not None,
                folded=folded,
                art_style=art_style,
                last_run=autopilot.last_report if autopilot is not None else None,
                open_item=open_item,
                page=page,
                music_now=music.now() if music is not None else None,
            )
            result = ask(model=active_model)

            def _order_in(answer: dict[str, Any]) -> tuple[Order | None, OrderError | None]:
                raw = answer.get("autopilot")
                if not walk or not raw:
                    return None, None
                return parse_order_from_ai(state, rules.define(), raw)

            order, problem = _order_in(result)
            if (
                order is None
                and problem is not None
                and problem.repairable
                and provider is not None
                and not result.get("cancelled")
            ):
                fixed = ask(
                    model=active_model,
                    job=partial(
                        repair_order,
                        state,
                        msg + item_note(open_item),
                        result["autopilot"],
                        str(problem),
                        rules,
                        provider=provider,
                        budget=budget,
                        model=active_model,
                    ),
                )
                if fixed.get("cancelled"):
                    result["cancelled"] = True
                elif fixed.get("autopilot"):
                    order, problem = _order_in(fixed)
            if (
                order is None
                and (result.get("autopilot") or result.get("only_words"))
                and not result.get("cancelled")
            ):
                stronger = handover_model(provider, active_model)
                if stronger:
                    why = f" ({problem.reason.rstrip('.')})" if problem is not None else ""
                    _append_chat(
                        state,
                        "gm",
                        f"The local model couldn't turn that into an action{why}. "
                        f"Asking {stronger}.",
                        kind="system",
                    )
                    result = ask(model=stronger, handover=True)
                    order, problem = _order_in(result)
            if result.get("music") and music is not None:
                _append_chat(state, "gm", music.obey(result["music"]), kind="system")
            if result.get("illustration"):
                illustrator.request(
                    state, rules.define(), str(result["illustration"]), explain=False
                )
            if auto_art and page is None:
                combined = f"{msg}\n{result.get('reply', '')}"
                illustrator.illustrate_mentions(
                    state,
                    rules.define(),
                    combined,
                    max_shown=2,
                    allow_draw=(not bool(result.get("illustration"))),
                )
            if status_cache is not None and provider is not None and not state.offline_mode:
                status_cache.refresh_async()
            if walk is not None and result.get("autopilot"):
                if problem is not None:
                    failed = "" if order is not None else "Autopilot can't do that: "
                    _append_chat(state, "gm", f"{failed}{problem}", kind="system")
                question = _sale_question(state, order, rules) if order is not None else ""
                if question:
                    unconfirmed = order
                    _append_chat(state, "gm", question, kind="system")
                elif order is not None and _obey(order):
                    return None
            view.offset = 0
            est_ctx = estimate_model_context_tokens(state, rules, active_model)
        elif key == "\x0c":  # Ctrl+L: snap scroll to latest line
            view.offset = 0
        elif editor.handle_key(key):
            continue
        elif view.wheel(key):
            continue
        elif key in ("CTRL_UP", "CTRL_DOWN"):
            view.move(1 if key == "CTRL_UP" else -1)
        elif key in ("PGUP", "PGDN"):
            half_page = max(1, _body_rows() // 2)
            view.move(half_page if key == "PGUP" else -half_page)
        elif len(key) == 1 and key.isprintable():
            editor.insert(key)
