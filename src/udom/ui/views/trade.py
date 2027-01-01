"""Trade screen: buy from and sell to a merchant."""

from __future__ import annotations

import textwrap
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from udom.engine.entities import Entity
from udom.engine.items import format_item_stats, other_set, pile_qty
from udom.engine.trade import (
    bargaining,
    buy,
    buy_price,
    rates,
    sell,
    sell_price,
    unique_offer,
)
from udom.rules.client import RulesInterface
from udom.rules.content import stat_name
from udom.ui.keymap import menu_key
from udom.ui.mouse import click_row
from udom.ui.screen import Screen
from udom.ui.views.frame import render_fairy_frame, wait_animated_key
from udom.ui.views.inventory import (
    EQUIPPED,
    ITEM_INDENT,
    PictureSource,
    draw_art_block,
    draw_item_pane,
    draw_scrollbar,
    first_line,
    item_color,
    pack_sections,
    section_lines,
)
from udom.ui.views.status import format_hint_bar

if TYPE_CHECKING:
    from udom.engine.game import GameState

_WIDE = 70  # From this width on, everything about the chosen item is shown beside the list.
_HEAD_ROWS = 4

# 7-row pure-ASCII merchant icon fallback when a tab is empty and no portrait is cached.
_MERCHANT_ICON: tuple[str, ...] = (
    "    _____    ",
    "   /     \\   ",
    "  | o   o |  ",
    "   \\  ~  /   ",
    "  __|___|_   ",
    " /  | $ | \\  ",
    "|___|___|__| ",
)


def _sections(
    state: GameState, merchant: Entity, selling: bool, rdef: dict[str, Any]
) -> list[tuple[str, str, list[list[Entity]]]]:
    """Return the goods by kind. The other weapon set stands with what the hero wears."""
    if not selling:
        return pack_sections(state, merchant, rdef)
    hero = state.player()
    kept = other_set(hero)
    sections = pack_sections(state, hero, rdef)
    worn = [p for name, _, piles in sections if name == EQUIPPED for p in piles]
    worn += [[state.entities.require(i)] for i in kept]
    rest = [
        (name, tint, [left for p in piles if (left := [e for e in p if e.id not in kept])])
        for name, tint, piles in sections
        if name != EQUIPPED
    ]
    return [s for s in [(EQUIPPED, "white", worn), *rest] if s[2]]


def _in_use(hero: Entity) -> set[int]:
    """Return what can't be sold: what the hero wears, and the other weapon set."""
    return {*hero.equipment.values(), *other_set(hero)}


def _goods(
    state: GameState, merchant: Entity, selling: bool, rdef: dict[str, Any]
) -> list[list[Entity]]:
    """Return piles of identical goods, in the order of the inventory."""
    sections = _sections(state, merchant, selling, rdef)
    return [pile for _, _, piles in sections for pile in piles]


def _first_choice(state: GameState, goods: list[list[Entity]]) -> int | None:
    """Return the first goods below what the hero uses, which can't be sold."""
    worn = _in_use(state.player())
    return next((i for i, pile in enumerate(goods) if pile[0].id not in worn), None)


