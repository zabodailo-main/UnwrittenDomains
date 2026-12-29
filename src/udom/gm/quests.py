"""Delivery quests: people ask the hero to find an item and bring it to somebody elsewhere.

The game picks real people, places and items and checks the delivery itself. The AI only words it.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterator
from typing import TYPE_CHECKING, Any

from udom.engine.rng import Rng, derive_seed
from udom.gm.autopilot import _DIRECTION_NAMES, bearing
from udom.rules.api import chebyshev

if TYPE_CHECKING:
    from udom.engine.entities import Entity
    from udom.engine.game import GameState
    from udom.engine.level import Level
    from udom.rules.client import RulesInterface

MAX_OPEN = 3
_NEAREST = 4  # The destination is one of so many places.
_KINDS = ("weapon", "shield")
_REWARD_KILLS = 10
_WORK_RE = re.compile(
    r"\b(quests?|work|jobs?|tasks?|errands?|missions?|bount(?:y|ies)|hire|hiring|"
    r"(?:can|could|may) i help|need(?: any| some| my)? help)\b",
    re.IGNORECASE,
)

Spot = tuple[int, int]


def asks_for_work(text: str) -> bool:
    return _WORK_RE.search(text) is not None


def open_quests(state: GameState) -> list[dict[str, Any]]:
    """Return the open quests, after closing those whose recipient is dead."""
    for quest in state.quests:
        if quest["status"] == "open" and state.entities.get(quest["to_id"]) is None:
            quest["status"] = "failed"
            state.add_message(
                f"Quest failed: {quest['to']} is dead. You can keep the {quest['item']}.",
                "important",
            )
    return [q for q in state.quests if q["status"] == "open"]


def world_spot(state: GameState, level_id: str, pos: Spot | None = None) -> Spot | None:
    """Return where a tile is on the world map. Inside a place, that is its entrance."""
    level = state.levels.get(level_id)
    seen = set()
    while level is not None and level.kind != "overworld_chunk" and level.id not in seen:
        seen.add(level.id)
        out = next((e for e in level.exits if e.get("kind") in ("up", "leave")), None)
        if out is None or out.get("to_level") is None:
            return None
        pos = (int(out["to_pos"][0]), int(out["to_pos"][1]))
        level = state.levels.get(str(out["to_level"]))
    if level is None or level.chunk_coord is None:
        return None
    x, y = pos or (level.width // 2, level.height // 2)
    return level.chunk_coord[0] * level.width + x, level.chunk_coord[1] * level.height + y


def _hero_spot(state: GameState) -> Spot | None:
    pos = state.player().pos
    return world_spot(state, pos[0], (pos[1], pos[2])) if pos is not None else None


def current_quest(state: GameState) -> dict[str, Any] | None:
    """Return the open quest that the map points to: the chosen one, or else the newest."""
    mine = [
        q for q in state.quests if q["status"] == "open" and state.entities.get(q["to_id"])
    ]
    return max(mine, key=lambda q: (bool(q.get("chosen")), q["id"]), default=None)


def choose(state: GameState, quest: dict[str, Any]) -> None:
    """Make ``quest`` the current one."""
    for other in state.quests:
        other.pop("chosen", None)
    quest["chosen"] = True


def _goal_tile(state: GameState, quest: dict[str, Any]) -> tuple[str, int, int] | None:
    """Return where the next step of ``quest`` leads, in step with ``next_step``."""
    pack, worn = _copies(state, quest)
    if pack or worn:
        target = state.entities.get(quest["to_id"])
        return target.pos if target is not None else None
    source = quest["source"]
    if source is not None:
        level = state.levels.get(source["map"])
        ex = level.exit_at(*source["pos"]) if level is not None else None
        if ex is not None and ex.get("to_level") not in state.levels:
            return source["map"], int(source["pos"][0]), int(source["pos"][1])
    here = state.current_level_id
    lying = [
        e.pos
        for e in state.entities.all()
        if e.kind == "item" and e.template_id == quest["template"] and e.pos is not None
    ]
    if lying:
        return min(lying, key=lambda pos: (pos[0] != here, pos))
    # Any new floor has one: the next one down, or else the nearest dungeon.
    for ex in state.current_level().exits:
        if ex.get("kind") == "down" and ex.get("to_level") not in state.levels:
            return here, int(ex["pos"][0]), int(ex["pos"][1])
    start = _hero_spot(state)
    fresh = [
        (chebyshev(start, spot), level.id, int(ex["pos"][0]), int(ex["pos"][1]))
        for level, ex, spot in _entrances(state, "dungeon")
        if start is not None and ex.get("to_level") not in state.levels
    ]
    return min(fresh)[1:] if fresh else None


def _ways_in(state: GameState, goal: tuple[str, int, int]) -> dict[str, Spot]:
    """Return, for the goal's level and all levels around it, the tile that leads there."""
    ways: dict[str, Spot] = {}
    level_id, x, y = goal
    while level_id in state.levels and level_id not in ways:
        ways[level_id] = (x, y)
        out = next(
            (e for e in state.levels[level_id].exits if e.get("kind") in ("up", "leave")), None
        )
        if out is None or out.get("to_level") is None:
            break
        level_id, x, y = str(out["to_level"]), int(out["to_pos"][0]), int(out["to_pos"][1])
    return ways


