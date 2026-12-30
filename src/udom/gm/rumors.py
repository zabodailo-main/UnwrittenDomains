"""Rumors: gossip about a unique item nearby and about who has it, kept as a side quest.

Rumors are true and create no extra loot. Every dungeon has one boss with one unique item, and the
merchant at its entrance has another, so a rumor only settles early what these will have.
The AI may only word the gossip.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from udom.engine.items import format_item_label
from udom.gm import quests
from udom.rules.api import chebyshev
from udom.rules.content import stat_name

if TYPE_CHECKING:
    from udom.engine.entities import Entity
    from udom.engine.game import GameState
    from udom.engine.level import Level
    from udom.engine.rng import Rng
    from udom.rules.client import RulesInterface

MAX_RUMORS = 3
_NEAREST = 4  # A rumor is about one of so many items.
_BOSS_DEPTH = 2  # How much more dangerous the lower floors of a dungeon are than its first.
_BOSS_POWER = 7  # What a boss adds to the danger of its dungeon, for the strength of its item.
_TRADER_XP = 0.5
_MAX_STORY = 420
_RUMOR_RE = re.compile(
    r"\b(rumou?rs?|gossip|news|whispers?|heard any(?:thing)?|tell me a (?:story|tale))\b",
    re.IGNORECASE,
)
# Whoever lost the item. The words fit any age.
_VICTIMS = (
    "a local noble",
    "a rich traveler",
    "an old hunter",
    "a tax collector",
    "a famous duelist",
    "a retired captain",
)
_BOSS_STORIES = (
    "There is a rumor that {holder} in {place} killed {owner}, {role}, and took {item} from their "
    "dead fingers. Gruesome.",
    "They say {owner}, {role}, went into {place} and never came back. Now {holder} has {item}.",
    "You didn't hear it from me: {holder} robbed {owner}, {role}, and hides {item} at the bottom "
    "of {place}.",
)
_TRADER_STORIES = (
    "{owner}, {role}, died deep in debt. Now {holder} near {place} sells {item}. No shame at all.",
    "Have you seen what {holder} has near {place}? {item}! It belonged to {owner}, {role}. "
    "Nobody asks how it got there.",
)
_OWN_STORY = (
    "{holder} near {place} must be broke. Why else sell {item}, carried for half a lifetime? Sad."
)


def asks_for_rumors(text: str) -> bool:
    return _RUMOR_RE.search(text) is not None


def is_rumor(quest: dict[str, Any]) -> bool:
    return quests.quest_kind(quest) == "rumor"


def _open(state: GameState) -> list[dict[str, Any]]:
    return [q for q in quests.open_quests(state) if is_rumor(q)]


def _item(state: GameState, quest: dict[str, Any]) -> Entity | None:
    return state.entities.get(int(quest["item_id"]))


def _holder(state: GameState, item: Entity) -> Entity | None:
    """Return who has the item. A boss of a floor that doesn't exist yet is ``None``."""
    return state.entities.get(int(item.state.get("holder", -1)))


def _is_carried(state: GameState, item: Entity) -> bool:
    hero = state.player()
    return item.id in hero.inventory or item.id in hero.equipment.values()


def check(state: GameState, quest: dict[str, Any]) -> tuple[bool, str]:
    """Tell whether the item can still be had, and if not, why."""
    item = _item(state, quest)
    if item is not None and (
        item.pos is not None
        or "holder" not in item.state
        or _is_carried(state, item)
        or _holder(state, item) is not None
    ):
        return True, ""
    return False, f"Quest failed: {quest['item']} is lost."


# --- What there is to tell ----------------------------------------------------------------


def _give_past(item: Entity, owner: str, role: str) -> None:
    item.state["past"] = {"owner": owner, "role": role}


def _invent_victim(rng: Rng, rules_def: dict[str, Any]) -> tuple[str, str]:
    from udom.gen.fallback.names import npc_name

    names = rules_def.get("places", {}).get("first_names")
    return npc_name(rng, "Owner", names).split(" the ", 1)[0], rng.choice(_VICTIMS)


def _boss_item(
    state: GameState, level: Level, ex: dict[str, Any], rng: Rng, rules_def: dict[str, Any]
) -> tuple[str, Entity] | None:
    """Return the boss of a dungeon and its item, and settle both if nobody has met it yet."""
    from udom.engine.bosses import boss_of, forge_unique

    ruler = ex.get("ruler")
    if ruler is not None:
        item = state.entities.get(int(ruler["item"]))
        return (str(ruler["name"]), item) if item is not None else None
    prefix = quests._dungeon_prefix_from_exit(ex)
    floors = quests._dungeon_floors(state, prefix) if prefix is not None else []
    boss = next((b for f in floors if (b := boss_of(state, f.id)) is not None), None)
    if boss is None and any(all(e.get("kind") != "down" for e in f.exits) for f in floors):
        return None  # It is dead.
    if boss is not None and boss.inventory:
        item = state.entities.get(boss.inventory[0])
        return (boss.name, item) if item is not None else None
    danger = int(ex.get("danger", level.danger))
    template = ""
    if boss is not None:
        name, power = boss.name, int(boss.stats.get("danger", 1))
    else:
        template, name = quests._pick_boss_spec(rules_def, danger + _BOSS_DEPTH, rng)
        power = danger + _BOSS_POWER
    owner, role = _invent_victim(rng, rules_def)
    item = forge_unique(
        state, rng, max(1, power), owner, f"{name} took it from {owner}, {role}.", rules_def
    )
    if item is None:
        return None
    _give_past(item, owner, role)
    if boss is not None:
        boss.inventory.append(item.id)
        item.state["holder"] = boss.id
    else:
        ex["ruler"] = {"name": name, "template": template, "item": item.id}
    return name, item


