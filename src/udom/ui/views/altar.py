"""Animated Altar Prayer view with god/altar picture, domain context, and fairy frame."""

from __future__ import annotations

import textwrap
import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from udom.gm.quests import quest_at_altar
from udom.gods.pantheon import (
    CONVERT_GAIN,
    CONVERT_WRATH,
    DESECRATE_LOSS,
    DESECRATE_RIVAL_GAIN,
    PATRON_GAIN,
    gods_to_choose,
)
from udom.gods.piety import PietyTracker, deed_label, is_engine_deed
from udom.gods.religion import (
    DOMAIN_DESCRIPTIONS,
    PATRON_MIN_PIETY,
    compute_divine_effects,
    offering_affinity,
    piety_tier,
    resolve_domain_profile,
)
from udom.ui.art import art_wait, render_art
from udom.ui.keymap import menu_key
from udom.ui.mouse import click_row
from udom.ui.screen import Screen
from udom.ui.views.frame import render_fairy_frame, wait_animated_key
from udom.ui.views.inventory import ItemPane, pack_ids, pick_item
from udom.ui.views.menu import move_cursor
from udom.ui.views.status import format_hint_bar

if TYPE_CHECKING:
    from udom.engine.entities import Entity
    from udom.engine.game import GameState
    from udom.gm.illustrator import Illustrator

_SPINNER = "|/-\\"
# Text below the picture is wrapped to this width.
_TEXT_COLS = 80
_QUEST_MARK = " ← quest"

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