def pointer(state: GameState) -> tuple[Spot, bool] | None:
    """Return the tile of this map that the current quest leads to.

    If the flag is set, the goal is on another map, and the tile only gives the direction.
    """
    quest = current_quest(state)
    hero = state.player().pos
    goal = _goal_tile(state, quest) if quest is not None else None
    if goal is None or hero is None:
        return None
    level = state.current_level()
    ways = _ways_in(state, goal)
    if level.id in ways:
        return ways[level.id], False
    if level.kind == "dungeon":
        up = next((e for e in level.exits if e.get("kind") == "up"), None)
        return ((int(up["pos"][0]), int(up["pos"][1])), False) if up is not None else None
    here, there = _hero_spot(state), world_spot(state, goal[0], goal[1:])
    if here is None or there is None or here == there:
        return None
    return (hero[1] + there[0] - here[0], hero[2] + there[1] - here[1]), True


def _way(start: Spot | None, goal: Spot | None) -> str:
    if start is None or goal is None:
        return "far from here"
    dx, dy = goal[0] - start[0], goal[1] - start[1]
    if (dx, dy) == (0, 0):
        return "right here"
    steps = max(abs(dx), abs(dy))
    count = f"{steps} step{'s' * (steps != 1)}"
    return f"{_DIRECTION_NAMES[bearing(dx, dy)]} of here, about {count}"


def _entrances(state: GameState, kind: str) -> Iterator[tuple[Level, dict[str, Any], Spot]]:
    for level in list(state.levels.values()):
        if level.kind != "overworld_chunk":
            continue
        for ex in level.exits:
            is_town = level.tile_at(int(ex["pos"][0]), int(ex["pos"][1])) == "town_gate"
            spot = world_spot(state, level.id, (int(ex["pos"][0]), int(ex["pos"][1])))
            if ex.get("loc_kind", "town" if is_town else "dungeon") == kind and spot is not None:
                yield level, ex, spot


def _place_name(ex: dict[str, Any]) -> str:
    return str(ex.get("name", "")).split(" (D")[0]


def _people(state: GameState, level_id: str) -> list[Entity]:
    return [
        e
        for e in state.entities.actors_on(level_id)
        if "npc" in e.tags and e.faction == "peaceful" and "merchant" not in e.tags
    ]


def _recipient(
    state: GameState, giver: Entity, rules_def: dict[str, Any], rng: Rng
) -> tuple[Entity, str] | None:
    """Pick somebody in another place nearby, and return them with the name of the place."""
    from udom.engine.level import ensure_overworld_chunk, provide_location_level

    here = _hero_spot(state)
    if giver.pos is None or here is None:
        return None
    home = giver.pos[0]

    def _choices() -> list[tuple[int, str, Level, dict[str, Any] | None]]:
        towns = [
            (chebyshev(here, spot), _place_name(ex), level, ex)
            for level, ex, spot in _entrances(state, "town")
            if ex.get("to_level") != home
        ]
        camps = [
            (chebyshev(here, spot), level.name, level, None)
            for level in state.levels.values()
            if level.kind == "overworld_chunk" and level.id != home and _people(state, level.id)
            if (spot := world_spot(state, level.id)) is not None
        ]
        return sorted([*towns, *camps], key=lambda c: (c[0], c[1]))

    found = _choices()
    if not any(ex is not None for *_, ex in found):
        width, height = state.overworld.chunk_size
        cx, cy = here[0] // width, here[1] // height
        for dx, dy in ((1, 0), (0, 1), (-1, 0), (0, -1)):
            ensure_overworld_chunk(state, cx + dx, cy + dy, rules_def)
        found = _choices()
    near = found[:_NEAREST]
    while near:
        _, name, level, ex = near.pop(rng.randrange(len(near)))
        level_id = level.id
        if ex is not None:
            if ex.get("to_level") not in state.levels:
                # The people of a town exist once it does.
                if provide_location_level(state, level, ex, rules_def) is None:
                    continue
                ex["unseen"] = True
            level_id = str(ex["to_level"])
        busy = {q["to_id"] for q in state.quests if q["status"] == "open"}
        people = [p for p in _people(state, level_id) if p.id not in busy]
        first = giver.name.split()[0]
        people = [p for p in people if p.name.split()[0] != first] or people
        if people:
            return rng.choice(people), name
    return None


