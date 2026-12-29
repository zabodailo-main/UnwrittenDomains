"""Trade screen: buy from and sell to a merchant."""

from __future__ import annotations

import textwrap
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from udom.engine.entities import Entity
from udom.engine.items import format_item_stats, pile_qty
from udom.engine.trade import bargaining, buy, buy_price, rates, sell, sell_price
from udom.rules.client import RulesInterface
from udom.rules.content import stat_name
from udom.ui.art import current_frame, render_art
from udom.ui.screen import Screen
from udom.ui.views.frame import render_fairy_frame, wait_animated_key
from udom.ui.views.inventory import (
    _ICONS,
    PictureSource,
    _detail_lines,
    _kind,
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


def _draw_art_block(
    screen: Screen,
    thumb: dict[str, Any] | None,
    fallback_lines: tuple[str, ...],
    fallback_color: str,
    x: int,
    y: int,
    width: int,
    max_h: int,
    *,
    art_style: str,
    note: str,
    tick: int,
    pane_bottom: int,
) -> int:
    """Draw a centered portrait or ASCII fallback inside ``(x, y, width, max_h)``."""
    art_w = max(12, min(width - 2, 56))
    art_rows = (
        render_art(thumb, art_w, max_h, style=art_style, frame=current_frame(screen))
        if thumb is not None
        else ()
    )
    if not art_rows:
        art_rows = tuple(((line, fallback_color),) for line in fallback_lines[:max_h])
    cols = max((sum(len(t) for t, _ in row) for row in art_rows), default=0)
    ax = x + max(0, (width - cols) // 2)
    pad = min(2, max(0, (max_h - len(art_rows)) // 2))
    cur_y = y + pad
    right_edge = x + width
    for row in art_rows:
        if cur_y >= pane_bottom:
            break
        px = ax
        for text, color in row:
            room = right_edge - px
            if room <= 0:
                break
            screen.put(px, cur_y, text[:room], color)
            px += len(text)
        cur_y += 1
    if note and cur_y < pane_bottom - 1:
        dots = "." * (tick % 4) if note.endswith("...") else ""
        shown = (note.removesuffix("...") + dots)[:width]
        nx = x + max(0, (width - len(shown)) // 2)
        screen.put(nx, cur_y, shown, "grey", dim=True)
        cur_y += 1
    return cur_y


def _goods(
    state: GameState, merchant: Entity, selling: bool, rdef: dict[str, Any]
) -> list[list[Entity]]:
    """Return piles of identical goods, in the order of the inventory."""
    sections = pack_sections(state, state.player() if selling else merchant, rdef)
    return [pile for _, _, piles in sections for pile in piles]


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
        footer=format_hint_bar([*hints, "[UP/DOWN/letter] choose"], screen.width),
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

    sections = pack_sections(state, player if selling else merchant, rdef)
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
    first = max(0, lines_shown.index(cursor) - rows + 1) if goods else 0
    for y, entry in enumerate(lines_shown[first : first + rows], top):
        if isinstance(entry, tuple):
            heading, tint = entry
            if heading == "Equipped" and selling:
                heading += " (not for sale)"
            screen.put(box.left, y, heading[: list_w - 1], tint, bold=True)
            continue
        idx, pile = entry, goods[entry]
        item = pile[0]
        price = (sell_price if selling else buy_price)(state, item, rules)
        worn = " [equipped]" if item.id in player.equipment.values() else ""
        letter = f"{chr(ord('a') + idx)})" if idx < 26 else "  "
        cost = f"{price:>5}" if price else "    -"
        qty = pile_qty(pile)
        tail = f" x{qty}" if qty > 1 else worn
        room = list_w - len(cost) - 2 - len(tail)
        name = f"{letter} {item.glyph} {item.name}"[:room] + tail
        here = idx == cursor
        dear = bool(worn) if selling else price > purse
        screen.put(box.left, y, name, "grey" if dear else item_color(item, rdef, tick), bold=here)
        screen.put(box.left + list_w - len(cost) - 1, y, cost, "grey" if dear else "yellow")
        if here:
            screen.put(box.left - 1, y, ">*"[tick % 2], "yellow", bold=True)

    bottom = box.top + box.height - 1
    if wide:
        pane_top = top - 2
        pane_bottom = bottom
        pane_h = max(1, pane_bottom - pane_top)
        div_x = box.left + list_w
        for dy in range(pane_top, pane_bottom):
            screen.put(div_x, dy, ":", "grey", dim=True)
        x = div_x + 2
        width = box.left + box.width - x
        if goods:
            item = goods[cursor][0]
            title_color = item_color(item, rdef, tick) if item.state.get("unique") else item.color
            screen.put(x, pane_top, item.name[:width], title_color, bold=True)
            lines = _detail_lines(state, item, rules, width)
            while lines and not lines[0][0]:
                lines.pop(0)
            detail_reserve = min(len(lines), max(6, pane_h // 2))
            art_h = max(6, min(18, pane_h - 2 - detail_reserve))
            cur_y = _draw_art_block(
                screen,
                picture,
                _ICONS[_kind(item, rdef)],
                item.color,
                x,
                pane_top + 1,
                width,
                art_h,
                art_style=art_style,
                note=picture_note,
                tick=tick,
                pane_bottom=pane_bottom,
            )
            if cur_y < pane_bottom - 1:
                cur_y += 1
            for i, (line, color) in enumerate(lines[: max(0, pane_bottom - cur_y)]):
                screen.put(x, cur_y + i, line[:width], color)
        else:
            screen.put(x, pane_top, merchant.name[:width], "yellow", bold=True)
            _draw_art_block(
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
) -> bool:
    """Trade until the player leaves. Returns whether anything changed hands."""
    rdef = rules.define()
    selling, cursor, tick, traded = False, 0, 0, False
    said = f"{merchant.name} shows you what is for sale."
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
        if key == "ESC":
            return traded
        if key in ("\t", "LEFT", "RIGHT"):
            selling, said, asked = not selling, "", None
            worn_ids = set(state.player().equipment.values())
            offers = _goods(state, merchant, selling, rdef)
            # Start below what is worn, which can't be sold.
            cursor = next((i for i, p in enumerate(offers) if p[0].id not in worn_ids), 0)
        elif key in ("DOWN", "SCROLL_DOWN"):
            cursor += 1
        elif key in ("UP", "SCROLL_UP"):
            cursor -= 1
        elif len(key) == 1 and "a" <= key <= "z" and ord(key) - ord("a") < len(goods):
            cursor = ord(key) - ord("a")
        elif key == "ENTER" and goods:
            item = goods[cursor][0]
            worn = item.id in state.player().equipment.values()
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
