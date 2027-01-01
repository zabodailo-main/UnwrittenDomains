"""Quests: deliveries, supplies for merchants, bounties, hunts, rescues, and altar deeds.

Who gives which kind depends on their role, see ``roles.py``.

All kinds share one list with one limit: a new quest pushes out the oldest. What people tell as
rumors is one of these kinds, see ``rumors.py``, and so is a place they showed the way to, see
``directions.py``.

The game picks real people, places, altars, bosses, and items and checks completion itself.
The AI only words the conversations.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

from udom.engine.cues import cue
from udom.engine.priests import god_of
from udom.engine.rng import Rng, derive_seed
from udom.gm import roles
from udom.gm.autopilot import _DIRECTION_NAMES, bearing
from udom.gods.pantheon import (
    DESECRATE_LOSS,
    altar_god_for_pos,
    is_altar_shattered,
    opposed_gods,
)
from udom.gods.religion import altar_key
from udom.rules.api import chebyshev

if TYPE_CHECKING:
    from udom.ai.budget import BudgetManager
    from udom.ai.provider import AIProvider
    from udom.engine.entities import Entity
    from udom.engine.game import GameState
    from udom.engine.level import Level
    from udom.gods.prayer import PrayerResult
    from udom.rules.client import RulesInterface

MAX_OPEN = 6
CONSECRATE_FAVOR = 8
DESECRATE_FAVOR = 15
QUEST_KINDS: tuple[str, ...] = (
    "deliver",
    "boss_bounty",
    "sacrifice",
    "rescue",
    "consecrate",
    "desecrate",
    "hunt",
    "supply",
)
ALTAR_KINDS = ("sacrifice", "consecrate", "desecrate")  # These end at an altar.
_ERRANDS = ("deliver", "supply")  # Somebody waits for an item.
_HUNT_REACH = 120  # A noble asks for the death of what lives so near.
_PREY_GAP = 12  # New prey on the hero's own level appears further away than this.
_SUPPLY_PAY = 1.25  # What a merchant pays for a wanted item, as a share of its value.
_NEAREST = 4  # The destination is one of so many places.
_KINDS = ("weapon", "shield")
_SACRIFICE_KINDS = ("weapon", "shield", "armor")
_WORK_RE = re.compile(
    r"\b(quests?|work|jobs?|tasks?|errands?|missions?|bount(?:y|ies)|hire|hiring|"
    r"(?:can|could|may) i help|need(?: any| some| my)? help)\b",
    re.IGNORECASE,
)

Spot = tuple[int, int]


def quest_kind(quest: dict[str, Any]) -> str:
    """Return the quest's type (legacy saves without ``kind`` are delivery quests)."""
    return str(quest.get("kind") or "deliver")


def asks_for_work(text: str) -> bool:
    return _WORK_RE.search(text) is not None


def _is_quest_valid(state: GameState, quest: dict[str, Any]) -> tuple[bool, str]:
    """Check whether an open quest is still completable; returns ``(valid, fail_reason)``."""
    kind = quest_kind(quest)
    if kind == "rumor":
        from udom.gm import rumors

        return rumors.check(state, quest)
    if kind == "place":
        from udom.gm import directions

        return directions.check(state, quest)
    if kind in (*_ERRANDS, "boss_bounty", "hunt"):
        if state.entities.get(quest["to_id"]) is None:
            if kind in _ERRANDS:
                return (
                    False,
                    f"Quest failed: {quest['to']} is dead. You can keep the {quest['item']}.",
                )
            return False, f"Quest failed: {quest['to']} is dead."
        return True, ""
    if kind == "rescue":
        pid = quest.get("prisoner_id")
        if pid is not None and state.entities.get(pid) is None:
            return False, f"Quest failed: {quest['prisoner']} was killed."
        return True, ""
    if kind == "sacrifice":
        pos = quest["altar_pos"]
        if is_altar_shattered(
            state.altar_overrides, quest["altar_level"], int(pos[0]), int(pos[1])
        ):
            return False, f"Quest failed: the altar of {quest['god_name']} was shattered."
        return True, ""
    if kind == "desecrate":
        if _altar_owner(state, _altar_spot(quest)) != quest["rival_id"]:
            return False, f"Quest failed: that altar no longer belongs to {quest['rival_name']}."
        return True, ""
    return True, ""


def open_quests(state: GameState) -> list[dict[str, Any]]:
    """Return the open quests, oldest first, after closing those that can't be finished."""
    for quest in state.quests:
        if quest["status"] != "open":
            continue
        ok, reason = _is_quest_valid(state, quest)
        if not ok:
            quest["status"] = "failed"
            if reason:
                state.add_message(reason, "important")
    return [q for q in state.quests if q["status"] == "open"]


def add(state: GameState, quest: dict[str, Any]) -> None:
    """Put a new quest on the list. If that is full, the oldest one that isn't followed goes."""
    state.quests.append(quest)
    cue(state, "quest")
    mine = open_quests(state)
    others = [q for q in mine if q is not quest and not q.get("chosen")]
    for old in others[: max(0, len(mine) - MAX_OPEN)]:
        old["status"] = "faded"
        state.add_message(f"Your quest list is full. You let the oldest go: {goal(old)}.")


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
    x, y = pos or level.crossroads
    return level.chunk_coord[0] * level.width + x, level.chunk_coord[1] * level.height + y


def dungeon_entrance_for_level(
    state: GameState, level_id: str
) -> tuple[str, int, int] | None:
    """Trace ``up`` exits from ``level_id`` back to its overworld dungeon entrance."""
    level = state.levels.get(level_id)
    seen: set[str] = set()
    while level is not None and level.kind != "overworld_chunk" and level.id not in seen:
        seen.add(level.id)
        out = next((e for e in level.exits if e.get("kind") in ("up", "leave")), None)
        if out is None or out.get("to_level") is None:
            return None
        dest_id = str(out["to_level"])
        to_pos = out.get("to_pos")
        dest = state.levels.get(dest_id)
        if dest is not None and dest.kind == "overworld_chunk" and to_pos is not None:
            return dest.id, int(to_pos[0]), int(to_pos[1])
        level = dest
    return None


def bounty_for_level(state: GameState, level_id: str) -> dict[str, Any] | None:
    """Return the open boss bounty targeting ``level_id``'s dungeon, if any."""
    entrance = dungeon_entrance_for_level(state, level_id)
    if entrance is None:
        return None
    ow_id, ex_x, ex_y = entrance
    for quest in state.quests:
        if quest["status"] != "open" or quest_kind(quest) != "boss_bounty" or quest.get("slain"):
            continue
        pos = quest.get("dungeon_pos")
        if (
            quest.get("dungeon_map") == ow_id
            and pos is not None
            and (int(pos[0]), int(pos[1])) == (ex_x, ex_y)
        ):
            return quest
    return None


def _hero_spot(state: GameState) -> Spot | None:
    pos = state.player().pos
    return world_spot(state, pos[0], (pos[1], pos[2])) if pos is not None else None


def current_quest(state: GameState) -> dict[str, Any] | None:
    """Return the quest that the map points to: the chosen one, or else the newest."""
    mine = [q for q in state.quests if q["status"] == "open" and _is_quest_valid(state, q)[0]]
    return max(mine, key=lambda q: (bool(q.get("chosen")), q["id"]), default=None)


def choose(state: GameState, quest: dict[str, Any]) -> None:
    """Make ``quest`` the current one."""
    for other in state.quests:
        other.pop("chosen", None)
    quest["chosen"] = True


def _item_goal_tile(
    state: GameState, template_id: str, source: dict[str, Any] | None
) -> tuple[str, int, int] | None:
    """Locate where to find an item template (source, ground, deeper floors, or merchant)."""
    if source is not None:
        level = state.levels.get(source["map"])
        ex = level.exit_at(*source["pos"]) if level is not None else None
        if ex is not None and ex.get("to_level") not in state.levels:
            return source["map"], int(source["pos"][0]), int(source["pos"][1])
    here = state.current_level_id
    lying = [
        e.pos
        for e in state.entities.all()
        if e.kind == "item" and e.template_id == template_id and e.pos is not None
    ]
    if lying:
        return min(lying, key=lambda pos: (pos[0] != here, pos))
    # 1. Any unentered floor deeper in the current dungeon.
    unentered_down = [
        (lvl.depth, lvl.id, int(ex["pos"][0]), int(ex["pos"][1]))
        for lvl in state.levels.values()
        if lvl.kind == "dungeon"
        for ex in lvl.exits
        if ex.get("kind") == "down" and ex.get("to_level") not in state.levels
    ]
    here_down = (
        [row for row in unentered_down if here in ways_in(state, (row[1], row[2], row[3]))]
        if state.current_level().kind == "dungeon"
        else []
    )
    if here_down:
        return min(here_down)[1:]
    # 2. Nearest unentered dungeon entrance.
    start = _hero_spot(state)
    fresh = [
        (chebyshev(start, spot), level.id, int(ex["pos"][0]), int(ex["pos"][1]))
        for level, ex, spot in _entrances(state, "dungeon")
        if start is not None and ex.get("to_level") not in state.levels
    ]
    if fresh:
        return min(fresh)[1:]
    # 3. Nearest dungeon that still has an unentered deeper floor.
    deeper = []
    for depth, lid, ex_x, ex_y in unentered_down:
        spot = world_spot(state, lid, (ex_x, ex_y))
        dist = chebyshev(start, spot) if start is not None and spot is not None else 10**9
        deeper.append((dist, depth, lid, ex_x, ex_y))
    if deeper:
        return min(deeper)[2:]
    # 4. Nearest merchant carrying a matching item.
    merchants = []
    for actor in state.entities.all():
        if actor.kind != "actor" or "merchant" not in actor.tags or actor.pos is None:
            continue
        has_item = any(
            (inv := state.entities.get(iid)) is not None and inv.template_id == template_id
            for iid in actor.inventory
        )
        if not has_item:
            continue
        spot = world_spot(state, actor.pos[0], (actor.pos[1], actor.pos[2]))
        dist = chebyshev(start, spot) if start is not None and spot is not None else 10**9
        merchants.append((dist, actor.pos[0], actor.pos[1], actor.pos[2]))
    return min(merchants)[1:] if merchants else None