def offer(state: GameState, giver: Entity, rules_def: dict[str, Any]) -> dict[str, Any] | None:
    """Create a quest from ``giver``, or return ``None`` if there is nothing to do."""
    from udom.engine.loot import _affordable

    if giver.faction != "peaceful" or len(open_quests(state)) >= MAX_OPEN:
        return None
    rng = state.rng.stream("quests")
    hero = state.player()
    level = int(hero.stats.get("level", 1))
    carried = {i.template_id for i in _carried(state)}
    wanted = {q["template"] for q in state.quests if q["status"] == "open"}
    goods = [
        t
        for t in _affordable(list(rules_def.get("item_templates", ())), level)
        if t.get("category") in _KINDS and t["id"] not in carried | wanted
    ]
    found = _recipient(state, giver, rules_def, rng) if goods else None
    if found is None:
        return None
    recipient, place = found
    item = rng.choice(goods)
    here = _hero_spot(state)
    unseen = [
        (chebyshev(here, spot), _place_name(ex), src.id, list(ex["pos"]))
        for src, ex, spot in _entrances(state, "dungeon")
        if here is not None and ex.get("to_level") not in state.levels
    ]
    source = min(unseen, default=None)
    quest = {
        "id": len(state.quests) + 1,
        "status": "open",
        "from": giver.name,
        "from_id": giver.id,
        "to": recipient.name,
        "to_id": recipient.id,
        "place": place,
        "level": recipient.pos[0] if recipient.pos is not None else "",
        "item": str(item["name"]),
        "template": str(item["id"]),
        "source": {"name": source[1], "map": source[2], "pos": source[3]} if source else None,
    }
    state.quests.append(quest)
    return quest


def _carried(state: GameState) -> list[Entity]:
    hero = state.player()
    ids = [*hero.inventory, *hero.equipment.values()]
    return [i for iid in dict.fromkeys(ids) if (i := state.entities.get(iid)) is not None]


def _copies(state: GameState, quest: dict[str, Any]) -> tuple[list[Entity], bool]:
    """Return the copies in the pack, cheapest first, and whether one is worn or wielded."""
    worn = set(state.player().equipment.values())
    items = [i for i in _carried(state) if i.template_id == quest["template"]]
    pack = sorted(
        (i for i in items if i.id not in worn), key=lambda i: (i.stats.get("value", 0), i.id)
    )
    return pack, len(pack) < len(items)


def _a(name: str) -> str:
    return f"{'an' if name[:1].lower() in 'aeiou' else 'a'} {name}"


def goal(quest: dict[str, Any]) -> str:
    return f"bring {_a(quest['item'])} to {quest['to']} in {quest['place']}"


def next_step(state: GameState, quest: dict[str, Any]) -> str:
    """Say what to do next, and which way that is from where the hero is now."""
    here = _hero_spot(state)
    pack, worn = _copies(state, quest)
    target = state.entities.get(quest["to_id"])
    hero = state.player()
    there = ""
    if target is not None and target.pos is not None and hero.pos is not None:
        if target.pos[0] == hero.pos[0]:
            there = f"{quest['to']} is {_way(hero.pos[1:], target.pos[1:])}"
        else:
            there = f"{quest['place']} is {_way(here, world_spot(state, target.pos[0]))}"
    if pack:
        return f"You have the {quest['item']}. {there}."
    if worn:
        return f"Take the {quest['item']} off before you hand it over. {there}."
    source = quest["source"]
    if source is not None:
        level = state.levels.get(source["map"])
        ex = level.exit_at(*source["pos"]) if level is not None else None
        if ex is not None and ex.get("to_level") not in state.levels:
            spot = world_spot(state, source["map"], (source["pos"][0], source["pos"][1]))
            return f"One lies in {source['name']}, {_way(here, spot)}. {there}."
        if ex is not None and _on_floor(state, quest, str(ex["to_level"])):
            return f"One lies on the first floor of {source['name']}. {there}."
    return f"Dungeon floors you haven't entered yet have {_a(quest['item'])}. {there}."