def render_trade(
    screen: Screen,
    state: GameState,
    merchant: Entity,
    rules: RulesInterface,
    *,
    selling: bool = False,
    cursor: int = 0,
    said: str = "",
    tick: int = 0,
    picture: dict[str, Any] | None = None,
    picture_note: str = "",
    merchant_picture: dict[str, Any] | None = None,
    merchant_note: str = "",
    art_style: str = "blocks",
) -> None:
    """Draw the goods of one side with their prices, and the item under the cursor."""
    rdef = rules.define()
    verb = "sell" if selling else "buy"
    hints = [f"[ENTER] {verb}", f"[TAB] {'buy' if selling else 'sell'}", "[ESC] leave"]
    box = render_fairy_frame(
        screen,
        merchant.name,
        tick=tick,
        footer=format_hint_bar([*hints, "[UP/DOWN] choose"], screen.width),
    )
    player = state.player()
    purse = int(player.stats.get("gold", 0))
    money = stat_name(rdef, "gold").lower()
    charisma, haggling = bargaining(state)
    pay, get = rates(state, rules)
    skill = f", haggling {haggling}" if haggling else ""
    screen.put(box.left, box.top, f"Your purse: {purse} {money}"[: box.width], "yellow", bold=True)
    terms = f"Charisma {charisma}{skill}: pay {pay}%, get {get}% of value"
    screen.put(box.left, box.top + 1, terms[: box.width], "grey")
    screen.put(box.left, box.top + 2, " Buy ", "grey" if selling else "yellow", bold=not selling)
    screen.put(box.left + 7, box.top + 2, " Sell ", "yellow" if selling else "grey", bold=selling)
    mark = box.left + (7 if selling else 0)
    screen.put(mark, box.top + 2, "[", "yellow", bold=True)
    screen.put(mark + (5 if selling else 4), box.top + 2, "]", "yellow", bold=True)

    sections = _sections(state, merchant, selling, rdef)
    goods = [pile for _, _, piles in sections for pile in piles]
    wide = box.width >= _WIDE
    list_w = box.width // 2 if wide else box.width
    # The last row is for the merchant's words, and on narrow screens one more for the stats.
    rows = max(1, box.height - _HEAD_ROWS - (1 if wide else 2))
    top = box.top + _HEAD_ROWS
    if not goods:
        text = "You have nothing to sell." if selling else "Everything is sold."
        screen.put(box.left, top, text[:list_w], "grey")
    lines_shown = section_lines(sections, rows)
    first = first_line(lines_shown, cursor, rows)
    if wide:
        for y in range(top - 2, box.top + box.height - 1):
            screen.put(box.left + list_w, y, "│", "grey", dim=True)
    # The bar stands on the dividing line, or at the frame, one column away from the prices.
    price_end = box.left + list_w - (1 if wide else 2)
    bar_x = box.left + list_w - (0 if wide else 1)
    draw_scrollbar(screen, bar_x, top, rows, first, len(lines_shown))
    for y, entry in enumerate(lines_shown[first : first + rows], top):
        if isinstance(entry, tuple):
            heading, tint = entry
            if heading == EQUIPPED and selling:
                heading += " (not for sale)"
            screen.put(box.left, y, heading[: list_w - 1], tint, bold=True)
            continue
        idx, pile = entry, goods[entry]
        item = pile[0]
        price = (sell_price if selling else buy_price)(state, item, rules)
        worn = ""
        if item.id in player.equipment.values():
            worn = " [equipped]"
        elif selling and item.id in _in_use(player):
            worn = " [other set]"
        cost = f"{price:>5}" if price else "    -"
        qty = pile_qty(pile)
        tail = f" x{qty}" if qty > 1 else worn
        room = price_end - box.left - ITEM_INDENT - len(cost) - 1 - len(tail)
        name = f"{item.glyph} {item.name}"[:room] + tail
        here = idx == cursor
        click_row(screen, box.left, y, price_end - box.left, idx - cursor)
        dear = bool(worn) if selling else price > purse
        left = box.left + ITEM_INDENT
        screen.put(left, y, name, "grey" if dear else item_color(item, rdef, tick), bold=here)
        screen.put(price_end - len(cost), y, cost, "grey" if dear else "yellow")
        if here:
            screen.put(left - 1, y, ">*"[tick % 2], "yellow", bold=True)

    bottom = box.top + box.height - 1
    if wide:
        pane_top = top - 2
        pane_bottom = bottom
        pane_h = max(1, pane_bottom - pane_top)
        div_x = box.left + list_w
        x = div_x + 2
        width = box.left + box.width - x
        if goods:
            draw_item_pane(
                screen,
                state,
                goods[cursor][0],
                rules,
                x,
                pane_top,
                width,
                pane_bottom,
                picture=picture,
                note=picture_note,
                art_style=art_style,
                tick=tick,
            )
        else:
            screen.put(x, pane_top, merchant.name[:width], "yellow", bold=True)
            draw_art_block(
                screen,
                merchant_picture,
                _MERCHANT_ICON,
                "cyan",
                x,
                pane_top + 1,
                width,
                max(6, min(18, pane_h - 3)),
                art_style=art_style,
                note=merchant_note,
                tick=tick,
                pane_bottom=pane_bottom,
            )
    elif goods:
        item = goods[cursor][0]
        stats = format_item_stats(item, rules_def=rdef, include_slot=True, include_value=False)
        screen.put(box.left, bottom - 1, stats[: box.width], "cyan")
    screen.put(box.left, bottom, textwrap.shorten(said, box.width, placeholder="..."), "green")
    screen.refresh()