def _dungeon_floors(state: GameState, d_prefix: str) -> list[Level]:
    return sorted(
        (
            lvl
            for lid, lvl in state.levels.items()
            if lid == d_prefix or lid.startswith(f"{d_prefix}:")
        ),
        key=lambda lvl: lvl.depth,
    )


def _dungeon_prefix_from_exit(ex: dict[str, Any]) -> str | None:
    to_level = str(ex.get("to_level") or "")
    parts = to_level.split(":")
    if len(parts) >= 2 and parts[0] == "dng":
        return f"{parts[0]}:{parts[1]}"
    return None


def way_down(state: GameState, map_id: str, x: int, y: int) -> tuple[str, int, int]:
    """Return the stairs to the first new floor of a dungeon, or else its entrance."""
    outside = state.levels.get(map_id)
    ex = outside.exit_at(x, y) if outside is not None else None
    d_prefix = _dungeon_prefix_from_exit(ex) if ex is not None else None
    if d_prefix is not None:
        for lvl in _dungeon_floors(state, d_prefix):
            for lex in lvl.exits:
                if lex.get("kind") == "down" and lex.get("to_level") not in state.levels:
                    return lvl.id, int(lex["pos"][0]), int(lex["pos"][1])
    return map_id, x, y


def _goal_tile(state: GameState, quest: dict[str, Any]) -> tuple[str, int, int] | None:
    """Return where the next step of ``quest`` leads, in step with ``next_step``."""
    kind = quest_kind(quest)
    if kind == "rumor":
        from udom.gm import rumors

        return rumors.goal_tile(state, quest)
    if kind == "place":
        from udom.gm import directions

        return directions.goal_tile(state, quest)
    if kind in _ERRANDS:
        pack, worn = _copies(state, quest)
        if pack or worn:
            target = state.entities.get(quest["to_id"])
            return target.pos if target is not None else None
        return _item_goal_tile(state, quest["template"], quest.get("source"))

    if kind == "boss_bounty":
        if quest.get("slain"):
            giver = state.entities.get(quest["to_id"])
            return giver.pos if giver is not None else None
        bid = quest.get("boss_id")
        if bid is not None:
            boss = state.entities.get(bid)
            if boss is not None and boss.pos is not None:
                return boss.pos
        x, y = quest["dungeon_pos"]
        return way_down(state, quest["dungeon_map"], int(x), int(y))

    if kind == "sacrifice":
        pack, worn = _copies(state, quest)
        if pack or worn:
            pos = quest["altar_pos"]
            return quest["altar_level"], int(pos[0]), int(pos[1])
        return _item_goal_tile(state, quest["template"], quest.get("source"))

    if kind == "rescue":
        pid = quest.get("prisoner_id")
        if pid is not None and quest.get("cell_level") and quest.get("cell_door"):
            cl = state.levels.get(quest["cell_level"])
            dx, dy = int(quest["cell_door"][0]), int(quest["cell_door"][1])
            if cl is not None and cl.tile_at(dx, dy) == "door_locked":
                return cl.id, dx, dy
            prisoner = state.entities.get(pid)
            if prisoner is not None and prisoner.pos is not None:
                return prisoner.pos
        d_pos = quest["dungeon_pos"]
        return quest["dungeon_map"], int(d_pos[0]), int(d_pos[1])

    if kind in ("consecrate", "desecrate"):
        pos = quest["altar_pos"]
        return quest["altar_level"], int(pos[0]), int(pos[1])

    if kind == "hunt":
        if int(quest.get("kills", 0)) >= int(quest.get("target_count", 1)):
            giver = state.entities.get(quest["to_id"])
            return giver.pos if giver is not None else None
        tpl = str(quest["monster_template"])
        here = state.current_level_id
        start = _hero_spot(state)
        targets = [
            e
            for e in state.entities.all()
            if e.kind == "actor"
            and e.template_id == tpl
            and e.faction != "peaceful"
            and not e.state.get("boss")
            and e.pos is not None
        ]
        if targets:
            def _rank(ent: Entity) -> tuple[int, int, str, int, int]:
                assert ent.pos is not None
                same = 0 if ent.pos[0] == here else 1
                spot = world_spot(state, ent.pos[0], (ent.pos[1], ent.pos[2]))
                dist = (
                    chebyshev(start, spot)
                    if start is not None and spot is not None
                    else 10**9
                )
                return (same, dist, ent.pos[0], ent.pos[1], ent.pos[2])

            chosen = min(targets, key=_rank)
            return chosen.pos
        # Fallback to unentered dungeon entrance or deeper floor.
        fresh = [
            (chebyshev(start, spot), level.id, int(ex["pos"][0]), int(ex["pos"][1]))
            for level, ex, spot in _entrances(state, "dungeon")
            if start is not None and ex.get("to_level") not in state.levels
        ]
        if fresh:
            return min(fresh)[1:]
        deeper = [
            (lvl.depth, lvl.id, int(ex["pos"][0]), int(ex["pos"][1]))
            for lvl in state.levels.values()
            if lvl.kind == "dungeon"
            for ex in lvl.exits
            if ex.get("kind") == "down" and ex.get("to_level") not in state.levels
        ]
        return min(deeper)[1:] if deeper else None

    return None


def ways_in(state: GameState, goal: tuple[str, int, int]) -> dict[str, Spot]:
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


def goal_and_ways(state: GameState) -> tuple[tuple[str, int, int], dict[str, Spot]] | None:
    """Return where the current quest leads, and the tile that leads there on each level."""
    quest = current_quest(state)
    goal_pos = _goal_tile(state, quest) if quest is not None else None
    return (goal_pos, ways_in(state, goal_pos)) if goal_pos is not None else None


def pointer(state: GameState) -> tuple[Spot, bool] | None:
    """Return the tile of this map that the current quest leads to.

    If the flag is set, the goal is on another map, and the tile only gives the direction.
    """
    found = goal_and_ways(state)
    hero = state.player().pos
    if found is None or hero is None:
        return None
    goal_pos, ways = found
    level = state.current_level()
    if level.id in ways:
        return ways[level.id], False
    if level.kind == "dungeon":
        up = next((e for e in level.exits if e.get("kind") == "up"), None)
        return ((int(up["pos"][0]), int(up["pos"][1])), False) if up is not None else None
    here, there = _hero_spot(state), world_spot(state, goal_pos[0], goal_pos[1:])
    if here is None or there is None or here == there:
        return None
    return (hero[1] + there[0] - here[0], hero[2] + there[1] - here[1]), True


def _way(start: Spot | None, goal_spot: Spot | None) -> str:
    if start is None or goal_spot is None:
        return "far from here"
    dx, dy = goal_spot[0] - start[0], goal_spot[1] - start[1]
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


def explore_around(state: GameState, rules_def: dict[str, Any]) -> None:
    """Create the maps around the hero, so that there is something to talk about."""
    from udom.engine.level import ensure_overworld_chunk

    here = _hero_spot(state)
    if here is None:
        return
    width, height = state.overworld.chunk_size
    cx, cy = here[0] // width, here[1] // height
    for dx, dy in ((1, 0), (0, 1), (-1, 0), (0, -1)):
        ensure_overworld_chunk(state, cx + dx, cy + dy, rules_def)


def _ensure_dungeon_entrances(state: GameState, rules_def: dict[str, Any]) -> None:
    if not any(_entrances(state, "dungeon")):
        explore_around(state, rules_def)


def _place_name(ex: dict[str, Any]) -> str:
    return str(ex.get("name", "")).split(" (D")[0]


def place_entrance(state: GameState, name: str) -> tuple[str, str, tuple[str, int, int]] | None:
    """Return the full name, the inner level and the entrance of a known town or dungeon."""
    here, wanted = _hero_spot(state), name.lower().split(" (d")[0].strip()
    found = [
        (_place_name(ex).lower() != wanted, chebyshev(here, spot) if here else 0, level.id, ex)
        for kind in ("town", "dungeon")
        for level, ex, spot in _entrances(state, kind)
        if wanted and wanted in _place_name(ex).lower()
    ]
    if not found:
        return None
    _, _, level_id, ex = min(found, key=lambda f: f[:3])
    pos = (level_id, int(ex["pos"][0]), int(ex["pos"][1]))
    return _place_name(ex), str(ex.get("to_level") or ""), pos


def nearest_town(state: GameState) -> str:
    """Return the name of the nearest known town that the hero is not in, or an empty string."""
    here = _hero_spot(state)
    found = [
        (chebyshev(here, spot), _place_name(ex))
        for _, ex, spot in _entrances(state, "town")
        if here is not None and ex.get("to_level") != state.current_level_id
    ]
    return min(found)[1] if found else ""


