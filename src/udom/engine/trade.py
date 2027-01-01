"""Merchants at dungeon entrances: their stock, and what they ask and pay."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from udom.engine import feats
from udom.engine.actions import _item_dict, _merge_or_append
from udom.engine.books import books_for_sale, scripture
from udom.engine.bosses import forge_unique
from udom.engine.cues import cue
from udom.engine.entities import Entity
from udom.engine.items import (
    _effective_attr,
    is_ammo_item,
    is_lockpick,
    item_ammo_type,
    item_qty,
    other_set,
    player_carried_ammo_types,
)
from udom.engine.loot import roll_ammo_template, roll_item
from udom.engine.recognition import recognize
from udom.engine.rng import Rng, derive_seed
from udom.engine.skills import skill_ranks
from udom.rules.api import Ctx
from udom.rules.client import RulesInterface, snapshot_entity
from udom.rules.content import stat_name

if TYPE_CHECKING:
    from udom.engine.game import GameState
    from udom.engine.level import Level

RESTOCK_TURNS = 1500
_ASSORTMENT = 6  # Raise it when `_STOCK` changes, so merchants in saves restock at once.
_VARIETY_TRIES = 8  # Rolls for something that isn't in the stock yet.
# How many items of these categories a merchant has.
_STOCK: tuple[tuple[tuple[str, ...], int], ...] = (
    (("food",), 3),
    (("drink",), 2),
    (("potion",), 4),
    (("weapon",), 3),
    (("armor", "shield"), 4),
    (("missile",), 2),
    (("scroll",), 1),
    (("ring", "amulet"), 1),
    (("tool",), 1),
)
# What a priest has instead. Books come on top.
_PRIEST_STOCK: tuple[tuple[tuple[str, ...], int], ...] = (
    (("scroll",), 4),
    (("potion",), 5),
)
# Goods are better than what the dungeon behind the merchant drops.
_DANGER_ABOVE = 2
# A merchant's unique item is like that of a boss on the first floor of such a dungeon.
_UNIQUE_POWER = 4
UNIQUE_MIN, UNIQUE_MAX = 500, 5000
# The share of its value paid for an item, before charisma and haggling.
_SELL_SHARE, _SELL_MIN, _SELL_MAX = 0.35, 0.2, 0.5
_STRAYS = 8  # A merchant doesn't walk further than this from their entrance.


def ensure_merchants(state: GameState, level: Level, rules_def: dict[str, Any]) -> None:
    """Post a merchant next to every dungeon entrance that never had one."""
    if level.kind != "overworld_chunk":
        return
    for ex in level.exits:
        x, y = int(ex["pos"][0]), int(ex["pos"][1])
        if ex.get("merchant") is None and level.tile_at(x, y) == "dungeon_entrance":
            ex["merchant"] = _post_merchant(state, level, x, y, rules_def).id
    _find_again(state, level)


def _find_again(state: GameState, level: Level) -> None:
    """Correct the merchants of the entrances. Older copies of universes have wrong ids."""
    here = {
        e.id: (e.pos[1], e.pos[2])
        for e in state.entities.actors_on(level.id)
        if is_merchant(e) and "priest" not in e.tags and e.pos is not None
    }
    lost = [e for e in level.exits if e.get("merchant") not in (None, *here)]
    free = set(here) - {e.get("merchant") for e in level.exits}
    pairs = sorted(
        (max(abs(here[i][0] - e["pos"][0]), abs(here[i][1] - e["pos"][1])), i, n)
        for i in free
        for n, e in enumerate(lost)
    )
    for far, who, n in pairs:
        if far <= _STRAYS and who in free and lost[n]["merchant"] not in here:
            lost[n]["merchant"] = who
            free.remove(who)


def _post_merchant(
    state: GameState, level: Level, x: int, y: int, rules_def: dict[str, Any]
) -> Entity:
    from udom.gen.fallback.names import npc_name

    terrain = {t["id"]: t for t in rules_def.get("terrain", ())}
    beside = ((0, -1), (0, 1), (1, -1), (-1, -1), (1, 1), (-1, 1))
    around = [(x + dx, y + dy) for dx, dy in beside]
    # The road can be the only way in, and nobody can pass a merchant.
    around = [p for p in around if not level.in_bounds(*p) or level.tile_at(*p) != "road"] or around

    def _fits(tx: int, ty: int) -> bool:
        tdef = terrain.get(level.tile_at(tx, ty), {})
        return (
            bool(tdef.get("passable"))
            and "hazard" not in tdef.get("tags", ())
            and level.exit_at(tx, ty) is None
        )

    free = [
        p for p in around if level.in_bounds(*p) and not state.entities.actor_at(level.id, *p)
    ]
    spot = next((p for p in free if _fits(*p)), None)
    if spot is None:
        spot = free[0] if free else around[0]
        level.set_tile(*spot, "grass")
    rng = Rng(derive_seed(state.seed, f"{level.id}:merchant:{x},{y}"))
    merchant = state.entities.create(
        "actor",
        npc_name(rng, "Merchant", rules_def.get("places", {}).get("first_names")),
        "t",
        "magenta",
        pos=(level.id, *spot),
        template_id="npc_merchant",
        tags={"npc", "peaceful", "merchant"},
        stats={"hp": 30.0, "hp_max": 30.0, "str": 8.0, "dex": 8.0, "cha": 12.0, "level": 1.0},
        faction="peaceful",
        ai="peaceful",
    )
    restock(state, merchant, level.danger, rules_def)
    return merchant


def is_merchant(actor: Entity) -> bool:
    """Tell whether an actor buys and sells."""
    return "merchant" in actor.tags


def merchant_at(state: GameState, x: int, y: int) -> Entity | None:
    """Return the merchant on a tile of the current level, if one stands there."""
    actor = state.entities.actor_at(state.current_level_id, x, y)
    return actor if actor is not None and is_merchant(actor) else None


def restock(state: GameState, merchant: Entity, danger: int, rules_def: dict[str, Any]) -> None:
    """Replace the goods of a merchant or priest, except for unique ones."""
    from udom.engine.priests import god_of

    priest = "priest" in merchant.tags
    rng = Rng(derive_seed(state.seed, f"stock:{merchant.id}:{state.turn}"))
    kept: list[int] = []
    for iid in merchant.inventory:
        item = state.entities.get(iid)
        if item is not None and item.state.get("unique"):
            kept.append(iid)
        else:
            state.entities.remove(iid)
    merchant.inventory = kept
    seen: set[str] = set()
    for categories, count in _PRIEST_STOCK if priest else _STOCK:
        odds = {category: 1 for category in categories}
        for _ in range(count):
            for _ in range(_VARIETY_TRIES):
                tpl = roll_item(rules_def, rng, danger + _DANGER_ABOVE, odds)
                if tpl is None or tpl["id"] not in seen:
                    break
            if tpl is not None and not (priest and tpl["id"] in seen):
                seen.add(tpl["id"])
                ent = _new_item(state, tpl)
                if is_ammo_item(tpl, rules_def):
                    base_b = max(12, int(tpl.get("stats", {}).get("bundle", 12) or 12))
                    ent.qty = rng.randint(base_b, base_b * 2)
                elif is_lockpick(tpl):
                    ent.qty = rng.randint(3, 6)
                merchant.inventory.append(ent.id)
    # Guarantee ammo bundles for EVERY ranged weapon ammo type the player carries.
    carried_types = () if priest else player_carried_ammo_types(state, rules_def)
    for atype in carried_types:
        tpl = roll_ammo_template(
            rules_def, rng, danger + _DANGER_ABOVE, [atype], force_preferred=True
        )
        if tpl is not None and item_ammo_type(tpl, rules_def) == atype and tpl["id"] not in seen:
            seen.add(tpl["id"])
            ent = _new_item(state, tpl)
            base_b = max(16, int(tpl.get("stats", {}).get("bundle", 12) or 12))
            ent.qty = rng.randint(base_b, base_b + 14)
            merchant.inventory.append(ent.id)
    _offer_unique(state, merchant, danger, rules_def)
    if priest and (god := god_of(state, merchant)) is not None:
        merchant.inventory.append(scripture(state, god, rules_def).id)
    merchant.inventory += [b.id for b in books_for_sale(state, merchant, danger, rules_def)]
    merchant.state["stocked"] = state.turn
    merchant.state["assortment"] = _ASSORTMENT


def _offer_unique(
    state: GameState, merchant: Entity, danger: int, rules_def: dict[str, Any]
) -> None:
    """Give a merchant the one unique item they ever have. It suits the hero, so it needs one."""
    if "priest" in merchant.tags or merchant.state.get("had_unique"):
        return
    if state.entities.get(state.player_id) is None:
        return
    from udom.gen.fallback.names import npc_name

    rng = Rng(derive_seed(state.seed, f"{merchant.id}:unique"))
    names = rules_def.get("places", {}).get("first_names")
    owner = npc_name(rng, "Owner", names).split(" the ", 1)[0]
    item = forge_unique(
        state, rng, danger + _UNIQUE_POWER, owner, f"It once belonged to {owner}.", rules_def
    )
    merchant.state["had_unique"] = True
    if item is not None:
        item.state["asking"] = _asking(item)
        merchant.inventory.insert(0, item.id)


def _asking(item: Entity) -> int:
    """Return the price of a unique item before haggling. Strong effects cost far more."""
    stats = item.stats
    score = sum(v for k, v in stats.items() if k.endswith("_bonus"))
    score += 0.6 * stats.get("armor", 0.0) + 0.4 * stats.get("to_hit", 0.0)
    score += 0.3 * (stats.get("dmg_min", 0.0) + stats.get("dmg_max", 0.0))
    return max(UNIQUE_MIN, min(UNIQUE_MAX, round(score * score) * 10))


def unique_offer(state: GameState, merchant: Entity) -> Entity | None:
    """Return the unique item a merchant brought to sell, if it is still there."""
    goods = (state.entities.get(iid) for iid in merchant.inventory)
    return next((i for i in goods if i is not None and i.state.get("asking")), None)


def _new_item(state: GameState, tpl: dict[str, Any]) -> Entity:
    from udom.gen.fallback._common import spawn_entity_from_template

    item = spawn_entity_from_template(state.entities, "item", tpl, "", 0, 0)
    item.pos = None
    return item


def greet(state: GameState, merchant: Entity, rules_def: dict[str, Any]) -> None:
    """Bring in new goods if the last delivery was long ago or an older version made it."""
    waited = state.turn - int(merchant.state.get("stocked", 0))
    if waited >= RESTOCK_TURNS or merchant.state.get("assortment") != _ASSORTMENT:
        restock(state, merchant, state.current_level().danger, rules_def)
        state.add_message(f"{merchant.name} has new goods.")
    # The first merchants are posted before there is a hero.
    _offer_unique(state, merchant, state.current_level().danger, rules_def)


# --- Prices -------------------------------------------------------------------------------


def bargaining(state: GameState) -> tuple[int, int]:
    """Return the hero's charisma with worn items, and the haggling rank."""
    snap = snapshot_entity(state.player(), state.entities)
    return (
        round(_effective_attr(snap, "cha")),
        skill_ranks(snap.state, equipment=snap.equipment)["persuasion"],
    )


