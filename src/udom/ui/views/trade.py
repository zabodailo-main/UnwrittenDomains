"""Trade screen: buy from and sell to a merchant."""

from __future__ import annotations

import textwrap
from typing import TYPE_CHECKING, Any

from udom.engine.entities import Entity
from udom.engine.items import format_item_stats
from udom.engine.trade import bargaining, buy, buy_price, rates, sell, sell_price
from udom.rules.client import RulesInterface
from udom.rules.content import stat_name
from udom.ui.screen import Screen
from udom.ui.views.frame import render_fairy_frame, wait_animated_key
from udom.ui.views.inventory import _detail_lines, item_color, pack_sections
from udom.ui.views.status import format_hint_bar

if TYPE_CHECKING:
    from udom.engine.game import GameState

_WIDE = 70  # From this width on, everything about the chosen item is shown beside the list.
_HEAD_ROWS = 4


def _goods(
    state: GameState, merchant: Entity, selling: bool, rdef: dict[str, Any]
) -> list[list[Entity]]:
    """Return piles of identical goods. What the hero wears can't be sold and comes last."""
    sections = pack_sections(state, state.player() if selling else merchant, rdef)
    sections.sort(key=lambda section: section[0] == "Equipped")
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

    goods = _goods(state, merchant, selling, rdef)
    wide = box.width >= _WIDE
    list_w = box.width // 2 if wide else box.width
    # The last row is for the merchant's words, and on narrow screens one more for the stats.
    rows = max(1, box.height - _HEAD_ROWS - (1 if wide else 2))
    top = box.top + _HEAD_ROWS
    if not goods:
        text = "You have nothing to sell." if selling else "Everything is sold."
        screen.put(box.left, top, text[:list_w], "grey")
    first = max(0, cursor - rows + 1)
    for idx, pile in enumerate(goods[first : first + rows], first):
        item = pile[0]
        price = (sell_price if selling else buy_price)(state, item, rules)
        worn = " [worn]" if item.id in player.equipment.values() else ""
        letter = f"{chr(ord('a') + idx)})" if idx < 26 else "  "
        cost = f"{price:>5}" if price else "    -"
        tail = f" x{len(pile)}" if len(pile) > 1 else worn
        room = list_w - len(cost) - 2 - len(tail)
        name = f"{letter} {item.glyph} {item.name}"[:room] + tail
        here = idx == cursor
        y = top + idx - first
        dear = bool(worn) if selling else price > purse
        screen.put(box.left, y, name, "grey" if dear else item_color(item, rdef, tick), bold=here)
        screen.put(box.left + list_w - len(cost) - 1, y, cost, "grey" if dear else "yellow")
        if here:
            screen.put(box.left - 1, y, ">*"[tick % 2], "yellow", bold=True)

    bottom = box.top + box.height - 1
    if goods:
        item = goods[cursor][0]
        if wide:
            x = box.left + list_w + 2
            width = box.left + box.width - x
            screen.put(x, top - 2, item.name[:width], item.color, bold=True)
            lines = _detail_lines(state, item, rules, width)
            for i, (line, color) in enumerate(lines[:rows]):
                screen.put(x, top + i, line[:width], color)
        else:
            stats = format_item_stats(item, rules_def=rdef, include_slot=True, include_value=False)
            screen.put(box.left, bottom - 1, stats[: box.width], "cyan")
    screen.put(box.left, bottom, textwrap.shorten(said, box.width, placeholder="..."), "green")
    screen.refresh()


def run_trade(
    screen: Screen, state: GameState, merchant: Entity, rules: RulesInterface
) -> bool:
    """Trade until the player leaves. Returns whether anything changed hands."""
    rdef = rules.define()
    selling, cursor, tick, traded = False, 0, 0, False
    said = f"{merchant.name} shows you what is for sale."
    asked: int | None = None
    while True:
        goods = _goods(state, merchant, selling, rdef)
        cursor = max(0, min(cursor, len(goods) - 1))

        def _draw(t: int, selling: bool = selling, at: int = cursor, said: str = said) -> None:
            render_trade(
                screen, state, merchant, rules, selling=selling, cursor=at, said=said, tick=t
            )

        key, tick = wait_animated_key(screen, _draw, start_tick=tick)
        if key == "ESC":
            return traded
        if key in ("\t", "LEFT", "RIGHT"):
            selling, cursor, said, asked = not selling, 0, "", None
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