def _trader_item(
    state: GameState, level: Level, ex: dict[str, Any], rng: Rng, rules_def: dict[str, Any]
) -> tuple[str, Entity] | None:
    from udom.engine.trade import _offer_unique, unique_offer

    trader = state.entities.get(int(ex.get("merchant") or -1))
    if trader is None:
        return None
    _offer_unique(state, trader, level.danger, rules_def)
    item = unique_offer(state, trader)
    if item is None:
        return None
    if "past" not in item.state:
        _give_past(item, item.name.split("'s ", 1)[0], rng.choice(_VICTIMS))
    item.state["holder"] = trader.id
    return trader.name, item


def _pick(
    state: GameState, rng: Rng, rules_def: dict[str, Any]
) -> tuple[bool, str, Entity, Level, dict[str, Any]] | None:
    here = quests._hero_spot(state)
    if here is None:
        return None
    known = {q["item_id"] for q in state.quests if is_rumor(q) and q["status"] in ("open", "done")}
    hunted = {
        (q["dungeon_map"], *q["dungeon_pos"])
        for q in state.quests
        if q["status"] == "open" and quests.quest_kind(q) == "boss_bounty"
    }
    places = sorted(
        quests._entrances(state, "dungeon"),
        key=lambda p: (chebyshev(here, p[2]), p[0].id, p[1]["pos"]),
    )
    by_kind: dict[bool, list[tuple[str, Entity, Level, dict[str, Any]]]] = {}
    for trades in (False, True):
        found = by_kind[trades] = []
        for level, ex, _ in places:
            if not trades and (level.id, *ex["pos"]) in hunted:
                continue
            look = _trader_item if trades else _boss_item
            hit = look(state, level, ex, rng, rules_def)
            if hit is not None and hit[1].id not in known:
                found.append((*hit, level, ex))
            if len(found) == _NEAREST:
                break
    trades = rng.randint(1, 3) == 1
    for kind in (trades, not trades):
        if by_kind[kind]:
            return kind, *rng.choice(by_kind[kind])
    return None