def _on_floor(state: GameState, quest: dict[str, Any], level_id: str = "") -> bool:
    return any(
        e.kind == "item"
        and e.template_id == quest["template"]
        and e.pos is not None
        and level_id in ("", e.pos[0])
        for e in state.entities.all()
    )


def plant_items(state: GameState, level: Level, rules_def: dict[str, Any]) -> None:
    """Make sure that a wanted item can be found: put it on a new dungeon floor."""
    from udom.engine.loot import _drop
    from udom.engine.needs import free_tiles

    for quest in open_quests(state):
        pack, worn = _copies(state, quest)
        if pack or worn or _on_floor(state, quest):
            continue
        source = quest["source"]
        if source is not None:
            outside = state.levels.get(source["map"])
            ex = outside.exit_at(*source["pos"]) if outside is not None else None
            if ex is not None and ex.get("to_level") not in state.levels:
                continue  # It waits in the dungeon that the quest names.
        tpl = next(
            (t for t in rules_def.get("item_templates", ()) if t["id"] == quest["template"]), None
        )
        tiles = free_tiles(state, level, rules_def)
        if tpl is None or not tiles:
            continue
        rng = Rng(derive_seed(state.seed, f"{level.id}:quest:{quest['id']}"))
        _drop(state, tpl, (level.id, *rng.choice(tiles)))


def announce(state: GameState) -> None:
    """Point the way for open quests when the hero arrives on another map."""
    level = state.current_level()
    for quest in open_quests(state):
        if level.kind == "overworld_chunk" or level.id == quest["level"]:
            state.add_message(f"Quest: {next_step(state, quest)}")


def kill_xp(rules_def: dict[str, Any], level: int) -> int:
    """Return the usual XP for a monster of ``level``, also above the strongest there is."""
    worth: dict[int, list[float]] = {}
    for tpl in rules_def.get("monster_templates", ()):
        if "boss" not in tpl.get("tags", ()):
            stats = tpl.get("stats", {})
            rank = max(1, int(stats.get("level", tpl.get("danger", 1))))
            worth.setdefault(rank, []).append(float(stats.get("xp_value", 10)))
    if not worth:
        return 10 * level
    rank = min(worth, key=lambda r: (abs(r - level), r))
    mean = sum(worth[rank]) / len(worth[rank])
    return max(1, round(mean * max(1.0, level / max(worth)) if level > max(worth) else mean))