def _god_lines(
    state: GameState, god: dict[str, Any] | None, width: int
) -> list[tuple[str, str]]:
    """Return the rows with the god's domain and the hero's standing as (text, color)."""
    god_id = str(god.get("id", "the_old_law")) if god else "the_old_law"
    accent = str(god.get("altar_color", "yellow")) if god else "yellow"
    favor = int(state.piety.get(god_id, 0))
    tier = piety_tier(favor)
    profile = resolve_domain_profile(god) if god else "wild"
    domain = str(god.get("domain", profile)).title() if god else "Old Law"
    effect = f"({profile}: {DOMAIN_DESCRIPTIONS[profile]})"
    patron = " [PATRON]" if god and state.patron_god_id == god_id else ""
    standing = f"{tier.label} {favor:+d}{patron}"
    texts = [f"{domain} {effect} | {standing}"]
    if len(texts[0]) > width:
        texts = [row for part in (domain, effect, standing) for row in textwrap.wrap(part, width)]
    color = tier.color if tier.rank else "yellow" if accent in ("black", "grey") else accent
    return [(text, color) for text in texts]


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
    text_w = box.centered(_TEXT_COLS).width - 2
    favors = textwrap.wrap("Favors: " + ", ".join(raw_likes[:4]), text_w) if raw_likes else []
    max_art_h = max(4, min(12, box.height - 7 - max(1, len(favors))))
    if thumb is not None:
        art_w = max(12, min(box.width - 8, 48))
        art_rows = render_art(
            thumb, art_w, max_art_h, style=art_style, frame=tick, wait=art_wait(screen)
        )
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
    box = box.centered(_TEXT_COLS)
    meta = f"Domain: {domain}  |  Favor: {favor}"
    screen.put(box.left + 1, cur_y, meta[: box.width - 2], accent, bold=True)
    cur_y += 1
    for fav_line in favors:
        if cur_y >= box.top + box.height - 3:
            break
        screen.put(box.left + 1, cur_y, fav_line, "grey")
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
        # The end of a long prayer stays visible while typing.
        shown_in = f"> {input_buf[-(text_w - 3):]}_"
        screen.put(box.left + 1, input_y, shown_in, "cyan", bold=True)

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
        art_rows = render_art(
            thumb, art_w, max_art_h, style=art_style, frame=tick, wait=art_wait(screen)
        )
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
    cursor: int = 0,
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
    is_patron = bool(god_id and state.patron_god_id == god_id)
    consecrate = quest_at_altar(state, "consecrate")
    convert_mark = _QUEST_MARK if consecrate else ""
    desecrate_mark = _QUEST_MARK if quest_at_altar(state, "desecrate") else ""

    if mode == "sacrifice":
        hints: tuple[str, ...] = ("[letter] offer", "[ESC] back")
    elif mode == "convert":
        hints = ("[ENTER/letter] consecrate", "[UP/DOWN] move", "[ESC] back")
    elif mode == "desecrate":
        hints = ("[y] confirm", "[n/ESC] cancel")
    elif shattered:
        hints = ("[c] re-consecrate", "[ESC] step back")
    else:
        hints = (
            "[ENTER] select",
            "[UP/DOWN] move",
            "[p] pray",
            "[s] sacrifice",
            "[o] patron",
            "[c] convert",
            "[r] reshuffle",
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
    text_w = box.centered(_TEXT_COLS).width - 2
    about = [] if shattered else _god_lines(state, god, text_w)
    div = compute_divine_effects(state.piety, state.pantheon, state.patron_god_id)
    odds = textwrap.wrap(f"Active odds: {div['summary']}", text_w) if div.get("summary") else []
    body_needed = (12 if mode == "menu" else 9) + max(0, len(about) + len(odds) - 2)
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

    box = box.centered(_TEXT_COLS)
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
        for text, color in about:
            screen.put(box.left + 1, cur_y, text, color, bold=True)
            cur_y += 1

    for text in odds:
        if cur_y >= max_y - 2:
            break
        screen.put(box.left + 1, cur_y, text, "cyan")
        cur_y += 1
    cur_y += 1

    if mode == "convert":
        title = "Re-consecrate altar to:" if shattered else "Consecrate altar to another god:"
        screen.put(box.left + 1, cur_y, title[: box.width - 2], "yellow", bold=True)
        cur_y += 1
        others = gods_to_choose(state.pantheon, god_id)
        if not others:
            screen.put(
                box.left + 1,
                cur_y,
                "(No other deities in this pantheon.)"[: box.width - 2],
                "grey",
            )
        room = max(1, max_y - cur_y)
        first = max(0, cursor - room + 1)
        for idx, (letter, og) in enumerate(others[first : first + room]):
            ogid = str(og.get("id", ""))
            op = resolve_domain_profile(og)
            ofav = int(state.piety.get(ogid, 0))
            wrath = "" if shattered else f" / prev -{CONVERT_WRATH}"
            line = f"  {letter}) {og.get('name', ogid)} [{op}] ({ofav:+d}, +{CONVERT_GAIN}{wrath})"
            wanted = consecrate is not None and consecrate["god_id"] == ogid
            line = line[: box.width - 2 - len(_QUEST_MARK)] + _QUEST_MARK * wanted
            here = first + idx == cursor
            click_row(screen, box.left, cur_y + idx, box.width, first + idx - cursor)
            color = "yellow" if wanted else "white"
            screen.put(box.left + 1, cur_y + idx, line, color, bold=here)
            if here:
                screen.put(box.left + 1, cur_y + idx, ">*"[tick % 2], "yellow", bold=True)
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
            (
                f"Costs -{DESECRATE_LOSS} favor here; "
                f"rivals gain +{DESECRATE_RIVAL_GAIN} favor. [y/n]"
            )[: box.width - 2],
            "yellow",
        )
    elif shattered:
        if cur_y < max_y:
            screen.put(
                box.left + 1,
                cur_y,
                f"  [c] Re-consecrate to a god (+{CONVERT_GAIN} favor){convert_mark}"[
                    : box.width - 2
                ],
                "white",
                bold=True,
            )
            screen.put(box.left + 1, cur_y, ">*"[tick % 2], "yellow", bold=True)
            cur_y += 1
        if cur_y < max_y:
            screen.put(box.left + 1, cur_y, "  [ESC] Step back"[: box.width - 2], "grey")
    else:
        pray_ok, pray_reason = (tracker.can_pray(state, god_id) if tracker else (favor >= 0, ""))
        pray_note = "ready" if pray_ok else pray_reason
        if is_patron:
            patron_note = "already your patron"
        elif favor >= PATRON_MIN_PIETY:
            patron_note = f"+{PATRON_GAIN} favor, +1 tier boost"
        else:
            patron_note = f"needs {PATRON_MIN_PIETY} favor ({favor}/{PATRON_MIN_PIETY})"
        pack_cnt = len(state.player().inventory)
        unique_cnt = len(pack_ids(state, rules_def, item_filter=_is_unique))
        patron_col = "yellow" if favor >= PATRON_MIN_PIETY and not is_patron else "grey"
        offer_mark = _QUEST_MARK if quest_at_altar(state, "sacrifice") else ""
        rows = (
            (f"  [p] Pray for a World Law ({pray_note})", "white" if pray_ok else "grey"),
            (
                f"  [s] Sacrifice an item ({pack_cnt} in pack){offer_mark}",
                "white" if pack_cnt else "grey",
            ),
            (f"  [o] Swear Patron oath ({patron_note})", patron_col),
            (
                f"  [c] Convert altar to another god (+{CONVERT_GAIN} / prev -{CONVERT_WRATH})"
                f"{convert_mark}",
                "white",
            ),
            (
                f"  [r] Reshuffle every PINNACLE (costs a unique item, {unique_cnt} in pack)",
                "white" if unique_cnt else "grey",
            ),
            (
                f"  [X] Desecrate altar (-{DESECRATE_LOSS} favor / "
                f"rivals +{DESECRATE_RIVAL_GAIN}){desecrate_mark}",
                "red",
            ),
        )
        for idx, (text, col) in enumerate(rows):
            if cur_y >= max_y:
                break
            screen.put(box.left + 1, cur_y, text[: box.width - 2], col, bold=idx == cursor)
            click_row(screen, box.left, cur_y, box.width, idx - cursor)
            if idx == cursor:
                screen.put(box.left + 1, cur_y, ">*"[tick % 2], "yellow", bold=True)
            cur_y += 1

    screen.refresh()