def place_names(state: GameState) -> set[str]:
    """Return the names of all known towns and dungeons."""
    return {_place_name(ex) for kind in ("town", "dungeon") for _, ex, _ in _entrances(state, kind)}


def _giver_place_name(state: GameState, giver: Entity) -> str:
    if giver.pos is None:
        return "here"
    lvl = state.levels.get(giver.pos[0])
    return lvl.name.split(" (D")[0] if lvl is not None else "here"


def _people(state: GameState, level_id: str) -> list[Entity]:
    return [
        e
        for e in state.entities.actors_on(level_id)
        if "npc" in e.tags and e.faction == "peaceful" and "merchant" not in e.tags
    ]


def _altar_sites(
    state: GameState,
) -> list[tuple[Level, int, int, dict[str, Any] | None, bool]]:
    """Return ``(level, x, y, god, shattered)`` for loaded overworld/town altars."""
    preferred = [
        lvl for lvl in state.levels.values() if lvl.kind in ("overworld_chunk", "town")
    ]
    pool = preferred or list(state.levels.values())
    sites: list[tuple[Level, int, int, dict[str, Any] | None, bool]] = []
    for lvl in pool:
        for y in range(lvl.height):
            for x in range(lvl.width):
                if lvl.tile_at(x, y) != "altar":
                    continue
                shattered = is_altar_shattered(state.altar_overrides, lvl.id, x, y)
                god = (
                    None
                    if shattered
                    else altar_god_for_pos(
                        state.pantheon, lvl.id, x, y, overrides=state.altar_overrides
                    )
                )
                sites.append((lvl, x, y, god, shattered))
    return sites


def _nearest_sites(
    state: GameState, sites: list[tuple[Level, int, int, dict[str, Any] | None]]
) -> list[tuple[Level, int, int, dict[str, Any] | None]]:
    """Return the few altars that are nearest to the hero."""
    here = _hero_spot(state)
    entries: dict[str, Spot | None] = {}

    def _far(site: tuple[Level, int, int, dict[str, Any] | None]) -> tuple[int, str, int, int]:
        level, x, y, _ = site
        if level.kind == "overworld_chunk" or level.id not in entries:
            entries[level.id] = world_spot(state, level.id, (x, y))
        spot = entries[level.id]
        far = chebyshev(here, spot) if here is not None and spot is not None else 10**9
        return far, level.id, x, y

    return sorted(sites, key=_far)[:_NEAREST]


def _reset_dungeon(state: GameState, ow_level: Level, ex: dict[str, Any]) -> bool:
    """Wipe a cleared dungeon's floors and entities so it regenerates fresh on re-entry."""
    d_prefix = _dungeon_prefix_from_exit(ex)
    if d_prefix is None:
        return False
    if state.current_level_id == d_prefix or state.current_level_id.startswith(f"{d_prefix}:"):
        return False
    lids = {
        lid
        for lid in list(state.levels.keys())
        if lid == d_prefix or lid.startswith(f"{d_prefix}:")
    }
    if not lids:
        return False
    drop_ids: set[int] = set()
    for ent in list(state.entities.all()):
        if ent.id == state.player_id:
            continue
        if ent.pos is not None and ent.pos[0] in lids:
            drop_ids.add(ent.id)
            drop_ids.update(ent.inventory)
            drop_ids.update(ent.equipment.values())
    for eid in drop_ids:
        if eid != state.player_id:
            state.entities.remove(eid)
    for lid in lids:
        state.levels.pop(lid, None)
    for key in list(state.altar_overrides.keys()):
        lvl_part = key.rsplit(":", 2)[0]
        if lvl_part in lids:
            state.altar_overrides.pop(key, None)
    ex.pop("to_level", None)
    ex.pop("to_pos", None)
    ex["name"] = _place_name(ex)
    ex["reset_count"] = int(ex.get("reset_count", 0)) + 1
    state.add_message(f"Dark rumors stir: {ex['name']} has been overrun anew!", "important")
    return True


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
        busy = {q["to_id"] for q in state.quests if q["status"] == "open" and "to_id" in q}
        people = [p for p in _people(state, level_id) if p.id not in busy]
        first = giver.name.split()[0]
        people = [p for p in people if p.name.split()[0] != first] or people
        if people:
            return rng.choice(people), name
    return None


