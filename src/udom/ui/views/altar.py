"""Animated Altar Prayer view with god/altar picture, domain context, and fairy frame."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from udom.gods.piety import deed_label, is_engine_deed
from udom.ui.art import render_art
from udom.ui.screen import Screen
from udom.ui.views.frame import render_fairy_frame, wait_animated_key
from udom.ui.views.status import format_hint_bar

if TYPE_CHECKING:
    from udom.engine.game import GameState
    from udom.gm.illustrator import Illustrator

_SPINNER = "|/-\\"

# 4-frame x 8-row pure-ASCII animated candlelit altar scene (zero hyphens or Unicode).
_ALTAR_FRAMES: tuple[tuple[str, ...], ...] = (
    (
        "         .       ~    *    ~       .         ",
        "       ( * )      .  \\  /  .     ( + )       ",
        "        | |      ..  (  )  ..     | |        ",
        "     .._|_|_..  :::::::::::::::: .._|_|_..   ",
        "    /  :: ::  \\____/      \\____/  :: ::  \\   ",
        "   |  ::   ::  |  ::  **  ::  |  ::   ::  |  ",
        "   |___________|______________|___________|  ",
        "  /_______________________________________\\  ",
    ),
    (
        "         ~       *    .    +       ~         ",
        "       ( + )      ~   \\/   ~     ( ^ )       ",
        "        | |      ..  (  )  ..     | |        ",
        "     .._|_|_..  :::::::::::::::: .._|_|_..   ",
        "    /  :: ::  \\____/      \\____/  :: ::  \\   ",
        "   |  ::   ::  |  ::  ++  ::  |  ::   ::  |  ",
        "   |___________|______________|___________|  ",
        "  /_______________________________________\\  ",
    ),
    (
        "         *       .    ~    *       +         ",
        "       ( ^ )      .  /  \\  .     ( * )       ",
        "        | |      ..  (  )  ..     | |        ",
        "     .._|_|_..  :::::::::::::::: .._|_|_..   ",
        "    /  :: ::  \\____/      \\____/  :: ::  \\   ",
        "   |  ::   ::  |  ::  ..  ::  |  ::   ::  |  ",
        "   |___________|______________|___________|  ",
        "  /_______________________________________\\  ",
    ),
    (
        "         +       ~    ^    .       *         ",
        "       ( * )      +  (  )  ~     ( + )       ",
        "        | |      ..   \\/   ..     | |        ",
        "     .._|_|_..  :::::::::::::::: .._|_|_..   ",
        "    /  :: ::  \\____/      \\____/  :: ::  \\   ",
        "   |  ::   ::  |  ::  **  ::  |  ::   ::  |  ",
        "   |___________|______________|___________|  ",
        "  /_______________________________________\\  ",
    ),
)


def _altar_subjects(
    god: dict[str, Any] | None, rules_def: dict[str, Any]
) -> list[str]:
    subjects: list[str] = []
    if god and god.get("name"):
        subjects.append(str(god["name"]))
    for tr in rules_def.get("terrain", ()):
        if isinstance(tr, dict) and tr.get("id") == "altar" and tr.get("name"):
            subjects.append(str(tr["name"]))
            break
    subjects.extend(("Altar", "Shrine"))
    return subjects


def _altar_line_style(row_idx: int, accent: str) -> tuple[str, bool, bool]:
    if row_idx == 0:
        return "cyan", False, True
    if row_idx == 1:
        return "yellow", True, False
    if row_idx == 2:
        return "white", False, False
    if row_idx == 5:
        return accent, True, False
    return accent, False, False


def render_altar_screen(
    screen: Screen,
    state: GameState,
    rules_def: dict[str, Any],
    god: dict[str, Any] | None,
    *,
    input_buf: str = "",
    tick: int = 0,
    thumb: dict[str, Any] | None = None,
    thumb_label: str = "",
    art_style: str = "ascii",
    waiting_msg: str = "",
) -> None:
    """Render the animated altar prayer screen inside a twinkling fairy frame."""
    _ = rules_def
    god_name = str(god.get("name", "the Old Law")) if god else "the Old Law"
    god_id = str(god.get("id", "the_old_law")) if god else "the_old_law"
    accent = str(god.get("altar_color", "yellow")) if god else "yellow"
    if accent in ("black", "grey"):
        accent = "yellow"
    domain = str(god.get("domain", "fate")).title() if god else "Old Law"
    favor = int(state.piety.get(god_id, 0))
    raw_likes = [
        deed_label(t) for t in (god.get("likes", ()) if god else ()) if not is_engine_deed(t)
    ]

    footer = (
        "[Waiting for the heavens...]"
        if waiting_msg
        else format_hint_bar(
            ("[ENTER] pray", "[BACKSPACE] delete", "[ESC] step back"),
            screen.width,
        )
    )
    box = render_fairy_frame(
        screen,
        f"Altar of {god_name}",
        tick=tick,
        motif="altar",
        accent=accent,
        show_crest=False,
        footer=footer,
    )

    cur_y = box.top
    # Picture zone: use cached/library altar or god portrait when available, else animated ASCII.
    max_art_h = max(4, min(12, box.height - 8))
    if thumb is not None:
        art_w = max(12, min(box.width - 8, 48))
        art_rows = render_art(thumb, art_w, max_art_h, style=art_style, frame=tick)
        if art_rows:
            cols = max((sum(len(txt) for txt, _ in row) for row in art_rows), default=0)
            ax = box.left + max(0, (box.width - cols) // 2)
            for i, row in enumerate(art_rows):
                if cur_y + i >= box.top + box.height - 4:
                    break
                px = ax
                for txt, col in row:
                    screen.put(px, cur_y + i, txt, col)
                    px += len(txt)
                # Subtle animated starlight motes flanking the portrait.
                mote = "*" if (tick + i) % 3 == 0 else ("+" if (tick + i) % 3 == 1 else ".")
                if ax - 3 >= box.left and mote != ".":
                    screen.put(ax - 3, cur_y + i, mote, accent, bold=(mote == "*"))
                if ax + cols + 2 < box.left + box.width and mote != ".":
                    screen.put(ax + cols + 2, cur_y + i, mote, "cyan", bold=(mote == "*"))
            cur_y += len(art_rows)
            if thumb_label and cur_y < box.top + box.height - 4:
                lbl = f"[{thumb_label}]"
                lx = box.left + max(0, (box.width - len(lbl)) // 2)
                screen.put(lx, cur_y, lbl[: box.width], "grey", dim=True)
                cur_y += 1
    else:
        frame = _ALTAR_FRAMES[tick % len(_ALTAR_FRAMES)]
        shown = frame[: max_art_h]
        for i, line in enumerate(shown):
            if cur_y + i >= box.top + box.height - 4:
                break
            lx = box.left + max(0, (box.width - len(line)) // 2)
            col, bold, dim = _altar_line_style(i, accent)
            screen.put(lx, cur_y + i, line[: box.width], col, bold=bold, dim=dim)
        cur_y += len(shown)

    cur_y = min(cur_y + 1, box.top + box.height - 4)
    meta = f"Domain: {domain}  |  Favor: {favor}"
    screen.put(box.left + 1, cur_y, meta[: box.width - 2], accent, bold=True)
    cur_y += 1
    if raw_likes and cur_y < box.top + box.height - 3:
        fav_line = "Favors: " + ", ".join(raw_likes[:4])
        screen.put(box.left + 1, cur_y, fav_line[: box.width - 2], "grey")
        cur_y += 1

    prompt_y = min(cur_y + 1, box.top + box.height - 2)
    if waiting_msg:
        spin = _SPINNER[tick % len(_SPINNER)]
        wait_line = f"{waiting_msg} {spin}"
        screen.put(box.left + 1, prompt_y, wait_line[: box.width - 2], "yellow", bold=True)
    else:
        prompt = f"Offer a prayer to {god_name}:"
        screen.put(box.left + 1, prompt_y, prompt[: box.width - 2], "yellow", bold=True)
        input_y = min(prompt_y + 1, box.top + box.height - 1)
        shown_in = f"> {input_buf}_"
        screen.put(box.left + 1, input_y, shown_in[: box.width - 2], "cyan", bold=True)

    screen.refresh()


def run_altar_prompt(
    screen: Screen,
    state: GameState,
    rules_def: dict[str, Any],
    god: dict[str, Any] | None,
    *,
    illustrator: Illustrator | None = None,
    art_style: str = "ascii",
    max_len: int = 120,
) -> str:
    """Run the animated altar prayer prompt and return the entered prayer text."""
    subjects = _altar_subjects(god, rules_def)
    found = (
        illustrator.peek_picture(state, rules_def, subjects)
        if illustrator is not None
        else None
    )
    thumb, thumb_label = found if found is not None else (None, "")
    buf: list[str] = []
    tick = 0
    while True:
        if illustrator is not None and illustrator.collect(state):
            refreshed = illustrator.peek_picture(state, rules_def, subjects)
            if refreshed is not None:
                thumb, thumb_label = refreshed

        def _draw(
            t: int,
            _buf: str = "".join(buf),
            _thumb: dict[str, Any] | None = thumb,
            _lbl: str = thumb_label,
        ) -> None:
            render_altar_screen(
                screen,
                state,
                rules_def,
                god,
                input_buf=_buf,
                tick=t,
                thumb=_thumb,
                thumb_label=_lbl,
                art_style=art_style,
            )

        key, tick = wait_animated_key(screen, _draw, start_tick=tick)
        if key in ("SCROLL_UP", "SCROLL_DOWN"):
            continue
        if key == "ESC":
            return ""
        if key == "ENTER":
            return "".join(buf).strip()
        if key in ("BACKSPACE", "BS", "\x7f", "\b"):
            if buf:
                buf.pop()
        elif len(key) == 1 and key.isprintable() and len(buf) < max_len:
            buf.append(key)


def run_altar_wait[T](
    screen: Screen,
    state: GameState,
    rules_def: dict[str, Any],
    god: dict[str, Any] | None,
    work_fn: Callable[[], T],
    *,
    illustrator: Illustrator | None = None,
    art_style: str = "ascii",
) -> T:
    """Animate the altar while ``work_fn`` awaits the god's response."""
    if not bool(getattr(screen, "supports_animation", False)):
        return work_fn()

    subjects = _altar_subjects(god, rules_def)
    found = (
        illustrator.peek_picture(state, rules_def, subjects)
        if illustrator is not None
        else None
    )
    thumb, thumb_label = found if found is not None else (None, "")
    god_name = str(god.get("name", "the Old Law")) if god else "the Old Law"
    waiting_msg = f"Your prayer rises to {god_name}..."
    box: dict[str, Any] = {"result": None, "error": None}

    def _worker() -> None:
        try:
            box["result"] = work_fn()
        except BaseException as exc:
            box["error"] = exc

    thread = threading.Thread(target=_worker, name="udom-altar-pray", daemon=True)
    thread.start()
    poll_fn = getattr(screen, "poll_key", None)
    tick = 0
    while thread.is_alive():
        render_altar_screen(
            screen,
            state,
            rules_def,
            god,
            tick=tick,
            thumb=thumb,
            thumb_label=thumb_label,
            art_style=art_style,
            waiting_msg=waiting_msg,
        )
        tick += 1
        if callable(poll_fn):
            poll_fn(120)
        else:
            thread.join(timeout=0.12)
    thread.join()
    if box["error"] is not None:
        raise box["error"]
    return box["result"]