def deliver(state: GameState, npc_id: int, rules: RulesInterface) -> dict[str, Any] | None:
    """Hand over what ``npc_id`` waits for and collect the reward, if the hero carries it."""
    from udom.engine.actions import check_level_up
    from udom.engine.loot import _add_gold
    from udom.engine.ops import apply_ops
    from udom.rules.content import stat_name
    from udom.story.chronicle import append_event

    for quest in open_quests(state):
        if quest["to_id"] != npc_id:
            continue
        pack, _ = _copies(state, quest)
        if not pack:
            continue
        hero, item = state.player(), pack[0]
        if item.qty > 1:
            item.qty -= 1
        else:
            hero.inventory.remove(item.id)
            state.entities.remove(item.id)
        quest["status"] = "done"
        rdef = rules.define()
        level = int(hero.stats.get("level", 1))
        roll = state.rng.stream("quests").randint(1, 10)
        percent = 50 + 10 * roll
        xp = max(1, kill_xp(rdef, level) * _REWARD_KILLS * percent // 100)
        state.add_message(
            f"Quest done: {quest['to']} takes the {quest['item']}. (+{xp} XP)", "important"
        )
        state.add_message(
            f"Reward: {_REWARD_KILLS} x {kill_xp(rdef, level)} XP, 1d10 = {roll} -> {percent}%",
            "math",
        )
        apply_ops(state, [{"op": "grant_xp", "target": hero.id, "amount": xp}], rdef)
        table = rdef.get("xp_table", ())
        if level >= len(table):
            # XP is of no use at the highest level.
            money = math.ceil(xp / 10)
            _add_gold(state, money)
            state.add_message(f"{quest['to']} also pays you {money} {stat_name(rdef, 'gold')}.")
        check_level_up(state, hero, rules)
        append_event(
            state,
            "quest",
            f"Brought {_a(quest['item'])} to {quest['to']} for {quest['from']}.",
            actors=[f"e:{hero.id}", f"e:{npc_id}"],
            weight=0.7,
            tags=["quest"],
        )
        return quest
    return None


def quest_talk(
    state: GameState, npc: Entity, text: str, rules: RulesInterface
) -> tuple[str, str, bool]:
    """Settle the quests of a conversation: hand over, remind, or offer a new one.

    Returns the facts for the AI, what the person says without AI, and whether a quest may still
    be offered if the AI finds that the hero asked for work.
    """
    done = deliver(state, npc.id, rules)
    if done is not None:
        note = f"The hero just gave you the {done['item']} from {done['from']}. Thank them."
        return note, f"'The {done['item']}! {done['from']} kept their word. Thank you.'", False
    mine = open_quests(state)
    waiting = next((q for q in mine if q["to_id"] == npc.id), None)
    if waiting is not None:
        step = next_step(state, waiting)
        state.add_message(f"Quest: {step}")
        note = f"You wait for {_a(waiting['item'])} from {waiting['from']}. The hero must bring it."
        return note, f"'I am still waiting for my {waiting['item']}.'", False
    given = next((q for q in mine if q["from_id"] == npc.id), None)
    if given is None and asks_for_work(text):
        if len(mine) >= MAX_OPEN:
            note = f"The hero has {MAX_OPEN} open errands. Say they should finish one first."
            return note, "'You have enough to do already. Finish something first.'", False
        given = offer(state, npc, rules.define())
        if given is None:
            note = "You have no work for the hero. Say so plainly and invent none."
            return note, "'I have no work for you.'", False
        return _tell(state, given)
    if given is not None:
        return (_tell(state, given) if asks_for_work(text) else (_facts(state, given), "", False))
    return (
        "You have offered no work. Do not invent any. If the hero asks for a quest, a job or how "
        "to help you, set `wants_work` to true and say only that you do have something.",
        "",
        True,
    )


def _facts(state: GameState, quest: dict[str, Any]) -> str:
    return (
        f"You gave the hero this errand: {goal(quest)}. {next_step(state, quest)} "
        "If it comes up, use exactly these names and directions and add no other task or reward."
    )


def _tell(state: GameState, quest: dict[str, Any]) -> tuple[str, str, bool]:
    announce_new(state, quest)
    return _facts(state, quest), f"'Please {goal(quest)}. They will reward you.'", False


def announce_new(state: GameState, quest: dict[str, Any]) -> None:
    state.add_message(
        f"Quest from {quest['from']}: {goal(quest)}. {next_step(state, quest)}", "important"
    )


def describe(state: GameState) -> str:
    """List the open quests for the chat."""
    mine = open_quests(state)
    done = sum(q["status"] == "done" for q in state.quests)
    if not mine:
        return f"No open quests ({done} done). Ask people for work: stand next to them, press T."
    lines = [f"Open quests ({done} done). /quests drop <number> gives one up."]
    for quest in mine:
        text = goal(quest)
        lines.append(f"  {quest['id']}. {text[0].upper()}{text[1:]}, for {quest['from']}.")
        lines.append(f"     {next_step(state, quest)}")
    return "\n".join(lines)


def drop(state: GameState, number: str) -> str:
    quest = next((q for q in open_quests(state) if str(q["id"]) == number), None)
    if quest is None:
        return "There is no open quest with that number. /quests lists them."
    quest["status"] = "dropped"
    return f"You gave up the quest: {goal(quest)}."


def known_places(state: GameState, limit: int = 40) -> list[dict[str, Any]]:
    """List towns and dungeons on the maps that exist, nearest first, with their people."""
    here = _hero_spot(state)
    if here is None:
        return []
    rows = [
        (chebyshev(here, spot), kind, ex, spot)
        for kind in ("town", "dungeon")
        for _, ex, spot in _entrances(state, kind)
    ]
    rows.sort(key=lambda r: (r[0], str(r[2].get("name", ""))))
    out = []
    for _, kind, ex, spot in rows[:limit]:
        entry: dict[str, Any] = {"name": _place_name(ex), "kind": kind, "way": _way(here, spot)}
        inside = ex.get("to_level")
        entry["entered"] = inside in state.levels and not ex.get("unseen")
        if kind == "town" and inside in state.levels:
            entry["people"] = [p.name for p in _people(state, str(inside))]
        out.append(entry)
    return out