def buy_price(state: GameState, item: Entity, rules: RulesInterface) -> int:
    """Return what a merchant asks for an item or ammo stack."""
    asking = item.state.get("asking")
    ware = _item_dict(item)
    if asking:
        ware["stats"] = {**ware["stats"], "value": float(asking)}
    unit = max(
        1,
        int(
            rules.price(
                Ctx(
                    rng=Rng(derive_seed(state.seed, f"price:{item.id}")),
                    turn=state.turn,
                    actor=snapshot_entity(state.player(), state.entities),
                    item=ware,
                )
            )
        ),
    )
    if asking:
        unit = max(UNIQUE_MIN, min(UNIQUE_MAX, unit))
    return unit * item_qty(item)


def sell_price(state: GameState, item: Entity, rules: RulesInterface) -> int:
    """Return what a merchant pays. It is always less than the price of the same item."""
    charisma, haggling = bargaining(state)
    share = _SELL_SHARE + (charisma - 10) * 0.015 + haggling * 0.02
    share = max(_SELL_MIN, min(_SELL_MAX, share))
    worth = int(float(item.stats.get("value", 0)) * share) * item_qty(item)
    return max(0, min(worth, buy_price(state, item, rules) - 1))


def rates(state: GameState, rules: RulesInterface) -> tuple[int, int]:
    """Return what the hero pays and gets, in percent of an item's value."""
    sample = Entity(id=0, kind="item", name="", glyph="", color="", stats={"value": 1000.0})
    return round(buy_price(state, sample, rules) / 10), sell_price(state, sample, rules) // 10


