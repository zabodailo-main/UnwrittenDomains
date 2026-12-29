"""Animated Altar Prayer view with god/altar picture, domain context, and fairy frame."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from udom.gods.piety import PietyTracker, deed_label, is_engine_deed
from udom.gods.religion import (
    DOMAIN_DESCRIPTIONS,
    PATRON_MIN_PIETY,
    compute_divine_effects,
    offering_affinity,
    piety_tier,
    resolve_domain_profile,
)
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
    art_style: str = "blocks",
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
    art_style: str = "blocks",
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
    art_style: str = "blocks",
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


def _draw_altar_picture(
    screen: Screen,
    box: Any,
    cur_y: int,
    max_art_h: int,
    *,
    tick: int,
    accent: str,
    thumb: dict[str, Any] | None,
    thumb_label: str,
    art_style: str,
) -> int:
    if max_art_h < 3:
        return cur_y
    if thumb is not None:
        art_w = max(12, min(box.width - 8, 44))
        art_rows = render_art(thumb, art_w, max_art_h, style=art_style, frame=tick)
        if art_rows:
            cols = max((sum(len(txt) for txt, _ in row) for row in art_rows), default=0)
            ax = box.left + max(0, (box.width - cols) // 2)
            for i, row in enumerate(art_rows):
                if cur_y + i >= box.top + max_art_h:
                    break
                px = ax
                for txt, col in row:
                    screen.put(px, cur_y + i, txt, col)
                    px += len(txt)
            cur_y += min(len(art_rows), max_art_h)
            if thumb_label and cur_y < box.top + max_art_h + 1:
                lbl = f"[{thumb_label}]"
                lx = box.left + max(0, (box.width - len(lbl)) // 2)
                screen.put(lx, cur_y, lbl[: box.width], "grey", dim=True)
                cur_y += 1
            return cur_y
    frame = _ALTAR_FRAMES[tick % len(_ALTAR_FRAMES)]
    shown = frame[:max_art_h]
    for i, line in enumerate(shown):
        lx = box.left + max(0, (box.width - len(line)) // 2)
        col, bold, dim = _altar_line_style(i, accent)
        screen.put(lx, cur_y + i, line[: box.width], col, bold=bold, dim=dim)
    return cur_y + len(shown)


def render_altar_menu(
    screen: Screen,
    state: GameState,
    rules_def: dict[str, Any],
    god: dict[str, Any] | None,
    *,
    shattered: bool = False,
    mode: str = "menu",
    tracker: PietyTracker | None = None,
    tick: int = 0,
    thumb: dict[str, Any] | None = None,
    thumb_label: str = "",
    art_style: str = "blocks",
) -> None:
    """Render the interactive altar shrine hub inside an animated fairy frame."""
    _ = rules_def
    god_name = "Shattered Altar" if shattered else (
        str(god.get("name", "the Old Law")) if god else "the Old Law"
    )
    god_id = str(god.get("id", "the_old_law")) if god and not shattered else ""
    accent = "red" if shattered else (str(god.get("altar_color", "yellow")) if god else "yellow")
    if accent in ("black", "grey"):
        accent = "yellow"
    favor = int(state.piety.get(god_id, 0)) if god_id else 0
    tier = piety_tier(favor)
    profile = resolve_domain_profile(god) if god and not shattered else "wild"
    is_patron = bool(god_id and state.patron_god_id == god_id)

    if mode == "sacrifice":
        hints: tuple[str, ...] = ("[letter] offer", "[ESC] back")
    elif mode == "convert":
        hints = ("[letter] consecrate", "[ESC] back")
    elif mode == "desecrate":
        hints = ("[y] confirm", "[n/ESC] cancel")
    elif shattered:
        hints = ("[c] re-consecrate", "[ESC] step back")
    else:
        hints = (
            "[p] pray",
            "[s] sacrifice",
            "[o] patron",
            "[c] convert",
            "[X] desecrate",
            "[ESC] back",
        )

    box = render_fairy_frame(
        screen,
        god_name if shattered else f"Altar of {god_name}",
        tick=tick,
        motif="altar",
        accent=accent,
        show_crest=False,
        footer=format_hint_bar(hints, screen.width),
    )

    cur_y = box.top
    body_needed = 11 if mode == "menu" else 9
    max_art_h = max(0, min(8, box.height - body_needed))
    if not shattered and max_art_h >= 4:
        cur_y = _draw_altar_picture(
            screen,
            box,
            cur_y,
            max_art_h,
            tick=tick,
            accent=accent,
            thumb=thumb,
            thumb_label=thumb_label,
            art_style=art_style,
        )
        cur_y += 1

    max_y = box.top + box.height
    if shattered:
        screen.put(
            box.left + 1,
            cur_y,
            "The altar lies cracked and silent."[: box.width - 2],
            "red",
        )
        cur_y += 2
    else:
        patron_tag = " [PATRON]" if is_patron else ""
        domain_lbl = str(god.get("domain", profile)).title() if god else "Old Law"
        meta = (
            f"{domain_lbl} ({profile}: {DOMAIN_DESCRIPTIONS[profile]}) "
            f"| {tier.label} {favor:+d}{patron_tag}"
        )
        screen.put(
            box.left + 1,
            cur_y,
            meta[: box.width - 2],
            tier.color if tier.rank else accent,
            bold=True,
        )
        cur_y += 1

    div = compute_divine_effects(state.piety, state.pantheon, state.patron_god_id)
    if div.get("summary") and cur_y < max_y - 2:
        screen.put(
            box.left + 1,
            cur_y,
            f"Active odds: {div['summary']}"[: box.width - 2],
            "cyan",
        )
        cur_y += 1
    cur_y += 1

    if mode == "sacrifice":
        screen.put(
            box.left + 1,
            cur_y,
            "Select an item to sacrifice:"[: box.width - 2],
            "yellow",
            bold=True,
        )
        cur_y += 1
        player = state.player()
        items = [state.entities.get(iid) for iid in player.inventory]
        valid = [it for it in items if it is not None]
        if not valid:
            screen.put(box.left + 1, cur_y, "(Your pack is empty.)"[: box.width - 2], "grey")
        for idx, it in enumerate(valid[: max(1, max_y - cur_y)]):
            letter = chr(ord("a") + idx) if idx < 26 else "?"
            gain, note = offering_affinity(it, god)
            line = f"  {letter}) {it.name}  (+{gain} favor, {note})"
            screen.put(
                box.left + 1,
                cur_y + idx,
                line[: box.width - 2],
                "green" if "favored" in note else "white",
            )
    elif mode == "convert":
        title = "Re-consecrate altar to:" if shattered else "Consecrate altar to another god:"
        screen.put(box.left + 1, cur_y, title[: box.width - 2], "yellow", bold=True)
        cur_y += 1
        others = [g for g in state.pantheon if shattered or str(g.get("id", "")) != god_id]
        if not others:
            screen.put(
                box.left + 1,
                cur_y,
                "(No other deities in this pantheon.)"[: box.width - 2],
                "grey",
            )
        for idx, og in enumerate(others[: max(1, max_y - cur_y)]):
            letter = chr(ord("a") + idx) if idx < 26 else "?"
            ogid = str(og.get("id", ""))
            op = resolve_domain_profile(og)
            ofav = int(state.piety.get(ogid, 0))
            wrath = "" if shattered else " / prev -10"
            line = f"  {letter}) {og.get('name', ogid)} [{op}] ({ofav:+d}, +12{wrath})"
            screen.put(box.left + 1, cur_y + idx, line[: box.width - 2], "white")
    elif mode == "desecrate":
        screen.put(
            box.left + 1,
            cur_y,
            f"Shatter the altar of {god_name}?"[: box.width - 2],
            "red",
            bold=True,
        )
        cur_y += 1
        screen.put(
            box.left + 1,
            cur_y,
            "Costs -25 favor here; rivals gain +6 favor. [y/n]"[: box.width - 2],
            "yellow",
        )
    elif shattered:
        if cur_y < max_y:
            screen.put(
                box.left + 1,
                cur_y,
                "  [c] Re-consecrate to a god (+12 favor)"[: box.width - 2],
                "white",
            )
            cur_y += 1
        if cur_y < max_y:
            screen.put(box.left + 1, cur_y, "  [ESC] Step back"[: box.width - 2], "grey")
    else:
        pray_ok, pray_reason = (tracker.can_pray(state, god_id) if tracker else (favor >= 0, ""))
        pray_note = "ready" if pray_ok else pray_reason
        if is_patron:
            patron_note = "already your patron"
        elif favor >= PATRON_MIN_PIETY:
            patron_note = "+5 favor, +1 tier boost"
        else:
            patron_note = f"needs {PATRON_MIN_PIETY} favor ({favor}/{PATRON_MIN_PIETY})"
        pack_cnt = len(state.player().inventory)
        patron_col = "yellow" if favor >= PATRON_MIN_PIETY and not is_patron else "grey"
        rows = (
            (f"  [p] Pray for a World Law ({pray_note})", "white" if pray_ok else "grey"),
            (f"  [s] Sacrifice an item ({pack_cnt} in pack)", "white" if pack_cnt else "grey"),
            (f"  [o] Swear Patron oath ({patron_note})", patron_col),
            ("  [c] Convert altar to another god (+12 / prev -10)", "white"),
            ("  [X] Desecrate altar (-25 favor / rivals +6)", "red"),
        )
        for text, col in rows:
            if cur_y >= max_y:
                break
            screen.put(box.left + 1, cur_y, text[: box.width - 2], col)
            cur_y += 1

    screen.refresh()


def run_altar_menu(
    screen: Screen,
    state: GameState,
    rules_def: dict[str, Any],
    god: dict[str, Any] | None,
    *,
    shattered: bool = False,
    tracker: PietyTracker | None = None,
    illustrator: Illustrator | None = None,
    art_style: str = "blocks",
) -> tuple[str, Any]:
    """Run the interactive altar hub menu. Returns ``(action, payload)``."""
    subjects = _altar_subjects(god, rules_def) if not shattered else []
    found = (
        illustrator.peek_picture(state, rules_def, subjects)
        if illustrator is not None and subjects
        else None
    )
    thumb, thumb_label = found if found is not None else (None, "")
    god_id = str(god.get("id", "")) if god and not shattered else ""
    mode = "menu"
    tick = 0

    while True:
        if illustrator is not None and subjects and illustrator.collect(state):
            refreshed = illustrator.peek_picture(state, rules_def, subjects)
            if refreshed is not None:
                thumb, thumb_label = refreshed

        def _draw(
            t: int,
            _mode: str = mode,
            _thumb: dict[str, Any] | None = thumb,
            _lbl: str = thumb_label,
        ) -> None:
            render_altar_menu(
                screen,
                state,
                rules_def,
                god,
                shattered=shattered,
                mode=_mode,
                tracker=tracker,
                tick=t,
                thumb=_thumb,
                thumb_label=_lbl,
                art_style=art_style,
            )

        key, tick = wait_animated_key(screen, _draw, start_tick=tick)
        if key in ("SCROLL_UP", "SCROLL_DOWN"):
            continue

        if mode == "menu":
            if key in ("ESC", "q"):
                return "cancel", None
            if key == "c":
                mode = "convert"
                continue
            if shattered:
                continue
            if key in ("p", "P"):
                return "pray", None
            if key == "s":
                mode = "sacrifice"
                continue
            if key == "o":
                return "patron", None
            if key == "X":
                mode = "desecrate"
                continue
        elif mode == "sacrifice":
            if key == "ESC":
                mode = "menu"
                continue
            if len(key) == 1 and "a" <= key <= "z":
                idx = ord(key) - ord("a")
                valid = [
                    it
                    for it in (state.entities.get(iid) for iid in state.player().inventory)
                    if it is not None
                ]
                if 0 <= idx < len(valid):
                    return "sacrifice", valid[idx].id
        elif mode == "convert":
            if key == "ESC":
                mode = "menu"
                continue
            if len(key) == 1 and "a" <= key <= "z":
                idx = ord(key) - ord("a")
                others = [g for g in state.pantheon if shattered or str(g.get("id", "")) != god_id]
                if 0 <= idx < len(others):
                    return "convert", str(others[idx]["id"])
        elif mode == "desecrate":
            if key in ("y", "Y"):
                return "desecrate", None
            if key in ("n", "N", "ESC"):
                mode = "menu"
                continue