def _explore(state: GameState, rules_def: dict[str, Any]) -> None:
    """Create the maps around the hero, so that there is something to talk about."""
    from udom.engine.level import ensure_overworld_chunk

    here = quests._hero_spot(state)
    if here is None:
        return
    width, height = state.overworld.chunk_size
    for dx, dy in ((1, 0), (0, 1), (-1, 0), (0, -1)):
        ensure_overworld_chunk(state, here[0] // width + dx, here[1] // height + dy, rules_def)


def hear(
    state: GameState, teller: str, teller_id: int, rules_def: dict[str, Any]
) -> dict[str, Any] | None:
    """Return the rumor that a person knows, a new one if theirs is settled or forgotten."""
    told = next((q for q in _open(state) if q["from_id"] == teller_id), None)
    if told is not None:
        return told
    rng = state.rng.stream("rumors")
    pick = _pick(state, rng, rules_def)
    if pick is None:
        _explore(state, rules_def)
        pick = _pick(state, rng, rules_def)
    if pick is None:
        return None
    trades, holder, item, level, ex = pick
    past, place = item.state["past"], quests._place_name(ex)
    told_as = rng.choice(_TRADER_STORIES if trades else _BOSS_STORIES)
    if trades and holder.split(" the ", 1)[0] == past["owner"]:
        told_as = _OWN_STORY
    story = told_as.format(holder=holder, place=place, item=item.name, **past)
    quest: dict[str, Any] = {
        "id": len(state.quests) + 1,
        "kind": "rumor",
        "status": "open",
        "from": teller,
        "from_id": teller_id,
        "holder": holder,
        "trades": trades,
        "place": place,
        "dungeon_map": level.id,
        "dungeon_pos": [int(ex["pos"][0]), int(ex["pos"][1])],
        "item": item.name,
        "item_id": item.id,
        "label": format_item_label(item, rules_def=rules_def),
        "story": story,
    }
    if trades:
        money = stat_name(rules_def, "gold").lower()
        quest["price"] = f"{int(item.state['asking'])} {money}"
    state.quests.append(quest)
    _forget_oldest(state)
    return quest


def _forget_oldest(state: GameState) -> None:
    """Keep the latest rumors only, but never forget the one the hero follows."""
    mine = _open(state)
    for quest in [q for q in mine if not q.get("chosen")][: max(0, len(mine) - MAX_RUMORS)]:
        quest["status"] = "faded"
        state.add_message(f"You forget an older rumor: {goal(quest)}.")


# --- How it is told -----------------------------------------------------------------------


def talk(
    state: GameState, teller: str, teller_id: int, rules_def: dict[str, Any]
) -> tuple[dict[str, Any] | None, str, str]:
    """Return the rumor, the facts for the AI, and what the person says without AI."""
    quest = hear(state, teller, teller_id, rules_def)
    if quest is None:
        note = "You have heard nothing new. Say so, and invent no item, monster or place."
        return None, note, "'I have heard nothing new lately.'"
    state.add_message(
        f"Rumor from {teller}: {goal(quest)}. {quest['label']}. {next_step(state, quest)}",
        "important",
    )
    facts = (
        f"Tell this true rumor: {quest['story']} The item: {quest['label']}. "
        "Word it as juicy gossip in two or three short sentences, in your own voice, and end with "
        "a short reaction such as a sigh. Keep the names of the item, its holder and the place "
        "exactly as they are, hint at what the item does without numbers, and add no other item, "
        "reward or place."
    )
    return quest, facts, f"'{quest['story']}'"


def keep_wording(quest: dict[str, Any], reply: str) -> bool:
    """Keep the AI's gossip for the quest list, if it has the facts right. Tells whether it has."""
    holder = quest["holder"].split(" the ", 1)[0]
    owner, _, thing = quest["item"].rpartition("'s ")  # "Now she has his Ring" is fine too.
    names = (owner, thing, holder, quest["place"].removeprefix("The "))
    if len(reply) <= _MAX_STORY and all(name in reply for name in names):
        quest["story"] = reply
        return True
    return False


def goal(quest: dict[str, Any]) -> str:
    if quest["trades"]:
        return f"buy {quest['item']} from {quest['holder']} near {quest['place']}"
    return f"take {quest['item']} from {quest['holder']} in {quest['place']}"


def _dungeon_tile(quest: dict[str, Any]) -> tuple[str, int, int]:
    return quest["dungeon_map"], int(quest["dungeon_pos"][0]), int(quest["dungeon_pos"][1])


def next_step(state: GameState, quest: dict[str, Any]) -> str:
    item, hero = _item(state, quest), state.player()
    holder = _holder(state, item) if item is not None else None
    level_id, x, y = _dungeon_tile(quest)
    far = quests._way(quests._hero_spot(state), quests.world_spot(state, level_id, (x, y)))
    target = item.pos if item is not None and item.pos is not None else None
    if target is None and holder is not None:
        target = holder.pos
    near = ""
    if target is not None and hero.pos is not None and target[0] == hero.pos[0]:
        near = quests._way(hero.pos[1:], target[1:])
    if item is not None and item.pos is not None:
        return f"{quest['item']} lies on the ground, {near or 'in ' + quest['place']}. Pick it up."
    if quest["trades"]:
        where = near or f"next to the entrance of {quest['place']}, {far}"
        return f"{quest['holder']} is {where}. Walk into them to trade. Price: {quest['price']}."
    if near:
        return f"{quest['holder']} is {near}. Win the fight, then pick up the item."
    return f"{quest['holder']} rules the lowest floor of {quest['place']} ({far})."


def goal_tile(state: GameState, quest: dict[str, Any]) -> tuple[str, int, int] | None:
    item = _item(state, quest)
    if item is None:
        return None
    if item.pos is not None:
        return item.pos
    holder = _holder(state, item)
    if holder is not None and holder.pos is not None:
        return holder.pos
    return quests.way_down(state, *_dungeon_tile(quest))


# --- What happens to the item -------------------------------------------------------------


def crown(state: GameState, boss: Entity, ex: dict[str, Any]) -> None:
    """Give a new boss the item that rumors promised."""
    ruler = ex.pop("ruler", None)
    item = state.entities.get(int(ruler["item"])) if ruler is not None else None
    if item is not None:
        boss.inventory.append(item.id)
        item.state["holder"] = boss.id


def settle(state: GameState, rules: RulesInterface) -> None:
    """Complete rumors whose item the hero has. Runs after every turn and purchase."""
    if not any(q["status"] == "open" and is_rumor(q) for q in state.quests):
        return
    for quest in _open(state):
        item = _item(state, quest)
        if item is None or not _is_carried(state, item):
            continue
        item.state.pop("holder", None)
        quest["status"] = "done"
        quests._grant_quest_xp(
            state,
            rules,
            scale=_TRADER_XP if quest["trades"] else 1.0,
            done_msg=f"Quest done: the rumor was true, {quest['item']} is yours.",
            chronicle_text=f"Followed a rumor from {quest['from']} and got {quest['item']}.",
            actors=[f"e:{state.player_id}"],
        )