def _is_unique(item: Entity) -> bool:
    return bool(item.state.get("unique")) and not item.state.get("unknown")


def _pick_offering(
    screen: Screen,
    state: GameState,
    rules_def: dict[str, Any],
    god: dict[str, Any] | None,
    pane: ItemPane | None = None,
    item_filter: Callable[[Entity], bool] | None = None,
    verb: str = "sacrifice",
) -> int | None:
    """Let the player choose an offering from the inventory list."""

    quest = quest_at_altar(state, "sacrifice")
    god_id = str(god.get("id", "")) if god else ""
    wanted = quest["template"] if quest and quest["god_id"] == god_id else None

    def _favor(item: Entity) -> str:
        gain, note = offering_affinity(item, god)
        mark = _QUEST_MARK if item.template_id == wanted else ""
        return f"+{gain} favor{', favored' if 'favored' in note else ''}{mark}"

    # The cursor starts below what is worn, so that ENTER doesn't offer the hero's weapon.
    worn = set(state.player().equipment.values())
    ids = pack_ids(state, rules_def, item_filter=item_filter)
    start = next((i for i, item_id in enumerate(ids) if item_id not in worn), 0)
    return pick_item(
        screen,
        state,
        rules_def,
        title="Sacrifice",
        verb=verb,
        item_filter=item_filter,
        empty_text="(You carry nothing unique.)" if item_filter else "(Your pack is empty.)",
        cursor=start,
        note=_favor,
        pane=pane,
    )[0]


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
    item_pane: ItemPane | None = None,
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
    tick = cursor = 0
    actions = ("c",) if shattered else ("p", "s", "o", "c", "r", "X")

    while True:
        if illustrator is not None and subjects and illustrator.collect(state):
            refreshed = illustrator.peek_picture(state, rules_def, subjects)
            if refreshed is not None:
                thumb, thumb_label = refreshed

        def _draw(
            t: int,
            _mode: str = mode,
            _at: int = cursor,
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
                cursor=_at,
            )

        key, tick = wait_animated_key(screen, _draw, start_tick=tick)
        key = menu_key(key)
        gods = gods_to_choose(state.pantheon, god_id)
        rows = {"menu": len(actions), "convert": len(gods)}.get(mode, 0)
        moved = move_cursor(key, cursor, rows)
        if moved is not None:
            cursor = max(0, moved)
            continue
        if key == "ENTER" and mode == "menu":
            key = actions[cursor]
        elif key == "ENTER" and mode == "convert" and gods:
            key = gods[cursor][0]

        if mode == "menu":
            if key in ("ESC", "q"):
                return "cancel", None
            if key == "c":
                mode, cursor = "convert", 0
                continue
            if shattered:
                continue
            if key in ("p", "P"):
                return "pray", None
            if key == "s":
                item_id = _pick_offering(screen, state, rules_def, god, item_pane)
                if item_id is not None:
                    return "sacrifice", item_id
                continue
            if key == "r":
                item_id = _pick_offering(
                    screen, state, rules_def, god, item_pane, _is_unique, "reshuffle with"
                )
                if item_id is not None:
                    return "shuffle", item_id
                continue
            if key == "o":
                return "patron", None
            if key == "X":
                mode, cursor = "desecrate", actions.index("X")
                continue
        elif mode == "convert":
            if key == "ESC":
                mode, cursor = "menu", actions.index("c")
                continue
            chosen = dict(gods).get(key)
            if chosen is not None:
                return "convert", str(chosen["id"])
        elif mode == "desecrate":
            if key in ("y", "Y"):
                return "desecrate", None
            if key in ("n", "N", "ESC"):
                mode = "menu"
                continue
