"""Docked split-pane Game Master ('agy' session) chat with colored block meters."""

from __future__ import annotations

import textwrap
import threading
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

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
from udom.ai.provider import AIProvider
from udom.config import save_settings
from udom.gm.chat import (
    _append_chat,
    _fmt_k,
    estimate_context_tokens,
    pack_chat_context,
    send_chat_message,
)
from udom.gm.illustrator import Illustrator, scene_subject
from udom.rules.client import RulesInterface
from udom.ui.art import ArtRow, render_art
from udom.ui.screen import Screen
from udom.ui.views.console import console_height, console_rows, render_console
from udom.ui.views.log import render_message_bar
from udom.ui.views.map import render_map
from udom.ui.views.status import render_status

if TYPE_CHECKING:
    from udom.engine.game import GameState

_SPINNER = "|/-\\"
# Below this pane height an inline picture is too small to recognize.
_MIN_INLINE_ART_ROWS = 14

ChatLine = tuple[str | ArtRow, str, bool, bool]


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
) -> int:
    """Render header + colored ``agy``-style status bars. Returns row count consumed."""
    max_x = cx + cw
    mode_badge = "[GOD]" if state.god_mode else "[GAMER]"
    mode_color = "magenta" if state.god_mode else "cyan"
    conv_short = state.gm_conversation_id[:6] if state.gm_conversation_id else "new"
    think_badge = "[Think:ON]" if show_reasoning else "[Think:off]"
    think_color = "magenta" if show_reasoning else "grey"

    title = f"Game Master ({conv_short})"
    title_clip = title[: max(6, cw - len(mode_badge) - len(think_badge) - 2)]
    screen.put(cx, cy, title_clip, "yellow", bold=True)
    right_w = len(mode_badge) + len(think_badge) + 1
    if cw > right_w + 10:
        screen.put(cx + cw - right_w, cy, think_badge, think_color, bold=show_reasoning)
        screen.put(cx + cw - len(mode_badge), cy, mode_badge, mode_color, bold=True)
    elif cw > len(mode_badge) + 2:
        screen.put(cx + cw - len(mode_badge), cy, mode_badge, mode_color, bold=True)

    # Compute context utilization metrics.
    win = model_context_window(model)
    last_usage = state.gm_last_usage or (budget.last_usage if budget is not None else {})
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
        if bucket is not None:
            q_frac = float(bucket.get("remaining_fraction", 0.0))
            q_pct = max(0, min(100, int(round(q_frac * 100))))
            reset = format_reset_countdown(str(bucket.get("reset_time", "")))
            suffix = f" {q_pct}% {reset}".rstrip()
            _draw_block_meter(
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
        else:
            lbl = f"{group_name} 5h offline" if state.offline_mode else f"{group_name} 5h ..."
            _draw_segment(screen, px, cy + 1, lbl, "grey", dim=True, max_x=max_x)
        return 2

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
    if bucket is not None:
        q_frac = float(bucket.get("remaining_fraction", 0.0))
        q_pct = max(0, min(100, int(round(q_frac * 100))))
        reset = format_reset_countdown(str(bucket.get("reset_time", "")))
        suffix = f" {q_pct}% {reset}".rstrip()
        _draw_block_meter(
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
    else:
        lbl = f"{group_name} 5h offline" if state.offline_mode else f"{group_name} 5h ..."
        _draw_segment(screen, cx, cy + 2, lbl, "grey", dim=True, max_x=max_x)
    return 3


def _wrap_history(
    state: GameState,
    width: int,
    *,
    show_reasoning: bool = False,
    art_rows: int = 0,
) -> list[ChatLine]:
    """Return ``(text, color, bold, dim)`` wrapped chat lines.

    Picture lines hold ``(text, color)`` runs instead of plain text.
    """
    out: list[ChatLine] = []
    wrap_w = max(16, width - 2)
    if not state.gm_chat_history:
        return [
            ("GM Session ready. Ask UI/lore or /god on.", "yellow", True, False),
            ("Try: /model, /think, /comment, /context, /lore", "cyan", False, False),
        ]

    for msg in state.gm_chat_history:
        role = str(msg.get("role", "gm"))
        kind = str(msg.get("kind", "chat"))
        raw = str(msg.get("text", ""))

        if show_reasoning and role == "gm":
            reasoning = str(msg.get("reasoning", "")).strip()
            t_toks = int(msg.get("thinking_tokens", 0) or 0)
            if reasoning or t_toks > 0:
                head = f"[Think {t_toks}t] " if t_toks > 0 else "[Think] "
                body = reasoning or "(model used internal reasoning)"
                first_t = True
                for line in textwrap.wrap(body, width=max(8, wrap_w - len(head))) or [""]:
                    lead = head if first_t else " " * len(head)
                    out.append((f"{lead}{line}", "magenta", False, True))
                    first_t = False

        if role == "user":
            prefix, color, bold = "You: ", "cyan", True
        elif kind == "god":
            prefix, color, bold = "[God] ", "magenta", True
        elif kind == "lore":
            prefix, color, bold = "[Lore] ", "green", False
        elif kind == "system":
            prefix, color, bold = "[Sys] ", "yellow", False
        elif kind == "art":
            prefix, color, bold = "[Art] ", "green", False
        else:
            prefix, color, bold = "GM: ", "white", False
        if "art" in msg:
            if art_rows >= _MIN_INLINE_ART_ROWS:
                out.extend(
                    (row, "white", False, False) for row in render_art(msg["art"], width, art_rows)
                )
            else:
                raw += " (/view to see it)"
        first = True
        for para in raw.splitlines() or [""]:
            wrapped = textwrap.wrap(para, width=max(8, wrap_w - len(prefix))) or [""]
            for line in wrapped:
                lead = prefix if first else " " * len(prefix)
                out.append((f"{lead}{line}", color, bold and first, False))
                first = False
    return out


def _put_art_row(screen: Screen, x: int, y: int, row: ArtRow) -> None:
    for text, color in row:
        screen.put(x, y, text, color)
        x += len(text)


def _latest_art(state: GameState) -> dict[str, Any] | None:
    return next((m for m in reversed(state.gm_chat_history) if "art" in m), None)


def view_illustration(screen: Screen, entry: dict[str, Any]) -> str:
    """Show one picture full screen until a key is pressed, and return that key."""
    screen.clear()
    rows = render_art(entry.get("art"), screen.width - 2, screen.height - 2)
    cols = max((sum(len(text) for text, _ in row) for row in rows), default=0)
    left = max(0, (screen.width - cols) // 2)
    top = 1 + max(0, (screen.height - 2 - len(rows)) // 2)
    screen.put(1, 0, str(entry.get("text", ""))[: screen.width - 2], "yellow", bold=True)
    for i, row in enumerate(rows):
        _put_art_row(screen, left, top + i, row)
    screen.put(1, screen.height - 1, "[any key] back to chat", "cyan")
    screen.refresh()
    return screen.get_key()


def _chat_body_rows(screen: Screen) -> int:
    _, _, (_, _, cw, ch) = compute_chat_layout(screen.width, screen.height)
    return max(1, ch - (2 if cw >= 52 else 3) - 2)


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
    usage_buckets: dict[str, dict[str, Any]] | None = None,
    models_catalog: list[tuple[str, str]] | None = None,
    show_reasoning: bool = False,
    drawing_s: int | None = None,
) -> int:
    """Render the live map AND the docked GM session chat panel in the same frame."""
    rdef = rules.define()
    screen.clear()
    mode, (mx, my, mw, mh), (cx, cy, cw, ch) = compute_chat_layout(screen.width, screen.height)

    # Left/Top pane: live game map (+ message bar, and status/commentary in side mode).
    if mode == "side":
        rows = console_rows(mh)
        if rows is not None:
            box_h = console_height(mh)
            map_view_h = max(1, mh - 3 - box_h)
            render_map(
                screen,
                state,
                rdef,
                top=my,
                left=mx,
                view_height=map_view_h,
                view_width=mw,
                glyph_mode=glyph_mode,
                theme=theme,
                reveal_all=state.god_mode,
            )
            render_console(
                screen,
                state,
                top=mh - 3 - box_h,
                left=mx,
                width=mw,
                log_rows=rows[0],
                gm_rows=rows[1],
                glyph_mode=glyph_mode,
            )
        else:
            render_message_bar(screen, state, max_width=mw)
            state.unread_messages = []
            render_map(
                screen,
                state,
                rdef,
                top=my + 1,
                left=mx,
                view_height=max(1, mh - 6),
                view_width=mw,
                glyph_mode=glyph_mode,
                theme=theme,
                reveal_all=state.god_mode,
            )
        render_status(screen, state, rdef, max_width=mw)
        for row in range(screen.height):
            screen.put(mw, row, "|", "grey", dim=True)
    else:
        render_message_bar(screen, state, max_width=mw)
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
        div_y = mh
        tag = " GM CHAT "
        rule = "-" * max(0, (screen.width - len(tag)) // 2)
        screen.put(0, div_y, (rule + tag + "-" * screen.width)[: screen.width], "cyan", dim=True)

    est_ctx = (
        context_tokens
        if context_tokens is not None
        else estimate_context_tokens(pack_chat_context(state, rules, god_mode=state.god_mode))
    )
    header_rows = _render_status_rows(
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
    )

    body_top = cy + header_rows
    body_h = max(1, ch - header_rows - 2)
    # One row stays free so the caption is visible together with its picture.
    lines = _wrap_history(state, cw, show_reasoning=show_reasoning, art_rows=body_h - 1)
    max_scroll = max(0, len(lines) - body_h)
    scroll = max(0, min(scroll_offset, max_scroll))
    end = len(lines) - scroll
    start = max(0, end - body_h)
    for i, (txt, col, bld, dm) in enumerate(lines[start:end]):
        if isinstance(txt, str):
            screen.put(cx, body_top + i, txt[:cw], col, bold=bld, dim=dm)
        else:
            _put_art_row(screen, cx, body_top + i, txt)

    input_y = cy + ch - 2
    if thinking:
        spin = _SPINNER[spinner_idx % len(_SPINNER)]
        screen.put(cx, input_y, f"{spin} GM thinking... [ESC cancel]"[:cw], "yellow", bold=True)
    else:
        shown = input_buf[-(max(6, cw - 4)) :]
        screen.put(cx, input_y, f"> {shown}_"[:cw], "white", bold=True)

    footer = "[ENTER] send [/draw /model /think /god] [ESC] map"
    if drawing_s is not None:
        footer = f"Drawing... {drawing_s}s  [ENTER] send [ESC] map"
    screen.put(cx, cy + ch - 1, footer[:cw], "cyan")
    screen.refresh()
    return max_scroll


def run_model_picker(
    screen: Screen,
    models: list[tuple[str, str]] | tuple[tuple[str, str], ...],
    current_model: str,
) -> str | None:
    """Interactive model selector returning chosen ``model_id``, or ``None`` on cancel."""
    catalog = list(models) or list(FALLBACK_MODELS)
    sel = next((i for i, (mid, _) in enumerate(catalog) if mid == current_model), 0)
    offset = 0
    while True:
        screen.clear()
        screen.put(2, 0, "=== Select GM Model ===", "yellow", bold=True)
        screen.put(2, 1, f"Current: {model_display_name(current_model, catalog)}", "cyan")
        page_size = max(1, min(26, screen.height - 5))
        if sel < offset:
            offset = sel
        elif sel >= offset + page_size:
            offset = sel - page_size + 1
        visible = catalog[offset : offset + page_size]
        for idx, (mid, label) in enumerate(visible):
            g_idx = offset + idx
            ch = chr(ord("a") + idx)
            marker = ">" if g_idx == sel else " "
            cur_tag = " [active]" if mid == current_model else ""
            win_tag = f" ({_fmt_k(model_context_window(mid))})"
            line = f"{marker} {ch}) {label:<28} {mid:<30}{win_tag}{cur_tag}"
            color = "yellow" if g_idx == sel else ("cyan" if mid == current_model else "white")
            screen.put(2, 3 + idx, line[: screen.width - 4], color, bold=(g_idx == sel))
        screen.put(
            0,
            screen.height - 1,
            "[UP/DN] select  [ENTER/a-z] apply  [ESC] cancel",
            "cyan",
        )
        screen.refresh()
        key = screen.get_key()
        if key == "ESC":
            return None
        if key in ("DOWN", "j"):
            sel = (sel + 1) % len(catalog)
        elif key in ("UP", "k"):
            sel = (sel - 1) % len(catalog)
        elif key in ("ENTER", " "):
            return catalog[sel][0]
        elif len(key) == 1 and "a" <= key <= "z":
            idx = ord(key) - ord("a")
            if 0 <= idx < len(visible):
                return visible[idx][0]


def _apply_model_change(
    state: GameState,
    new_model: str,
    old_model: str,
    settings: dict[str, Any] | None,
    status_cache: AgyStatusCache | None,
    catalog: list[tuple[str, str]],
) -> str:
    if settings is not None:
        roles = settings.setdefault("roles", {})
        if isinstance(roles, dict):
            gm_cfg = roles.setdefault("gm", {})
            if isinstance(gm_cfg, dict):
                gm_cfg["model"] = new_model
        save_settings(settings)
    if model_quota_group(new_model)[0] != model_quota_group(old_model)[0]:
        state.gm_conversation_id = None
    if status_cache is not None and not state.offline_mode:
        status_cache.refresh_async(force=True)
    _append_chat(
        state,
        "gm",
        f"Switched GM model to {model_display_name(new_model, catalog)} ({new_model}).",
        kind="system",
    )
    return new_model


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
    usage_buckets: dict[str, dict[str, Any]] | None,
    models_catalog: list[tuple[str, str]] | None,
    show_reasoning: bool,
    can_illustrate: bool,
) -> dict[str, Any]:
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
        )

    done_box: dict[str, Any] = {"error": None, "result": {}}
    # An earlier ESC leaves the backend cancelled, which would reject every later call.
    reset_cancel = getattr(provider, "reset_cancel", None)
    if callable(reset_cancel):
        reset_cancel()

    def _worker() -> None:
        try:
            done_box["result"] = send_chat_message(
                state,
                text,
                rules,
                provider=provider,
                budget=budget,
                model=model,
                show_reasoning=show_reasoning,
                can_illustrate=can_illustrate,
            )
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
            usage_buckets=usage_buckets,
            models_catalog=models_catalog,
            show_reasoning=show_reasoning,
        )
        idx += 1
        key = poll_fn(120) if callable(poll_fn) else None
        if not callable(poll_fn):
            time.sleep(0.12)
        if key == "ESC" and on_cancel is not None:
            on_cancel()
    thread.join()
    if callable(reset_cancel):
        reset_cancel()
    return done_box["result"]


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
) -> None:
    """Run the docked GM chat session loop while keeping the live map visible."""
    illustrator = illustrator or Illustrator(provider, budget)
    poll_fn = getattr(screen, "poll_key", None)
    buf: list[str] = []
    scroll = 0
    active_model = model
    show_reasoning = bool((settings or {}).get("show_reasoning", False))
    est_ctx = estimate_context_tokens(pack_chat_context(state, rules, god_mode=state.god_mode))
    if status_cache is not None and provider is not None and not state.offline_mode:
        status_cache.refresh_async()

    while True:
        if illustrator.collect(state):
            scroll = 0
        usage_buckets, catalog = (
            status_cache.snapshot() if status_cache is not None else ({}, list(FALLBACK_MODELS))
        )
        max_scroll = render_gm_chat(
            screen,
            state,
            rules,
            input_buf="".join(buf),
            scroll_offset=scroll,
            budget=budget,
            model=active_model,
            context_tokens=est_ctx,
            glyph_mode=glyph_mode,
            theme=theme,
            usage_buckets=usage_buckets,
            models_catalog=catalog,
            show_reasoning=show_reasoning,
            drawing_s=illustrator.elapsed_s if illustrator.pending else None,
        )
        art_entry = _latest_art(state)
        if illustrator.unseen and art_entry is not None and not buf:
            illustrator.unseen = False
            if _chat_body_rows(screen) - 1 < _MIN_INLINE_ART_ROWS:
                key = view_illustration(screen, art_entry)
                # Keep a letter typed just as the picture opened.
                if len(key) == 1 and key.isprintable() and key != " ":
                    buf.append(key)
                continue
        if illustrator.pending and callable(poll_fn):
            polled = poll_fn(250)
            if polled is None:
                continue
            key = polled
        else:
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

            parts = msg.split()
            low_cmd = parts[0].lower()
            if low_cmd == "/model":
                _append_chat(state, "user", msg, kind="chat")
                if len(parts) >= 2:
                    new_m = parts[1].strip()
                else:
                    picked = run_model_picker(screen, catalog, active_model)
                    new_m = picked or ""
                if new_m:
                    active_model = _apply_model_change(
                        state, new_m, active_model, settings, status_cache, catalog
                    )
                scroll = 0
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
                scroll = 0
                continue

            if low_cmd == "/draw":
                _append_chat(state, "user", msg, kind="chat")
                fresh = len(parts) >= 2 and parts[1].lower() == "new"
                subject = " ".join(parts[2:] if fresh else parts[1:])
                illustrator.request(
                    state, rules.define(), subject or scene_subject(state), fresh=fresh
                )
                scroll = 0
                continue

            if low_cmd == "/view":
                art_entry = _latest_art(state)
                if art_entry is not None:
                    view_illustration(screen, art_entry)
                else:
                    _append_chat(
                        state, "gm", "No illustrations yet. Try /draw <subject>.", kind="system"
                    )
                scroll = 0
                continue

            result = _send_with_spinner(
                screen,
                state,
                msg,
                rules,
                provider=provider,
                budget=budget,
                model=active_model,
                scroll_offset=0,
                on_cancel=on_cancel,
                context_tokens=est_ctx,
                glyph_mode=glyph_mode,
                theme=theme,
                usage_buckets=usage_buckets,
                models_catalog=catalog,
                show_reasoning=show_reasoning,
                can_illustrate=not illustrator.unavailable_reason(state),
            )
            if result.get("illustration"):
                illustrator.request(state, rules.define(), str(result["illustration"]))
            if status_cache is not None and provider is not None and not state.offline_mode:
                status_cache.refresh_async()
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