def buy(state: GameState, merchant: Entity, item_id: int, rules: RulesInterface) -> str:
    """Buy an item. Returns what the merchant says."""
    item = state.entities.get(item_id)
    if item is None or item_id not in merchant.inventory:
        return "That is not for sale."
    player = state.player()
    cost = buy_price(state, item, rules)
    money = stat_name(rules.define(), "gold").lower()
    purse = int(player.stats.get("gold", 0))
    if cost > purse:
        return f"{item.name} costs {cost} {money}. You need {cost - purse} more."
    if feats.is_free(state, merchant, item):
        cost = 0
    player.stats["gold"] = float(player.stats.get("gold", 0)) - cost
    merchant.inventory.remove(item_id)
    recognize(state, item)
    feats.appraise(state, item, rules.define(), bought=True)
    qty = item_qty(item)
    name = item.name
    _merge_or_append(state, player, item, rules.define())
    label = f"{qty} {name}" if qty > 1 else name
    text = f"You buy {label} for {cost} {money}."
    cue(state, "coins")
    if item.state.get("unique"):
        cue(state, "unique")
    state.add_message(text)
    if (extra := feats.gift_with(state, merchant)) is not None:
        merchant.inventory.remove(extra.id)
        recognize(state, extra)
        _merge_or_append(state, player, extra, rules.define())
    from udom.gm.quests import settle

    settle(state, rules)
    return text


def sell(state: GameState, merchant: Entity, item_id: int, rules: RulesInterface) -> str:
    """Sell an item from the pack. Returns what the merchant says."""
    player = state.player()
    item = state.entities.get(item_id)
    if item is None or item_id not in player.inventory:
        return "You don't have that."
    if item_id in player.equipment.values():
        return f"You are using {item.name}. Take it off first."
    if item_id in other_set(player):
        return f"{item.name} belongs to your other weapon set. Equip it and take it off first."
    paid = sell_price(state, item, rules)
    if paid <= 0:
        return f"{item.name} is worth nothing to me."
    recognize(state, item)
    qty = item_qty(item)
    name = item.name
    player.inventory.remove(item_id)
    merchant.inventory.append(item_id)
    cue(state, "coins")
    player.stats["gold"] = float(player.stats.get("gold", 0)) + paid
    label = f"{qty} {name}" if qty > 1 else name
    text = f"You sell {label} for {paid} {stat_name(rules.define(), 'gold').lower()}."
    state.add_message(text)
    from udom.gm.quests import on_item_sold

    on_item_sold(state, merchant, item, paid, rules)
    return text
