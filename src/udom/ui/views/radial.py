"""Categorized radial/quick-action menu for keyboard and Steam Deck play."""

from __future__ import annotations

from udom.ui.keymap import menu_key
from udom.ui.mouse import click_row
from udom.ui.screen import Screen
from udom.ui.views.frame import render_fairy_frame, wait_animated_key

RADIAL_CATEGORIES: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    (
        "Actions",
        (
            ("Character", "@"),
            ("GM Chat", "/"),
            ("Interact", "5"),
            ("Look", "X"),
            ("Wait", "."),
            ("Ability", "z"),
            ("GM Action", "&"),
            ("Kill Em All", "K"),
        ),
    ),
    (
        "Items",
        (
            ("Inventory", "b"),
            ("Eat", "e"),
            ("Swap Weapon", "w"),
            ("Use / Equip", "q"),
            ("Shoot", "t"),
            ("Drop", "d"),
            ("Sleep", "Z"),
            ("Loot All", "l"),
        ),
    ),
    (
        "World",
        (
            ("Quests", "J"),
            ("Quest Walk", "g"),
            ("Chronicle", "C"),
            ("Codex", "c"),
            ("Legends", "H"),
            ("Msg Log", "M"),
            ("Save Universe", "U"),
        ),
    ),
    (
        "System",
        (
            ("Settings", "="),
            ("Sound Settings", "v"),
            ("Music Settings", "V"),
            ("Delete This Tune", "N"),
            ("Help", "?"),
            ("Save & Quit", "S"),
            ("Quit", "Q"),
        ),
    ),
)


def render_radial_menu(
    screen: Screen,
    category_idx: int = 0,
    item_idx: int = 0,
    *,
    tick: int = 0,
) -> None:
    """Render the categorized quick-action menu."""
    cat_i = category_idx % len(RADIAL_CATEGORIES)
    cat_name, items = RADIAL_CATEGORIES[cat_i]
    sel_i = item_idx % len(items)

    box = render_fairy_frame(
        screen,
        "Quick Action Menu",
        tick=tick,
        motif="portal",
        accent="yellow",
        show_crest=True,
        footer="[LEFT/RIGHT] category  [UP/DOWN] select  [ENTER/1-9] run  [ESC] cancel",
    )

    # As large as the largest category, so that nothing moves when you switch.
    head_w = sum(len(name) + 4 for name, _ in RADIAL_CATEGORIES) - 2
    box = box.centered(head_w, 2 + max(len(entries) for _, entries in RADIAL_CATEGORIES))

    # Category header bar.
    x = box.left
    for idx, (cname, _) in enumerate(RADIAL_CATEGORIES):
        label = f"[{cname}]" if idx == cat_i else f" {cname} "
        click_row(screen, x, box.top, len(label), idx - cat_i, across=True)
        screen.put(x, box.top, label, "cyan" if idx == cat_i else "grey", bold=(idx == cat_i))
        x += len(label) + 2

    # Action items for active category.
    for idx, (label, key_tok) in enumerate(items):
        marker = ">*"[tick % 2] if idx == sel_i else " "
        line = f"{marker} {idx + 1}) {label:<14} ({key_tok})"
        y = box.top + 2 + idx
        screen.put(box.left + 2, y, line, "white" if idx == sel_i else "grey", bold=(idx == sel_i))

    screen.refresh()


def run_radial_menu(screen: Screen) -> str | None:
    """Interactively pick an action key token from ``RADIAL_CATEGORIES``."""
    cat_i = 0
    item_i = 0
    tick = 0
    while True:
        key, tick = wait_animated_key(
            screen,
            lambda t, c=cat_i, i=item_i: render_radial_menu(
                screen, category_idx=c, item_idx=i, tick=t
            ),
            start_tick=tick,
        )
        key = menu_key(key, digits=False)
        if key in ("ESC", "q"):
            return None
        _, items = RADIAL_CATEGORIES[cat_i]
        if key == "LEFT":
            cat_i = (cat_i - 1) % len(RADIAL_CATEGORIES)
            item_i = 0
        elif key in ("RIGHT", "\t"):
            cat_i = (cat_i + 1) % len(RADIAL_CATEGORIES)
            item_i = 0
        elif key == "UP":
            item_i = (item_i - 1) % len(items)
        elif key == "DOWN":
            item_i = (item_i + 1) % len(items)
        elif key in ("ENTER", " "):
            return items[item_i][1]
        elif len(key) == 1 and "1" <= key <= "9":
            idx = int(key) - 1
            if 0 <= idx < len(items):
                return items[idx][1]