def run_trade(
    screen: Screen,
    state: GameState,
    merchant: Entity,
    rules: RulesInterface,
    *,
    picture_for: PictureSource | None = None,
    merchant_picture_for: Callable[[Entity], tuple[dict[str, Any] | None, str]] | None = None,
    art_style: str = "blocks",
    buying: bool = False,
) -> bool:
    """Trade until the player leaves. Returns whether anything changed hands.

    It starts with selling, unless the hero has nothing to sell or came for ``buying``.
    """
    rdef = rules.define()
    start = None if buying else _first_choice(state, _goods(state, merchant, True, rdef))
    selling, cursor, tick, traded = start is not None, start or 0, 0, False
    said = f"{merchant.name} looks at your goods." if selling else "Take a look at my goods."
    if (rare := unique_offer(state, merchant)) is not None:
        money = stat_name(rdef, "gold").lower()
        where = ", under Buy" if selling else ""
        said = f"One of a kind{where}: {rare.name}, {buy_price(state, rare, rules)} {money}."
    asked: int | None = None
    while True:
        goods = _goods(state, merchant, selling, rdef)
        cursor = max(0, min(cursor, len(goods) - 1))

        def _draw(
            t: int,
            selling: bool = selling,
            at: int = cursor,
            said: str = said,
            goods: list[list[Entity]] = goods,
        ) -> None:
            pic, pic_note = (None, "")
            merch_pic, merch_note = (None, "")
            if goods and picture_for is not None:
                pic, pic_note = picture_for(goods[at][0])
            elif not goods and merchant_picture_for is not None:
                merch_pic, merch_note = merchant_picture_for(merchant)
            render_trade(
                screen,
                state,
                merchant,
                rules,
                selling=selling,
                cursor=at,
                said=said,
                tick=t,
                picture=pic,
                picture_note=pic_note,
                merchant_picture=merch_pic,
                merchant_note=merch_note,
                art_style=art_style,
            )

        key, tick = wait_animated_key(screen, _draw, tick_ms=160, start_tick=tick)
        key = menu_key(key)
        if key == "ESC":
            return traded
        if key in ("\t", "LEFT", "RIGHT"):
            selling, said, asked = not selling, "", None
            cursor = _first_choice(state, _goods(state, merchant, selling, rdef)) or 0
        elif key in ("DOWN", "SCROLL_DOWN"):
            cursor += 1
        elif key in ("UP", "SCROLL_UP"):
            cursor -= 1
        elif key == "ENTER" and goods:
            item = goods[cursor][0]
            worn = item.id in _in_use(state.player())
            if selling and item.state.get("unique") and not worn and asked != item.id:
                asked = item.id
                said = "There is no other like it. Press ENTER again to sell it."
                continue
            before = sum(map(len, goods))
            said = (sell if selling else buy)(state, merchant, item.id, rules)
            traded = traded or sum(map(len, _goods(state, merchant, selling, rdef))) != before
        else:
            continue
        if key != "ENTER":
            asked = None
