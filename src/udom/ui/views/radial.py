"""Categorized radial/quick-action menu for keyboard and Steam Deck play."""

from __future__ import annotations

from udom.ui.screen import Screen

RADIAL_CATEGORIES: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    (
        "Actions",
        (
            ("Character", "@"),
            ("GM Chat", "/"),
            ("Look", ";"),
            ("Wait", "."),
            ("Ability", "z"),
            ("GM Action", "&"),
            ("Talk", "T"),
            ("Pray", "P"),
        ),
    ),
    (
        "Items",
        (
            ("Pick Up", ","),
            ("Inventory", "i"),
            ("Equip", "e"),
            ("Use", "q"),
            ("Throw", "t"),
            ("Drop", "d"),
        ),
    ),
    (
        "World",
        (
            ("Descend", ">"),
            ("Ascend", "<"),
            ("Chronicle", "C"),
            ("Codex", "K"),
            ("Legends", "L"),
            ("Msg Log", "M"),
        ),
    ),
    (
        "System",
        (
            ("Settings", "="),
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
) -> None:
    """Render the categorized quick-action menu."""
    cat_i = category_idx % len(RADIAL_CATEGORIES)
    cat_name, items = RADIAL_CATEGORIES[cat_i]
    sel_i = item_idx % len(items)

    screen.clear()
    screen.put(2, 0, "=== Quick Action Menu ===", "yellow", bold=True)

    # Category header bar.
    x = 2
    for idx, (cname, _) in enumerate(RADIAL_CATEGORIES):
        label = f"[{cname}]" if idx == cat_i else f" {cname} "
        screen.put(x, 2, label, "cyan" if idx == cat_i else "grey", bold=(idx == cat_i))
        x += len(label) + 2

    # Action items for active category.
    for idx, (label, key_tok) in enumerate(items):
        marker = ">" if idx == sel_i else " "
        line = f"{marker} {idx + 1}) {label:<14} ({key_tok})"
        screen.put(4, 4 + idx, line, "white" if idx == sel_i else "grey", bold=(idx == sel_i))

    screen.put(
        0,
        screen.height - 1,
        "[h/l] category  [j/k] select  [ENTER/1-6] run  [ESC] cancel",
        "cyan",
    )
    screen.refresh()


def run_radial_menu(screen: Screen) -> str | None:
    """Interactively pick an action key token from ``RADIAL_CATEGORIES``."""
    cat_i = 0
    item_i = 0
    while True:
        render_radial_menu(screen, category_idx=cat_i, item_idx=item_i)
        key = screen.get_key()
        if key in ("ESC", "q", "m"):
            return None
        _, items = RADIAL_CATEGORIES[cat_i]
        if key in ("h", "LEFT"):
            cat_i = (cat_i - 1) % len(RADIAL_CATEGORIES)
            item_i = 0
        elif key in ("l", "RIGHT", "\t"):
            cat_i = (cat_i + 1) % len(RADIAL_CATEGORIES)
            item_i = 0
        elif key in ("k", "UP"):
            item_i = (item_i - 1) % len(items)
        elif key in ("j", "DOWN"):
            item_i = (item_i + 1) % len(items)
        elif key in ("ENTER", " "):
            return items[item_i][1]
        elif len(key) == 1 and "1" <= key <= "9":
            idx = int(key) - 1
            if 0 <= idx < len(items):
                return items[idx][1]