def _offer_deliver(
    state: GameState, giver: Entity, rules_def: dict[str, Any], rng: Rng
) -> dict[str, Any] | None:
    from udom.engine.loot import _affordable

    level = int(state.player().stats.get("level", 1))
    carried = {i.template_id for i in _carried(state)}
    wanted = {q["template"] for q in state.quests if q["status"] == "open" and "template" in q}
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
    return {
        "id": len(state.quests) + 1,
        "kind": "deliver",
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


def _pick_boss_spec(
    rules_def: dict[str, Any], danger: int, rng: Rng
) -> tuple[str, str]:
    from udom.gen.fallback.names import npc_name

    monsters = list(rules_def.get("monster_templates", ()))
    fighters = [m for m in monsters if m.get("ai", "chase") in ("chase", "pack")] or monsters
    if not fighters:
        return "dread_warden", "The Dread Warden"
    want = danger + 2
    gap = min(abs(int(m.get("danger", 1)) - want) for m in fighters)
    tpl = rng.choice([m for m in fighters if abs(int(m.get("danger", 1)) - want) == gap])
    name = npc_name(
        rng, str(tpl.get("name", "Boss")), rules_def.get("places", {}).get("first_names")
    )
    return str(tpl["id"]), name


def _offer_boss_bounty(
    state: GameState, giver: Entity, rules_def: dict[str, Any], rng: Rng
) -> dict[str, Any] | None:
    from udom.engine.bosses import boss_of

    _ensure_dungeon_entrances(state, rules_def)
    busy_dungeons = {
        (q["dungeon_map"], (int(q["dungeon_pos"][0]), int(q["dungeon_pos"][1])))
        for q in state.quests
        if q["status"] == "open"
        and quest_kind(q) in ("boss_bounty", "rescue")
        and q.get("dungeon_map")
        and q.get("dungeon_pos")
    }
    candidates = [
        (ow_lvl, ex, spot)
        for ow_lvl, ex, spot in _entrances(state, "dungeon")
        if (ow_lvl.id, (int(ex["pos"][0]), int(ex["pos"][1]))) not in busy_dungeons
    ]
    if not candidates:
        return None
    here = _hero_spot(state)
    candidates.sort(key=lambda c: chebyshev(here, c[2]) if here is not None else 0)
    ow_lvl, ex, _ = rng.choice(candidates[:_NEAREST])
    ex_pos = [int(ex["pos"][0]), int(ex["pos"][1])]
    d_name = _place_name(ex)
    danger = int(ex.get("danger", ow_lvl.danger))
    boss_id: int | None = None
    boss_level: str | None = None
    boss_tpl, boss_name = _pick_boss_spec(rules_def, danger, rng)
    if (ruler := ex.get("ruler")) is not None:  # A rumor has named the boss already.
        boss_tpl, boss_name = str(ruler["template"]), str(ruler["name"])

    d_prefix = _dungeon_prefix_from_exit(ex)
    if d_prefix is not None and ex.get("to_level") in state.levels:
        floors = _dungeon_floors(state, d_prefix)
        living_boss = None
        for fl in floors:
            b = boss_of(state, fl.id)
            if b is not None:
                living_boss = (b, fl.id)
                break
        if living_boss is not None:
            boss_ent, boss_level = living_boss
            boss_id = boss_ent.id
            boss_name = boss_ent.name
            boss_tpl = boss_ent.template_id or boss_tpl
            boss_ent.state["bounty_quest_id"] = len(state.quests) + 1
        else:
            has_boss_floor = any(
                not any(lex.get("kind") == "down" for lex in fl.exits) for fl in floors
            )
            if has_boss_floor:
                _reset_dungeon(state, ow_lvl, ex)
                boss_tpl, boss_name = _pick_boss_spec(rules_def, danger, rng)

    quest: dict[str, Any] = {
        "id": len(state.quests) + 1,
        "kind": "boss_bounty",
        "status": "open",
        "from": giver.name,
        "from_id": giver.id,
        "to": giver.name,
        "to_id": giver.id,
        "level": giver.pos[0] if giver.pos is not None else "",
        "place": _giver_place_name(state, giver),
        "dungeon_name": d_name,
        "dungeon_map": ow_lvl.id,
        "dungeon_pos": ex_pos,
        "boss_name": boss_name,
        "boss_template": boss_tpl,
        "slain": False,
    }
    if boss_id is not None:
        quest["boss_id"] = boss_id
    if boss_level is not None:
        quest["boss_level"] = boss_level
    return quest


def _offer_sacrifice(
    state: GameState, giver: Entity, rules_def: dict[str, Any], rng: Rng
) -> dict[str, Any] | None:
    from udom.engine.loot import _affordable

    if not state.pantheon:
        return None
    busy_altars = {
        altar_key(q["altar_level"], int(q["altar_pos"][0]), int(q["altar_pos"][1]))
        for q in state.quests
        if q["status"] == "open" and quest_kind(q) in ALTAR_KINDS
    }
    sites = [
        (lvl, x, y, god)
        for lvl, x, y, god, shattered in _altar_sites(state)
        if not shattered and god is not None and altar_key(lvl.id, x, y) not in busy_altars
    ]
    served = god_of(state, giver)
    if served is not None:
        sites = _nearest_sites(state, [s for s in sites if s[3] and s[3]["id"] == served["id"]])
    if not sites:
        return None
    level = int(state.player().stats.get("level", 1))
    carried = {i.template_id for i in _carried(state)}
    wanted = {q["template"] for q in state.quests if q["status"] == "open" and "template" in q}
    goods = [
        t
        for t in _affordable(list(rules_def.get("item_templates", ())), level)
        if t.get("category") in _SACRIFICE_KINDS and t["id"] not in carried | wanted
    ]
    if not goods:
        return None
    altar_lvl, ax, ay, god = rng.choice(sites)
    assert god is not None
    item = rng.choice(goods)
    here = _hero_spot(state)
    unseen = [
        (chebyshev(here, spot), _place_name(ex), src.id, list(ex["pos"]))
        for src, ex, spot in _entrances(state, "dungeon")
        if here is not None and ex.get("to_level") not in state.levels
    ]
    source = min(unseen, default=None)
    return {
        "id": len(state.quests) + 1,
        "kind": "sacrifice",
        "status": "open",
        "from": giver.name,
        "from_id": giver.id,
        "to": giver.name,
        "to_id": giver.id,
        "god_id": str(god["id"]),
        "god_name": str(god.get("name", god["id"])),
        "altar_level": altar_lvl.id,
        "altar_pos": [ax, ay],
        "altar_place": altar_lvl.name.split(" (D")[0],
        "item": str(item["name"]),
        "template": str(item["id"]),
        "source": {"name": source[1], "map": source[2], "pos": source[3]} if source else None,
    }


def _offer_rescue(
    state: GameState, giver: Entity, rules_def: dict[str, Any], rng: Rng
) -> dict[str, Any] | None:
    from udom.engine.locks import carve_prison_cell
    from udom.gen.fallback.names import npc_name

    _ensure_dungeon_entrances(state, rules_def)
    busy_dungeons = {
        (q["dungeon_map"], (int(q["dungeon_pos"][0]), int(q["dungeon_pos"][1])))
        for q in state.quests
        if q["status"] == "open"
        and quest_kind(q) == "rescue"
        and q.get("dungeon_map")
        and q.get("dungeon_pos")
    }
    candidates = [
        (ow_lvl, ex, spot)
        for ow_lvl, ex, spot in _entrances(state, "dungeon")
        if (ow_lvl.id, (int(ex["pos"][0]), int(ex["pos"][1]))) not in busy_dungeons
    ]
    if not candidates:
        return None
    here = _hero_spot(state)
    candidates.sort(key=lambda c: chebyshev(here, c[2]) if here is not None else 0)
    ow_lvl, ex, _ = rng.choice(candidates[:_NEAREST])
    ex_pos = [int(ex["pos"][0]), int(ex["pos"][1])]
    d_name = _place_name(ex)
    prisoner_name = npc_name(
        rng, "Captive", rules_def.get("places", {}).get("first_names")
    )
    qid = len(state.quests) + 1
    cell_level: str | None = None
    cell_door: list[int] | None = None
    prisoner_id: int | None = None

    d_prefix = _dungeon_prefix_from_exit(ex)
    if d_prefix is not None and ex.get("to_level") in state.levels:
        for fl in _dungeon_floors(state, d_prefix):
            if any(lex.get("kind") == "down" for lex in fl.exits):
                placed = carve_prison_cell(
                    state, fl, rules_def, prisoner_name, rng, quest_id=qid
                )
                if placed is not None:
                    prisoner, door = placed
                    cell_level = fl.id
                    cell_door = [door[0], door[1]]
                    prisoner_id = prisoner.id
                    break

    return {
        "id": qid,
        "kind": "rescue",
        "status": "open",
        "from": giver.name,
        "from_id": giver.id,
        "to": prisoner_name,
        "to_id": prisoner_id or 0,
        "prisoner": prisoner_name,
        "prisoner_id": prisoner_id,
        "dungeon_name": d_name,
        "dungeon_map": ow_lvl.id,
        "dungeon_pos": ex_pos,
        "cell_level": cell_level,
        "cell_door": cell_door,
    }


def _offer_consecrate(
    state: GameState, giver: Entity, rules_def: dict[str, Any], rng: Rng
) -> dict[str, Any] | None:
    _ = rules_def
    if len(state.pantheon) < 2:
        return None
    busy_altars = {
        altar_key(q["altar_level"], int(q["altar_pos"][0]), int(q["altar_pos"][1]))
        for q in state.quests
        if q["status"] == "open" and quest_kind(q) in ALTAR_KINDS
    }
    sites = [
        (lvl, x, y, god)
        for lvl, x, y, god, _ in _altar_sites(state)
        if altar_key(lvl.id, x, y) not in busy_altars
    ]
    served = god_of(state, giver)
    if served is not None:
        sites = _nearest_sites(
            state, [s for s in sites if s[3] is None or s[3]["id"] != served["id"]]
        )
    if not sites:
        return None
    altar_lvl, ax, ay, cur_god = rng.choice(sites)
    cur_gid = str(cur_god["id"]) if cur_god is not None else ""
    targets = [g for g in state.pantheon if str(g.get("id", "")) != cur_gid]
    if served is not None:
        targets = [served]
    if not targets:
        return None
    god = rng.choice(targets)
    return {
        "id": len(state.quests) + 1,
        "kind": "consecrate",
        "status": "open",
        "from": giver.name,
        "from_id": giver.id,
        "to": giver.name,
        "to_id": giver.id,
        "god_id": str(god["id"]),
        "god_name": str(god.get("name", god["id"])),
        "altar_level": altar_lvl.id,
        "altar_pos": [ax, ay],
        "altar_place": altar_lvl.name.split(" (D")[0],
    }


def _offer_desecrate(
    state: GameState, giver: Entity, rules_def: dict[str, Any], rng: Rng
) -> dict[str, Any] | None:
    """Ask to destroy an altar of an enemy of the giver's god, or else of any other god."""
    _ = rules_def
    served = god_of(state, giver)
    if served is None:
        return None
    busy_altars = {
        altar_key(*_altar_spot(q))
        for q in state.quests
        if q["status"] == "open" and quest_kind(q) in ALTAR_KINDS
    }
    sites = [
        (lvl, x, y, god)
        for lvl, x, y, god, _ in _altar_sites(state)
        if god is not None
        and god["id"] != served["id"]
        and altar_key(lvl.id, x, y) not in busy_altars
    ]
    enemies = opposed_gods(state.pantheon, str(served["id"]))
    if enemies:
        sites = [s for s in sites if s[3] and s[3]["id"] in enemies]
    if not sites:
        return None
    level, x, y, rival = rng.choice(_nearest_sites(state, sites))
    assert rival is not None
    return {
        "id": len(state.quests) + 1,
        "kind": "desecrate",
        "status": "open",
        "from": giver.name,
        "from_id": giver.id,
        "to": giver.name,
        "to_id": giver.id,
        "god_id": str(served["id"]),
        "god_name": str(served["name"]),
        "rival_id": str(rival["id"]),
        "rival_name": str(rival["name"]),
        "altar_level": level.id,
        "altar_pos": [x, y],
        "altar_place": level.name.split(" (D")[0],
    }


def _merchants(state: GameState) -> list[tuple[int, Entity, str]]:
    """Return the merchants at dungeon entrances, nearest first, each with the dungeon's name."""
    here = _hero_spot(state)
    found = []
    for _, ex, spot in _entrances(state, "dungeon"):
        trader = state.entities.get(int(ex.get("merchant") or -1))
        if trader is not None and here is not None:
            found.append((chebyshev(here, spot), trader, _place_name(ex)))
    return sorted(found, key=lambda f: (f[0], f[1].id))


def _offer_supply(
    state: GameState, giver: Entity, rules_def: dict[str, Any], rng: Rng
) -> dict[str, Any] | None:
    """Ask for an item to sell, to the giver or to another merchant nearby."""
    from udom.engine.loot import _affordable
    from udom.rules.content import stat_name

    busy = {q["to_id"] for q in state.quests if q["status"] == "open" and "to_id" in q}
    merchants = [(m, place) for _, m, place in _merchants(state) if m.id not in busy]
    mine = [m for m in merchants if m[0].id == giver.id]
    others = [m for m in merchants if m[0].id != giver.id][:_NEAREST]
    if not mine and not others:
        return None
    # As often for the giver as for somebody else.
    buyer, place = rng.choice(mine if mine and (not others or rng.randint(1, 2) == 1) else others)
    level = int(state.player().stats.get("level", 1))
    unfit = {i.template_id for i in _carried(state)}
    unfit |= {q["template"] for q in state.quests if q["status"] == "open" and "template" in q}
    unfit |= {i.template_id for iid in buyer.inventory if (i := state.entities.get(iid))}
    goods = [
        t
        for t in _affordable(list(rules_def.get("item_templates", ())), level)
        if t.get("category") in _SACRIFICE_KINDS and t["id"] not in unfit
    ]
    if not goods:
        return None
    item = rng.choice(goods)
    value = float(item.get("stats", {}).get("value", 0))
    here = _hero_spot(state)
    unseen = [
        (chebyshev(here, spot), _place_name(ex), src.id, list(ex["pos"]))
        for src, ex, spot in _entrances(state, "dungeon")
        if here is not None and ex.get("to_level") not in state.levels
    ]
    source = min(unseen, default=None)
    return {
        "id": len(state.quests) + 1,
        "kind": "supply",
        "status": "open",
        "from": giver.name,
        "from_id": giver.id,
        "to": buyer.name,
        "to_id": buyer.id,
        "place": place,
        "level": buyer.pos[0] if buyer.pos is not None else "",
        "item": str(item["name"]),
        "template": str(item["id"]),
        "source": {"name": source[1], "map": source[2], "pos": source[3]} if source else None,
        "pays": max(5, math.ceil(value * _SUPPLY_PAY)),
        "money": stat_name(rules_def, "gold").lower(),
    }


def _hunting_ground(state: GameState) -> set[str]:
    """Return the templates of the monsters that live near the hero."""
    here = _hero_spot(state)
    entries: dict[str, Spot | None] = {}
    found = set()
    for beast in state.entities.all():
        if beast.kind != "actor" or beast.faction == "peaceful" or beast.state.get("boss"):
            continue
        if beast.pos is None or beast.id == state.player_id or not beast.template_id:
            continue
        lid = beast.pos[0]
        level = state.levels.get(lid)
        if level is not None and level.kind == "overworld_chunk":
            spot = world_spot(state, lid, beast.pos[1:])
        else:
            if lid not in entries:
                entries[lid] = world_spot(state, lid)
            spot = entries[lid]
        if here is not None and spot is not None and chebyshev(here, spot) <= _HUNT_REACH:
            found.add(beast.template_id)
    return found


def _offer_hunt(
    state: GameState, giver: Entity, rules_def: dict[str, Any], rng: Rng
) -> dict[str, Any] | None:
    monsters = [
        m
        for m in rules_def.get("monster_templates", ())
        if "boss" not in m.get("tags", ()) and m.get("faction") != "peaceful"
    ]
    if not monsters:
        return None
    busy_tpls = {
        q["monster_template"]
        for q in state.quests
        if q["status"] == "open" and quest_kind(q) == "hunt"
    }
    hero_lvl = int(state.player().stats.get("level", 1))
    pool = [m for m in monsters if str(m["id"]) not in busy_tpls] or monsters
    near = [m for m in pool if abs(int(m.get("danger", 1)) - hero_lvl) <= 2]
    if not near:
        gap = min(abs(int(m.get("danger", 1)) - hero_lvl) for m in pool)
        near = [m for m in pool if abs(int(m.get("danger", 1)) - hero_lvl) == gap]
    living_tpls = {
        e.template_id
        for e in state.entities.all()
        if e.kind == "actor" and e.faction != "peaceful" and not e.state.get("boss")
    }
    live_near = [m for m in near if str(m["id"]) in living_tpls]
    around = _hunting_ground(state)
    tpl = rng.choice([m for m in near if str(m["id"]) in around] or live_near or near)
    count = rng.randint(3, 5)
    return {
        "id": len(state.quests) + 1,
        "kind": "hunt",
        "status": "open",
        "from": giver.name,
        "from_id": giver.id,
        "to": giver.name,
        "to_id": giver.id,
        "level": giver.pos[0] if giver.pos is not None else "",
        "place": _giver_place_name(state, giver),
        "monster_template": str(tpl["id"]),
        "monster_name": str(tpl.get("name", tpl["id"])),
        "target_count": count,
        "kills": 0,
    }


_BUILDERS: dict[
    str, Callable[[GameState, Entity, dict[str, Any], Rng], dict[str, Any] | None]
] = {
    "deliver": _offer_deliver,
    "boss_bounty": _offer_boss_bounty,
    "sacrifice": _offer_sacrifice,
    "rescue": _offer_rescue,
    "consecrate": _offer_consecrate,
    "desecrate": _offer_desecrate,
    "hunt": _offer_hunt,
    "supply": _offer_supply,
}


def offer(
    state: GameState,
    giver: Entity,
    rules_def: dict[str, Any],
    *,
    kind: str | None = None,
) -> dict[str, Any] | None:
    """Create a quest from ``giver``, or return ``None`` if there is nothing to do."""
    if giver.faction != "peaceful":
        return None
    rng = state.rng.stream("quests")
    if kind is not None:
        builder = _BUILDERS.get(kind)
        quest = builder(state, giver, rules_def, rng) if builder is not None else None
        if quest is not None:
            add(state, quest)
            stock_hunts(state, rules_def)
        return quest

    role = roles.role_of(giver, rules_def)
    open_kinds = {quest_kind(q) for q in state.quests if q["status"] == "open"}
    kinds = list(roles.WORK[role])
    rng.shuffle(kinds)
    kinds.sort(key=lambda k: k in open_kinds)  # Something new comes first.
    for attempt in range(2):
        for cand_kind in kinds:
            quest = _BUILDERS[cand_kind](state, giver, rules_def, rng)
            if quest is not None:
                add(state, quest)
                stock_hunts(state, rules_def)
                return quest
        if role != roles.PRIEST or attempt:
            return None
        if state.pantheon:
            explore_around(state, rules_def)  # Maybe a fitting altar is a bit further away.
        kinds.append("rescue")
    return None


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
    kind = quest_kind(quest)
    if kind == "rumor":
        from udom.gm import rumors

        return rumors.goal(quest)
    if kind == "place":
        from udom.gm import directions

        return directions.goal(quest)
    if kind == "boss_bounty":
        return f"slay {quest['boss_name']} in {quest['dungeon_name']}"
    if kind == "sacrifice":
        return f"sacrifice {_a(quest['item'])} on the altar of {quest['god_name']}"
    if kind == "rescue":
        return f"rescue {quest['prisoner']} from {quest['dungeon_name']}"
    if kind == "consecrate":
        return (
            f"consecrate the altar at {quest['altar_place']} to {quest['god_name']}"
        )
    if kind == "desecrate":
        return (
            f"desecrate the altar of {quest['rival_name']} at {quest['altar_place']} "
            f"for {quest['god_name']}"
        )
    if kind == "supply":
        return (
            f"find {_a(quest['item'])} and sell it to {quest['to']} near {quest['place']} "
            f"for {quest['pays']} {quest['money']}"
        )
    if kind == "hunt":
        return f"slay {quest['target_count']} {quest['monster_name']}"
    return f"bring {_a(quest['item'])} to {quest['to']} in {quest['place']}"


def _item_step(state: GameState, quest: dict[str, Any]) -> str:
    here = _hero_spot(state)
    source = quest.get("source")
    if source is not None:
        level = state.levels.get(source["map"])
        ex = level.exit_at(*source["pos"]) if level is not None else None
        if ex is not None and ex.get("to_level") not in state.levels:
            spot = world_spot(state, source["map"], (source["pos"][0], source["pos"][1]))
            return f"One lies in {source['name']}, {_way(here, spot)}."
        if ex is not None and _on_floor(state, quest, str(ex["to_level"])):
            return f"One lies on the first floor of {source['name']}."
    return f"Dungeon floors you haven't entered yet have {_a(quest['item'])}."


def _altar_spot(quest: dict[str, Any]) -> tuple[str, int, int]:
    return quest["altar_level"], int(quest["altar_pos"][0]), int(quest["altar_pos"][1])


def _altar_owner(state: GameState, spot: tuple[str, int, int]) -> str:
    """Return the ID of the god an altar belongs to, or ``""`` if it is shattered."""
    if is_altar_shattered(state.altar_overrides, *spot):
        return ""
    god = altar_god_for_pos(state.pantheon, *spot, overrides=state.altar_overrides)
    return str(god["id"]) if god else ""


def quest_at_altar(state: GameState, kind: str) -> dict[str, Any] | None:
    """Return the open quest of this kind for the altar the hero stands on."""
    return next(
        (
            q
            for q in state.quests
            if q["status"] == "open"
            and quest_kind(q) == kind
            and _altar_spot(q) == state.player().pos
        ),
        None,
    )


def _is_done(state: GameState, quest: dict[str, Any]) -> bool:
    """Whether only the talk with the person who waits for it is left."""
    kind = quest_kind(quest)
    if kind in _ERRANDS:
        return bool(_copies(state, quest)[0])
    if kind == "hunt":
        return int(quest.get("kills", 0)) >= int(quest.get("target_count", 1))
    if kind == "rescue":
        cell, door = state.levels.get(str(quest.get("cell_level") or "")), quest.get("cell_door")
        return not (cell and door and cell.tile_at(int(door[0]), int(door[1])) == "door_locked")
    return bool(quest.get("slain"))


def business_with(state: GameState, npc_id: int) -> str:
    """Return what an open quest has to do with this person, or ``""``."""
    mine = [
        q
        for q in state.quests
        if q["status"] == "open"
        and quest_kind(q) not in ALTAR_KINDS
        and npc_id in (q.get("to_id"), q.get("prisoner_id"))
    ]
    if any(_is_done(state, q) for q in mine):
        return "finish your quest"
    return "about your quest" if mine else ""


def needs_item(state: GameState, item: Entity) -> bool:
    """Whether an open quest asks for such an item and the hero has none yet."""
    return any(
        q["status"] == "open"
        and quest_kind(q) in (*_ERRANDS, "sacrifice")
        and q["template"] == item.template_id
        and _copies(state, q) == ([], False)
        for q in state.quests
    )


def is_cell_door(state: GameState, level_id: str, tile: Spot) -> bool:
    """Whether the prisoner of an open quest is behind this door."""
    return any(
        q["status"] == "open"
        and q.get("cell_level") == level_id
        and tuple(q.get("cell_door") or ()) == tile
        for q in state.quests
    )


def _altar_step(state: GameState, quest: dict[str, Any]) -> tuple[str, str, bool]:
    """Return the way to the quest's altar, whose it is, and whether the hero stands on it."""
    level_id, x, y = _altar_spot(quest)
    pos = state.player().pos
    if pos is not None and pos[0] == level_id:
        way = _way(pos[1:], (x, y))
    else:
        way = _way(_hero_spot(state), world_spot(state, level_id, (x, y)))
    return way, _altar_owner(state, (level_id, x, y)), pos == (level_id, x, y)


def _owner_note(state: GameState, owner: str) -> str:
    name = next((str(g["name"]) for g in state.pantheon if g["id"] == owner), "")
    return f"The altar now belongs to {name}." if name else "The altar is shattered."


def _prey_step(state: GameState, quest: dict[str, Any]) -> str:
    """Say where the goal of an unfinished hunt is, in step with ``_goal_tile``."""
    found = _goal_tile(state, quest)
    hero = state.player().pos
    if found is None or hero is None:
        return ""
    level = state.levels[found[0]]
    here, there = _hero_spot(state), world_spot(state, level.id, found[1:])
    ex = level.exit_at(*found[1:])
    unexplored = ex is not None and ex.get("to_level") not in state.levels
    if level.id == hero[0]:
        way = _way(hero[1:], found[1:])
        if not unexplored:
            return f" The nearest is {way}."
        way = f" ({way})"
    else:
        way = f" ({_way(here, there)})" if here != there else ""
    if ex is None or not unexplored:
        return f" The nearest is in {level.name}{way}."
    if ex.get("kind") == "down":
        return f" Look on the floor below {level.name}{way}."
    return f" Look in {_place_name(ex) or 'the unexplored dungeon'}{way}."


def next_step(state: GameState, quest: dict[str, Any]) -> str:
    """Say what to do next, and which way that is from where the hero is now."""
    here = _hero_spot(state)
    hero = state.player()
    kind = quest_kind(quest)
    if kind == "rumor":
        from udom.gm import rumors

        return rumors.next_step(state, quest)
    if kind == "place":
        from udom.gm import directions

        return directions.next_step(state, quest)

    if kind == "boss_bounty":
        if quest.get("slain"):
            giver = state.entities.get(quest["to_id"])
            if giver is not None and giver.pos is not None and hero.pos is not None:
                if giver.pos[0] == hero.pos[0]:
                    return (
                        f"Return to {quest['to']} ({_way(hero.pos[1:], giver.pos[1:])}). "
                        "Next to them, press j."
                    )
                there = world_spot(state, giver.pos[0])
                return f"Return to {quest['to']} in {quest['place']} ({_way(here, there)})."
            return f"Return to {quest['to']} for your reward."
        d_pos = (int(quest["dungeon_pos"][0]), int(quest["dungeon_pos"][1]))
        spot = world_spot(state, quest["dungeon_map"], d_pos)
        return f"Seek the lowest floor of {quest['dungeon_name']} ({_way(here, spot)})."

    if kind == "sacrifice":
        pack, worn = _copies(state, quest)
        way, owner, on_it = _altar_step(state, quest)
        if owner != quest["god_id"]:
            first = f"Press j, then c, then choose {quest['god_name']}."
            if not on_it:
                first = f"Stand on the altar in {quest['altar_place']} ({way}). {first}"
            return f"{first} {_owner_note(state, owner)} Then offer the {quest['item']}."
        if pack and on_it:
            return f"Press j, then s, then choose the {quest['item']}."
        if pack:
            return (
                f"Offer the {quest['item']} at the altar of {quest['god_name']} ({way}): "
                "stand on it, press j, then s."
            )
        if worn:
            return f"Take the {quest['item']} off and offer it at {quest['altar_place']} ({way})."
        return f"{_item_step(state, quest)} Then offer it at {quest['altar_place']} ({way})."

    if kind == "rescue":
        pid = quest.get("prisoner_id")
        if pid is not None and quest.get("cell_level") and quest.get("cell_door"):
            cl = state.levels.get(quest["cell_level"])
            dx, dy = int(quest["cell_door"][0]), int(quest["cell_door"][1])
            if cl is not None and cl.tile_at(dx, dy) == "door_locked":
                if hero.pos is not None and hero.pos[0] == cl.id:
                    return (
                        f"Open the locked cell door ({_way(hero.pos[1:], (dx, dy))}) "
                        f"and speak with {quest['prisoner']}."
                    )
                return (
                    f"{quest['prisoner']} is locked inside {quest['dungeon_name']} "
                    f"({cl.name}). Pick or kick the door open."
                )
            return f"Talk to {quest['prisoner']} (j) to free them."
        d_pos = (int(quest["dungeon_pos"][0]), int(quest["dungeon_pos"][1]))
        spot = world_spot(state, quest["dungeon_map"], d_pos)
        return f"Enter {quest['dungeon_name']} ({_way(here, spot)}) to find the locked cell."

    if kind == "consecrate":
        way, owner, on_it = _altar_step(state, quest)
        keys = f"ress j, then c, then choose {quest['god_name']}."
        if on_it:
            return f"P{keys} {_owner_note(state, owner)}"
        return f"Stand on the altar in {quest['altar_place']} ({way}). There p{keys}"

    if kind == "desecrate":
        way, _, on_it = _altar_step(state, quest)
        cost = f"It costs {DESECRATE_LOSS} favor with {quest['rival_name']}."
        if on_it:
            return f"Press j, then X. {cost}"
        return (
            f"Stand on the altar in {quest['altar_place']} ({way}). There press j, then X. {cost}"
        )

    if kind == "hunt":
        kills = int(quest.get("kills", 0))
        need = int(quest.get("target_count", 1))
        if kills >= need:
            giver = state.entities.get(quest["to_id"])
            if giver is not None and giver.pos is not None and hero.pos is not None:
                if giver.pos[0] == hero.pos[0]:
                    return (
                        f"Return to {quest['to']} ({_way(hero.pos[1:], giver.pos[1:])}). "
                        "Next to them, press j."
                    )
                there = world_spot(state, giver.pos[0])
                return f"Return to {quest['to']} in {quest['place']} ({_way(here, there)})."
            return f"Return to {quest['to']} for your reward."
        return f"Progress: {kills}/{need} {quest['monster_name']} slain.{_prey_step(state, quest)}"

    pack, worn = _copies(state, quest)
    target = state.entities.get(quest["to_id"])
    there, whom = "", "them"
    if target is not None and target.pos is not None and hero.pos is not None:
        if target.pos[0] == hero.pos[0]:
            there = f"{quest['to']} is {_way(hero.pos[1:], target.pos[1:])}"
        else:
            there = f"{quest['place']} is {_way(here, world_spot(state, target.pos[0]))}"
            whom = quest["to"]
    if pack:
        return f"You have the {quest['item']}. {there}. Next to {whom}, press j."
    if worn:
        return f"Take the {quest['item']} off before you hand it over. {there}."
    return f"{_item_step(state, quest)} {there}."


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
        if quest_kind(quest) not in (*_ERRANDS, "sacrifice"):
            continue
        pack, worn = _copies(state, quest)
        if pack or worn or _on_floor(state, quest):
            continue
        source = quest.get("source")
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


def place_quest_cells(state: GameState, level: Level, rules_def: dict[str, Any]) -> None:
    """Carve pending rescue cells and seed hunted monsters when a dungeon floor is generated."""
    from udom.engine.locks import carve_prison_cell
    from udom.engine.needs import free_tiles
    from udom.gen.fallback._common import spawn_entity_from_template

    entrance = dungeon_entrance_for_level(state, level.id)
    for quest in open_quests(state):
        kind = quest_kind(quest)
        if kind == "rescue" and quest.get("prisoner_id") is None and entrance is not None:
            d_pos = (int(quest["dungeon_pos"][0]), int(quest["dungeon_pos"][1]))
            if (quest["dungeon_map"], d_pos[0], d_pos[1]) == entrance:
                rng = Rng(derive_seed(state.seed, f"{level.id}:cell:{quest['id']}"))
                placed = carve_prison_cell(
                    state,
                    level,
                    rules_def,
                    str(quest["prisoner"]),
                    rng,
                    quest_id=int(quest["id"]),
                )
                if placed is not None:
                    prisoner, door = placed
                    quest["cell_level"] = level.id
                    quest["cell_door"] = [door[0], door[1]]
                    quest["prisoner_id"] = prisoner.id
                    quest["to_id"] = prisoner.id
                    state.add_message(
                        f"You hear faint knocking behind a locked door — {quest['prisoner']} "
                        "may be close.",
                        "important",
                    )
        elif kind == "hunt" and int(quest.get("kills", 0)) < int(quest.get("target_count", 1)):
            tpl_id = str(quest["monster_template"])
            already = any(
                e.template_id == tpl_id and not e.state.get("boss")
                for e in state.entities.actors_on(level.id)
            )
            if already:
                continue
            tpl = next(
                (t for t in rules_def.get("monster_templates", ()) if t["id"] == tpl_id), None
            )
            tiles = free_tiles(state, level, rules_def)
            if tpl is None or not tiles:
                continue
            rng = Rng(derive_seed(state.seed, f"{level.id}:hunt:{quest['id']}"))
            rng.shuffle(tiles)
            for tx, ty in tiles[:2]:
                spawn_entity_from_template(state.entities, "actor", tpl, level.id, tx, ty)


def stock_hunts(state: GameState, rules_def: dict[str, Any]) -> None:
    """Bring new prey for each hunt that has none left, or it could never be finished.

    Unexplored floors get theirs from ``place_quest_cells``, so they come first.
    """
    from udom.gen.fallback._common import spawn_entity_from_template

    for quest in open_quests(state):
        missing = int(quest.get("target_count", 1)) - int(quest.get("kills", 0))
        if quest_kind(quest) != "hunt" or missing <= 0 or _goal_tile(state, quest) is not None:
            continue
        tpl = next(
            (
                t
                for t in rules_def.get("monster_templates", ())
                if t["id"] == quest["monster_template"]
            ),
            None,
        )
        rng = Rng(derive_seed(state.seed, f"hunt:{quest['id']}:{quest.get('kills', 0)}"))
        found = _lair(state, rules_def, rng) if tpl is not None else None
        if tpl is None or found is None:
            continue
        level, tiles = found
        for x, y in tiles[:missing]:
            spawn_entity_from_template(state.entities, "actor", tpl, level.id, x, y)
        state.add_message(
            f"Quest update: more {quest['monster_name']} have come to {level.name}.", "important"
        )


def _lair(
    state: GameState, rules_def: dict[str, Any], rng: Rng
) -> tuple[Level, list[Spot]] | None:
    """Return a level for new prey and its free tiles: if possible a floor of the nearest dungeon.

    The hero's own level is the last choice, and there only tiles out of sight count.
    """
    from udom.engine.locks import _reach
    from udom.engine.needs import free_tiles

    here, hero = _hero_spot(state), state.player().pos
    terrain = {t["id"]: t for t in rules_def.get("terrain", ())}
    ranked = []
    for level in state.levels.values():
        if level.kind == "dungeon" or level.kind == "overworld_chunk":
            spot = world_spot(state, level.id)
            away = chebyshev(here, spot) if here is not None and spot is not None else 10**9
            mine = hero is not None and level.id == hero[0]
            ranked.append((mine, level.kind != "dungeon", away, rng.randint(0, 999), level.id))
    for mine, *_, level_id in sorted(ranked):
        level = state.levels[level_id]
        ways = [(int(e["pos"][0]), int(e["pos"][1])) for e in level.exits]
        near = _reach(level, terrain, ways or [level.crossroads])
        tiles = [t for t in free_tiles(state, level, rules_def) if t in near]
        if mine and hero is not None:
            tiles = [
                t
                for t in tiles
                if t not in level.visible and chebyshev(t, hero[1:]) > _PREY_GAP
            ]
        if tiles:
            rng.shuffle(tiles)
            return level, tiles
    return None


def on_monster_killed(state: GameState, victim: Entity, rules_def: dict[str, Any]) -> None:
    """Update open boss bounty and hunt quests when a monster dies."""
    _ = rules_def
    for quest in open_quests(state):
        kind = quest_kind(quest)
        if kind == "boss_bounty" and not quest.get("slain"):
            matched = victim.state.get("bounty_quest_id") == quest["id"]
            if not matched and victim.state.get("boss") and victim.pos is not None:
                entrance = dungeon_entrance_for_level(state, victim.pos[0])
                d_pos = (int(quest["dungeon_pos"][0]), int(quest["dungeon_pos"][1]))
                matched = entrance == (quest["dungeon_map"], d_pos[0], d_pos[1])
            if matched:
                quest["slain"] = True
                quest["boss_name"] = victim.name
                state.add_message(
                    f"Quest update: {victim.name} is slain! Return to {quest['to']}.",
                    "important",
                )
        elif kind == "hunt":
            need = int(quest.get("target_count", 1))
            kills = int(quest.get("kills", 0))
            if (
                kills < need
                and not victim.state.get("boss")
                and victim.template_id == quest["monster_template"]
            ):
                kills += 1
                quest["kills"] = kills
                if kills >= need:
                    state.add_message(
                        f"Quest update: {kills}/{need} {quest['monster_name']} slain! "
                        f"Return to {quest['to']}.",
                        "important",
                    )
                else:
                    state.add_message(
                        f"Quest progress: {kills}/{need} {quest['monster_name']} slain."
                    )


def on_altar_sacrificed(
    state: GameState,
    god_id: str,
    altar_pos: tuple[str, int, int],
    item_template: str,
    rules: RulesInterface,
    *,
    source_rules_dir: Path,
    versions_root: Path,
    provider: AIProvider | None = None,
    budget: BudgetManager | None = None,
    model: str = "",
    wait_fn: Callable[[Callable[[], PrayerResult]], PrayerResult] | None = None,
) -> PrayerResult | None:
    """Complete a sacrifice quest when the matching item is offered at the target altar."""
    from udom.gods.piety import PietyTracker
    from udom.gods.prayer import grant_quest_law

    matched = next(
        (
            q
            for q in open_quests(state)
            if quest_kind(q) == "sacrifice"
            and q["god_id"] == god_id
            and q["template"] == item_template
            and (q["altar_level"], int(q["altar_pos"][0]), int(q["altar_pos"][1])) == altar_pos
        ),
        None,
    )
    if matched is None:
        return None

    reason = (
        f"As a quest reward for sacrificing a {matched['item']} on the altar of "
        f"{matched['god_name']}, add one new beneficial declarative law."
    )

    def _run() -> PrayerResult:
        return grant_quest_law(
            state,
            god_id,
            reason,
            rules,
            source_rules_dir=source_rules_dir,
            versions_root=versions_root,
            provider=provider,
            budget=budget,
            model=model,
        )

    res = wait_fn(_run) if wait_fn is not None else _run()
    matched["status"] = "done"
    if res.accepted:
        law_title = (
            str(state.codex_history[-1].get("title", res.law_id))
            if state.codex_history
            else res.law_id
        )
        state.add_message(
            f"Quest done: {matched['god_name']} grants '{law_title}' as a World Law!",
            "important",
        )
    else:
        PietyTracker(rules.define()).adjust(state, god_id, 25)
        _grant_quest_xp(
            state,
            rules,
            done_msg=(
                f"Quest done: {matched['god_name']} honors your offering with +25 favor "
                "and wisdom."
            ),
            chronicle_text=f"Sacrificed {_a(matched['item'])} to {matched['god_name']}.",
            actors=[f"e:{state.player_id}", f"god:{god_id}"],
        )
    return res


def on_altar_consecrated(
    state: GameState,
    god_id: str,
    altar_pos: tuple[str, int, int],
    rules: RulesInterface,
) -> dict[str, Any] | None:
    """Complete a consecrate quest when the target altar is consecrated to the named deity."""
    from udom.gods.piety import PietyTracker

    matched = next(
        (
            q
            for q in state.quests
            if q["status"] == "open"
            # Taking an altar from the rival serves the god as well as destroying it.
            and quest_kind(q) in ("consecrate", "desecrate")
            and q["god_id"] == god_id
            and (q["altar_level"], int(q["altar_pos"][0]), int(q["altar_pos"][1])) == altar_pos
        ),
        None,
    )
    if matched is None:
        return None
    matched["status"] = "done"
    if quest_kind(matched) == "desecrate":
        _rival_altar_gone(state, matched, rules)
        return matched
    PietyTracker(rules.define()).adjust(state, god_id, CONSECRATE_FAVOR)
    _grant_quest_xp(
        state,
        rules,
        done_msg=(
            f"Quest done: altar consecrated to {matched['god_name']} "
            f"(+{CONSECRATE_FAVOR} bonus favor)."
        ),
        chronicle_text=(
            f"Consecrated an altar at {matched['altar_place']} to {matched['god_name']}."
        ),
        actors=[f"e:{state.player_id}", f"god:{god_id}"],
    )
    return matched


def _rival_altar_gone(state: GameState, quest: dict[str, Any], rules: RulesInterface) -> None:
    from udom.gods.piety import PietyTracker

    PietyTracker(rules.define()).adjust(state, quest["god_id"], DESECRATE_FAVOR)
    _grant_quest_xp(
        state,
        rules,
        done_msg=(
            f"Quest done: {quest['god_name']} rejoices that {quest['rival_name']} lost an altar "
            f"(+{DESECRATE_FAVOR} favor)."
        ),
        chronicle_text=(
            f"Took the altar at {quest['altar_place']} from {quest['rival_name']} "
            f"for {quest['god_name']}."
        ),
        actors=[f"e:{state.player_id}", f"god:{quest['god_id']}"],
    )


def on_altar_desecrated(
    state: GameState, altar_pos: tuple[str, int, int], rules: RulesInterface
) -> dict[str, Any] | None:
    """Complete the quest of a priest who wanted this altar destroyed."""
    for quest in state.quests:
        if (
            quest["status"] == "open"
            and quest_kind(quest) == "desecrate"
            and _altar_spot(quest) == altar_pos
        ):
            quest["status"] = "done"
            _rival_altar_gone(state, quest, rules)
            return quest
    return None


def _supplied(
    state: GameState, quest: dict[str, Any], paid: int, rules: RulesInterface
) -> None:
    """Pay what the merchant had promised, less what the hero already got, and close the quest."""
    from udom.engine.loot import _add_gold

    quest["status"] = "done"
    rest = max(0, int(quest["pays"]) - paid)
    if rest:
        _add_gold(state, rest)
    more = " more" if paid else ""
    money = f" and pays {rest}{more} {quest['money']}" if rest else ""
    _grant_quest_xp(
        state,
        rules,
        done_msg=f"Quest done: {quest['to']} takes the {quest['item']}{money}.",
        chronicle_text=f"Found {_a(quest['item'])} for {quest['to']}.",
        actors=[f"e:{state.player_id}", f"e:{quest['to_id']}"],
    )


def on_item_sold(
    state: GameState, merchant: Entity, item: Entity, paid: int, rules: RulesInterface
) -> None:
    """Close the quest of a merchant who was waiting for this very item."""
    for quest in open_quests(state):
        if (
            quest_kind(quest) == "supply"
            and quest["to_id"] == merchant.id
            and quest["template"] == item.template_id
        ):
            _supplied(state, quest, paid, rules)
            return


def announce(state: GameState) -> None:
    """Point the way when the hero arrives on another map.

    Outside that is for the current quest, and elsewhere for those that end on this very map.
    """
    level = state.current_level()
    current = current_quest(state)
    for quest in open_quests(state):
        targets = (quest.get("level"), quest.get("altar_level"), quest.get("cell_level"))
        if level.id in targets or (quest is current and level.kind == "overworld_chunk"):
            state.add_message(f"Quest: {next_step(state, quest)}")


def level_xp(rules_def: dict[str, Any], level: int) -> int:
    """Return the XP between ``level`` and the next one, or of the last step at the top."""
    table = rules_def.get("xp_table") or (0, 100)
    step = max(1, min(level, len(table) - 1))
    return int(table[step] - table[step - 1])


def _grant_quest_xp(
    state: GameState,
    rules: RulesInterface,
    *,
    scale: float = 1.0,
    done_msg: str,
    chronicle_text: str,
    actors: list[str],
) -> int:
    from udom.engine.actions import check_level_up
    from udom.engine.ops import apply_ops
    from udom.story.chronicle import append_event

    hero = state.player()
    rdef = rules.define()
    level = int(hero.stats.get("level", 1))
    roll = state.rng.stream("quests").randint(1, 10)
    percent = 25 + 5 * roll
    whole = level_xp(rdef, level)
    xp = max(1, round(whole * percent * scale / 100))
    state.add_message(f"{done_msg} (+{xp} XP)", "important")
    cue(state, "quest_done")
    scale_note = f" x{scale:g}" if scale != 1.0 else ""
    state.add_message(
        f"Reward: 1d10 = {roll} -> {percent}% of a level ({whole} XP){scale_note}", "math"
    )
    apply_ops(state, [{"op": "grant_xp", "target": hero.id, "amount": xp}], rdef)
    check_level_up(state, hero, rules)
    append_event(state, "quest", chronicle_text, actors=actors, weight=0.7, tags=["quest"])
    return xp


def deliver(state: GameState, npc_id: int, rules: RulesInterface) -> dict[str, Any] | None:
    """Turn in any quest completed by speaking to or bumping ``npc_id``."""
    hero = state.player()
    for quest in open_quests(state):
        kind = quest_kind(quest)
        if kind in _ERRANDS and quest["to_id"] == npc_id:
            pack, _ = _copies(state, quest)
            if not pack:
                continue
            item = pack[0]
            if item.qty > 1:
                item.qty -= 1
            else:
                hero.inventory.remove(item.id)
                state.entities.remove(item.id)
            if kind == "supply":
                _supplied(state, quest, 0, rules)
                return quest
            quest["status"] = "done"
            _grant_quest_xp(
                state,
                rules,
                done_msg=f"Quest done: {quest['to']} takes the {quest['item']}.",
                chronicle_text=(
                    f"Brought {_a(quest['item'])} to {quest['to']} for {quest['from']}."
                ),
                actors=[f"e:{hero.id}", f"e:{npc_id}"],
            )
            return quest
        if kind == "boss_bounty" and quest["to_id"] == npc_id and quest.get("slain"):
            quest["status"] = "done"
            _grant_quest_xp(
                state,
                rules,
                scale=1.25,
                done_msg=(
                    f"Quest done: {quest['to']} rewards you for slaying {quest['boss_name']}."
                ),
                chronicle_text=(
                    f"Slew {quest['boss_name']} in {quest['dungeon_name']} for {quest['from']}."
                ),
                actors=[f"e:{hero.id}", f"e:{npc_id}"],
            )
            return quest
        if kind == "hunt" and quest["to_id"] == npc_id:
            if int(quest.get("kills", 0)) < int(quest.get("target_count", 1)):
                continue
            quest["status"] = "done"
            _grant_quest_xp(
                state,
                rules,
                done_msg=(
                    f"Quest done: {quest['to']} rewards you for culling {quest['monster_name']}."
                ),
                chronicle_text=(
                    f"Slew {quest['target_count']} {quest['monster_name']} for {quest['from']}."
                ),
                actors=[f"e:{hero.id}", f"e:{npc_id}"],
            )
            return quest
        if kind == "rescue" and quest.get("prisoner_id") == npc_id:
            cl = state.levels.get(str(quest.get("cell_level") or ""))
            door = quest.get("cell_door")
            if cl is not None and door is not None:
                if cl.tile_at(int(door[0]), int(door[1])) == "door_locked":
                    continue
            quest["status"] = "done"
            state.entities.remove(npc_id)
            _grant_quest_xp(
                state,
                rules,
                done_msg=f"Quest done: {quest['prisoner']} escapes to safety!",
                chronicle_text=(
                    f"Freed {quest['prisoner']} from {quest['dungeon_name']}."
                ),
                actors=[f"e:{hero.id}", f"e:{npc_id}"],
            )
            return quest
    return None


def completion_line(quest: dict[str, Any]) -> str:
    """Return the NPC's spoken reaction when turning in ``quest``."""
    kind = quest_kind(quest)
    if kind == "boss_bounty":
        return f"{quest['boss_name']} is dead? Well fought — you have earned every bit of this."
    if kind == "rescue":
        return "You broke the cell! Thank you — I will find my own way back to the light."
    if kind == "hunt":
        return f"Fewer {quest['monster_name']} to trouble the road. Well done."
    if kind == "supply":
        return f"The {quest['item']}! Just what I needed. Here is your money, as agreed."
    return f"The {quest['item']}! {quest['from']} kept their word. Thank you."


def waiting_line(state: GameState, npc_id: int) -> str | None:
    """Return what ``npc_id`` says if waiting on an unfinished quest."""
    for q in open_quests(state):
        if q.get("to_id") != npc_id:
            continue
        kind = quest_kind(q)
        if kind in _ERRANDS:
            return f"Do you have my {q['item']}? I am still waiting for it."
        if kind == "boss_bounty" and not q.get("slain"):
            return f"Is {q['boss_name']} dead yet? It still haunts {q['dungeon_name']}."
        if kind == "hunt" and int(q.get("kills", 0)) < int(q.get("target_count", 1)):
            return (
                f"You have slain {q.get('kills', 0)}/{q['target_count']} {q['monster_name']}. "
                "Finish the hunt."
            )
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
        line = completion_line(done)
        note = f"The hero just completed your quest: {goal(done)}. Thank them."
        return note, f"'{line}'", False
    mine = open_quests(state)
    wait = waiting_line(state, npc.id)
    waiting = next((q for q in mine if q.get("to_id") == npc.id), None)
    if wait is not None and waiting is not None:
        step = next_step(state, waiting)
        state.add_message(f"Quest: {step}")
        note = f"You wait for the hero to finish: {goal(waiting)}."
        return note, f"'{wait}'", False
    given = next(
        (q for q in mine if q["from_id"] == npc.id and quest_kind(q) in QUEST_KINDS), None
    )
    if given is None and asks_for_work(text):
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


def source(quest: dict[str, Any]) -> str:
    """Say who the quest is from."""
    words = {"rumor": "Heard from", "place": "Directions from"}
    return f"{words.get(quest_kind(quest), 'For')} {quest['from']}."


def settle(state: GameState, rules: RulesInterface) -> None:
    """Close the quests that end by themselves. Runs after every turn and purchase."""
    from udom.gm import directions, rumors

    rumors.settle(state, rules)
    directions.settle(state)
    stock_hunts(state, rules.define())


def describe(state: GameState) -> str:
    """List the open quests for the chat."""
    mine = open_quests(state)
    done = sum(q["status"] == "done" for q in state.quests)
    if not mine:
        return f"No open quests ({done} done). Ask people for work: stand next to them, press j."
    lines = [f"Open quests ({done} done). /quests drop <number> gives one up."]
    for quest in mine:
        text = goal(quest)
        lines.append(f"  {quest['id']}. {text[0].upper()}{text[1:]}. {source(quest)}")
        lines.append(f"     {next_step(state, quest)}")
    return "\n".join(lines)


def give_up(quest: dict[str, Any]) -> None:
    quest["status"] = "dropped"
    quest.pop("chosen", None)


def drop(state: GameState, number: str) -> str:
    quest = next((q for q in open_quests(state) if str(q["id"]) == number), None)
    if quest is None:
        return "There is no open quest with that number. /quests lists them."
    give_up(quest)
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
