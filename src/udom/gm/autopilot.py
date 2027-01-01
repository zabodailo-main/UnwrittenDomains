"""Lets the Game Master carry out legal player key-actions in the GM chat.

The autopilot plans only over tiles the hero has seen, never cheats, never steps into
hazards, and pays real turns/energy through the normal engine actions. It stops and asks
as soon as something dangerous or important turns up, or when any key is pressed.
"""

from __future__ import annotations

import heapq
import math
import re
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from udom.engine.actions import (
    DREW_WEAPON,
    _is_hostile,
    ascend_or_leave,
    descend_or_enter,
    drop,
    equip,
    move_or_bump,
    pickup,
    ranged_in_hand,
    shot_problem,
    swap_weapon,
    terrain_map,
    throw_or_shoot,
    unequip,
    use_ability,
    use_item,
    wait,
)
from udom.engine.entities import Entity
from udom.engine.fov import has_line_of_sight
from udom.engine.items import (
    RING_SLOTS,
    SLOT_LABELS,
    WEAPON_SLOTS,
    _fmt_num,
    ammo_type_label,
    find_matching_ammo,
    format_equip_stat_changes,
    format_item_label,
    format_item_stats,
    is_launcher,
    is_ranged_item,
    is_weapon_ammo,
    item_ammo_type,
    item_qty,
    item_slot,
    other_set,
    place_for,
    total_matching_ammo,
    weapon_to_swap_to,
)
from udom.engine.level import Level, handle_overworld_edge, provide_location_level
from udom.engine.locks import LOCKED
from udom.engine.loot import is_container, take_from_floor
from udom.engine.needs import (
    _SLEEP_HEAL_EVERY,
    _TOO_AWAKE,
    CRITICAL,
    FULL,
    NEEDS,
    drink,
    water_tiles,
)
from udom.engine.needs import levels as needs_levels
from udom.engine.needs import tier as need_tier
from udom.engine.ops import apply_ops
from udom.engine.outfit import best_outfit
from udom.engine.recognition import seen_as
from udom.engine.skills import (
    collect_available_skills,
    pending_points,
    spend_skill_point,
    spend_stat_point,
    trainable_stats,
)
from udom.engine.trade import buy as trade_buy
from udom.engine.trade import buy_price, is_merchant
from udom.engine.trade import sell as trade_sell
from udom.gods.pantheon import (
    altar_god_for_pos,
    convert_altar,
    desecrate_altar,
    is_altar_shattered,
    swear_patron,
)
from udom.gods.piety import PietyTracker
from udom.rules.api import chebyshev
from udom.rules.client import RulesInterface, snapshot_entity
from udom.rules.content import stat_name

if TYPE_CHECKING:
    from udom.engine.game import GameState

Tile = tuple[int, int]

DIRECTIONS: dict[str, Tile] = {
    "n": (0, -1),
    "ne": (1, -1),
    "e": (1, 0),
    "se": (1, 1),
    "s": (0, 1),
    "sw": (-1, 1),
    "w": (-1, 0),
    "nw": (-1, -1),
}
_SECTORS = ("e", "se", "s", "sw", "w", "nw", "n", "ne")
_DIRECTION_NAMES = {
    "n": "north",
    "ne": "north-east",
    "e": "east",
    "se": "south-east",
    "s": "south",
    "sw": "south-west",
    "w": "west",
    "nw": "north-west",
}
_LANDMARK_TAGS = frozenset({"stairs", "altar", "entrance"})
_DOWN_TERRAIN = frozenset({"stairs_down", "dungeon_entrance", "town_gate"})
_DOWN_EXIT_KINDS = frozenset({"down", "enter"})
_UP_EXIT_KINDS = frozenset({"up", "leave"})
_WALK_KINDS = frozenset(
    {"go", "pickup", "explore", "climb", "loot", "approach", "quest", "travel", "talk"}
)
_CROSSING_KINDS = frozenset({"quest", "travel"})  # Walks that go on from map to map.
_MAX_STEPS = 300
_MAX_SEARCH_STEPS = 1500  # To loot and explore a whole floor.
_LOCK_COST = 2000  # Locks come last: as far as 20 tiles.
_MAX_SEQUENCE = 20
_DETOUR = 10  # How much farther away than at the start a way into the dark may lead.
_MAX_BLOCKED_TURNS = 5
ASK = "What do we do?"
_QUESTIONS = (ASK, "What next?", "Shall we keep going?", "Shall I pick it up, or keep going?")
_FIGHT_UNTIL = 40  # Percent of life at which a fight stops if the GM names no limit.

AUTOPILOT_INSTRUCTION = (
    "You can run ANY legal player key-action in GAMER mode via `autopilot` — do NOT refuse "
    "normal player actions (equipping, using items, trading, walking, etc.) as cheating. "
    "For one action set `action` to one of: `go`, `pickup`, `explore`, `equip`, `unequip`, "
    "`drop`, `use`, `drink`, `wait`, `sleep`, `descend`, `ascend`, `attack`, `shoot`, "
    "`ability`, `buy`, `sell`, `train_stat`, `train_skill`, `sacrifice`, `swear_patron`, "
    "`convert_altar`, `desecrate_altar`. "
    "Whole jobs are one action, and the engine finds the way and the items: "
    "`go_to_exit` walks to the way up; `ascend` also climbs it, one floor; "
    "`climb_to_surface` climbs every floor until out of the dungeon; "
    "`travel` walks to a town or dungeon of `known_places` and enters it, from anywhere and across "
    "maps (`name`: its exact name; never `go` with a direction for that), or outdoors to the "
    "next map (`direction` n, e, s or w); "
    "`sell_all` walks to the merchant and sells many items not equipped. Always name them: "
    "`only`: [\"everything\"], or `only`/`except` with kinds (weapon, armor, shield, jewelry, "
    "apparel (all worn things), ammo, food, drink, potion) or item names. Worn things, the other "
    "weapon set and unique items stay anyway unless named in `only`, so don't list them; "
    "`equip_best` puts on the best known gear of the whole pack, which the engine compares by "
    "itself, also what `inventory` leaves out (`only`: [\"apparel\"] or [\"weapon\"] for a part). "
    "Use it whenever the player wants the best or proper gear or clothes, never a list of `equip` "
    "then; compare the stats yourself only for a special wish such as stealth or charisma; "
    "`loot` walks to many floor items, gold and containers, opens these and takes what is inside: "
    "`scope` is `visible` (default), `floor` (all seen on this floor) or `explore` (also search "
    "the unexplored rest of the floor, for 'don't stop' or 'until all is explored'), "
    "and `filter` limits it to "
    "one kind (also gold, container) or name. Never list many `pickup` steps instead. "
    "Add `ignore_enemies`: true to these walks only if the player says to ignore enemies. "
    "For multiple steps set `{\"action\": \"sequence\", \"actions\": [...]}` (up to 20 steps). "
    "`pickup` takes one floor item by `item_id`, `name` or `pos`. "
    "Use exact ids from context: `inventory` (`item_id`), `in_sight` (`target`/`pos`), "
    "(items there with `visible`: false were seen earlier and can be fetched too; never promise "
    "one with `reachable`: false), "
    "`nearby_merchants` (`target` merchant id, `item_id` stock id), `ability_defs` "
    "(`ability_id`), `player.skills` (`skill`), `level_up_pending` (`stat`), "
    "`pantheon_status` / `current_altar` (`god_id`). "
    "`go`/`explore` take `direction` (n, ne, e, se, s, sw, w, nw); `go`/`wait` take `steps`; "
    "`unequip` takes `slot` or `item_id`; `shoot` takes `target` or `pos`, and `item_id` only for "
    "a certain weapon; it takes a weapon from the pack in hand first and finds the ammo itself. "
    "The engine executes real turns right after your reply, stops for danger, and prints the "
    "exact outcome and before->after derived stats itself — so keep `reply` to one short "
    "sentence about starting the action(s) and do NOT guess outcomes or post-action stats. "
    "Otherwise omit `autopilot`."
)

#: The kinds of goods the GM model may name in ``sell_all``, and the item tags they stand for.
SELL_KINDS: dict[str, frozenset[str]] = {
    "weapon": frozenset({"weapon"}),
    "armor": frozenset({"armor", "shield"}),
    "shield": frozenset({"shield"}),
    "ammo": frozenset({"ammo"}),
    "food": frozenset({"food"}),
    "drink": frozenset({"drink"}),
    "potion": frozenset({"healing", "mana", "buff", "cure", "potion"}),
    "book": frozenset({"book"}),
}

#: More kinds of goods, by the start of the slots where they are worn. Rings often have no tag.
_APPAREL: dict[str, tuple[str, ...]] = {
    "jewelry": ("ring", "neck"),
    "apparel": ("ring", "neck", "head", "body", "feet", "off_hand"),
}

#: The kinds of things the GM model may name in the ``filter`` of ``loot``.
LOOT_KINDS: dict[str, frozenset[str]] = {
    **SELL_KINDS,
    "gold": frozenset({"gold"}),
    "money": frozenset({"gold"}),
    "container": frozenset({"container"}),
}


# Asking the model again can't help with these.
_WORLD_FORBIDS = frozenset(
    "no_altar no_exit no_points no_quest no_water no_way no_weapon not_equippable not_hostile "
    "not_usable".split()
)


@dataclass(frozen=True)
class OrderError:
    """Why the GM model's order can't be carried out, in words for the player."""

    code: str
    reason: str
    hint: str = ""

    def __str__(self) -> str:
        return f"{self.reason} {self.hint}".strip()

    @property
    def repairable(self) -> bool:
        """Whether a better worded order could work, as nothing in the world forbids it."""
        return self.code not in _WORLD_FORBIDS


@dataclass(frozen=True)
class Order:
    """One legal action (or queued sequence) the player asked the autopilot to run."""

    kind: str  # action name, "sequence", or "done"
    label: str
    pos: Tile | None = None
    entity_id: int | None = None
    direction: str = ""
    item_id: int | None = None
    slot: str = ""
    ability_id: str = ""
    stat_id: str = ""
    skill_id: str = ""
    god_id: str = ""
    steps: int = 0
    queue: tuple[Order, ...] = ()
    surface: bool = False  # Climb floor after floor until the dungeon is left.
    items: tuple[int, ...] = ()  # What to sell in one go, or the only things to loot.
    kept: tuple[int, ...] = ()  # One of a kind, so only sold when named.
    bold: bool = False  # The player said to ignore enemies: only low life stops the walk.
    names: tuple[str, ...] = ()  # Kinds or names to loot; empty means everything.
    whole_floor: bool = False  # Loot what was seen anywhere on this floor, not only in view.
    explore: bool = False  # Loot, and look for more in the dark places of this floor.
    reach: int = 1  # How close to come to an enemy with "approach". Over 1, in a clear line.
    direct: bool = False  # The player pointed at it, so finds on the way don't stop the walk.
    stop_below: int = 0  # Percent of life at which a fight stops.
    part: str = ""  # Of the best gear only the "weapon" or the "apparel"; empty means all.
    about: str = ""  # What to talk about: "work", "rumors", or nothing in particular.


def bearing(dx: int, dy: int) -> str:
    """Return the compass direction closest to ``(dx, dy)``; south is positive y."""
    return _SECTORS[round(math.atan2(dy, dx) / (math.pi / 4)) % 8]


def _towards(direction: str, dx: int, dy: int) -> bool:
    """Whether ``(dx, dy)`` lies within a neighboring compass sector of ``direction``."""
    if not direction:
        return True
    if (dx, dy) == (0, 0):
        return False
    gap = abs(_SECTORS.index(bearing(dx, dy)) - _SECTORS.index(direction))
    return min(gap, 8 - gap) <= 1


def _is_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _item_id_arg(raw: dict[str, Any]) -> int | None:
    for key in ("item_id", "target"):
        val = raw.get(key)
        if _is_int(val):
            return int(val)
    return None


# --- Seeing and path finding --------------------------------------------------------------


def _player_tile(state: GameState) -> Tile:
    pos = state.player().pos
    return pos[1], pos[2]


def _visible(state: GameState, kind: str) -> list[Entity]:
    level = state.current_level()
    return [
        e
        for e in state.entities.on_level(level.id, kind=kind)  # type: ignore[arg-type]
        if e.id != state.player_id and e.pos is not None and (e.pos[1], e.pos[2]) in level.visible
    ]


def _floor_items(state: GameState, *, remembered: bool = False) -> list[Entity]:
    """Return the items in view, and with ``remembered`` those on all known tiles."""
    if not remembered:
        return _visible(state, "item")
    level = state.current_level()
    return [
        e
        for e in state.entities.items_on(level.id)
        if e.pos is not None
        and ((e.pos[1], e.pos[2]) in level.visible or level.is_remembered(e.pos[1], e.pos[2]))
    ]


def _walkable(level: Level, x: int, y: int, tdefs: dict[str, dict[str, Any]]) -> bool:
    """Whether the hero knows this tile and can safely walk on it. Doors can be opened."""
    if not level.is_remembered(x, y):
        return False
    tid = level.tile_at(x, y)
    tdef = tdefs.get(tid, {})
    if "hazard" in tdef.get("tags", ()):
        return False
    return tid in ("door_closed", LOCKED) or bool(tdef.get("passable", False))


def _paths(
    state: GameState,
    tdefs: dict[str, dict[str, Any]],
    blocked: Iterable[Tile],
) -> tuple[dict[Tile, int], dict[Tile, Tile]]:
    """Return the travel cost to every reachable known tile, and each tile's predecessor."""
    level = state.current_level()
    start = _player_tile(state)
    closed = set(blocked)
    chests = (e for e in state.entities.items_on(level.id) if e.state.get("lock"))
    locked = {(e.pos[1], e.pos[2]) for e in chests if e.pos is not None}
    hero = state.player()
    can_kick = 2 * hero.stats.get("hp", 0) >= hero.stats.get("max_hp", 0)
    cost: dict[Tile, int] = {start: 0}
    prev: dict[Tile, Tile] = {}
    heap: list[tuple[int, Tile]] = [(0, start)]
    while heap:
        spent, tile = heapq.heappop(heap)
        if spent > cost[tile]:
            continue
        for dx, dy in DIRECTIONS.values():
            nxt = (tile[0] + dx, tile[1] + dy)
            if nxt in closed or not _walkable(level, *nxt, tdefs):
                continue
            tid = level.tile_at(*nxt)
            # Diagonal steps cost a little more, so straight walks look straight.
            step = max(50, int(tdefs.get(tid, {}).get("move_cost", 100)) or 100)
            step += (1 if dx and dy else 0) + (100 if tid == "door_closed" else 0)
            if tid == LOCKED or nxt in locked:
                if not can_kick:
                    continue
                step += _LOCK_COST
            if spent + step < cost.get(nxt, 1 << 30):
                cost[nxt] = spent + step
                prev[nxt] = tile
                heapq.heappush(heap, (spent + step, nxt))
    return cost, prev


def _route(prev: dict[Tile, Tile], goal: Tile) -> list[Tile]:
    route = [goal]
    while route[-1] in prev:
        route.append(prev[route[-1]])
    return route[-2::-1]


def _border(level: Level) -> list[Tile]:
    w, h = level.width, level.height
    return [(x, y) for y in range(h) for x in range(w) if x in (0, w - 1) or y in (0, h - 1)]


def _borders_dark(level: Level, tile: Tile) -> bool:
    x, y = tile
    return any(
        level.in_bounds(x + dx, y + dy) and not level.is_remembered(x + dx, y + dy)
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))
    )


def _frontier(state: GameState, cost: dict[Tile, int], direction: str, origin: Tile) -> Tile | None:
    """Return the cheapest reachable tile that borders an unseen one."""
    level = state.current_level()
    here = _player_tile(state)
    best: tuple[int, Tile] | None = None
    for tile, spent in cost.items():
        x, y = tile
        if tile == here or not _towards(direction, x - origin[0], y - origin[1]):
            continue
        if (best is None or (spent, tile) < best) and _borders_dark(level, tile):
            best = (spent, tile)
    return best[1] if best is not None else None


def _tile_in_direction(
    state: GameState, tdefs: dict[str, dict[str, Any]], direction: str, steps: int
) -> Tile | None:
    """Return the farthest known tile in ``direction`` that needs no long detour."""
    ox, oy = _player_tile(state)
    sx, sy = DIRECTIONS[direction]
    cost, prev = _paths(state, tdefs, _actor_tiles(state))
    best: tuple[int, int, Tile] | None = None
    for tile, spent in cost.items():
        dx, dy = tile[0] - ox, tile[1] - oy
        if sx and sy:
            along, aside = min(dx * sx, dy * sy), abs(dx * sx - dy * sy)
        else:
            along, aside = dx * sx + dy * sy, abs(dx * sy) + abs(dy * sx)
        if along < 1 or aside > along or (steps and along > steps):
            continue
        rank = (2 * along - 3 * aside, -spent, tile)
        if (best is None or rank > best) and len(_route(prev, tile)) <= 2 * along + 2:
            best = rank
    return best[2] if best is not None else None


def _actor_tiles(state: GameState) -> list[Tile]:
    return [(e.pos[1], e.pos[2]) for e in _visible(state, "actor") if e.pos is not None]


def _landmarks(state: GameState, tdefs: dict[str, dict[str, Any]]) -> dict[Tile, str]:
    """Return the known stairs, altars and entrances with their names."""
    level = state.current_level()
    out: dict[Tile, str] = {}
    for idx in level.memory:
        tdef = tdefs.get(level.terrain[idx], {})
        if _LANDMARK_TAGS.intersection(tdef.get("tags", ())):
            tile = (idx % level.width, idx // level.width)
            out[tile] = _terrain_name(level.terrain[idx], tdefs)
    return out


def _terrain_name(tid: str, tdefs: dict[str, dict[str, Any]]) -> str:
    return str(tdefs.get(tid, {}).get("name") or tid.replace("_", " "))


def _known_exit_tiles(state: GameState, *, down: bool) -> list[Tile]:
    """Return remembered tiles that act as down/enter or up/leave exits."""
    level = state.current_level()
    found: set[Tile] = set()
    kinds = _DOWN_EXIT_KINDS if down else _UP_EXIT_KINDS
    for idx in level.memory:
        tx, ty = idx % level.width, idx // level.width
        ex = level.exit_at(tx, ty)
        if ex is not None and ex.get("kind") in kinds:
            found.add((tx, ty))
        elif down and level.terrain[idx] in _DOWN_TERRAIN:
            found.add((tx, ty))
        elif not down and level.terrain[idx] == "stairs_up":
            found.add((tx, ty))
    return sorted(found)


def _standing_on_exit(state: GameState, *, down: bool) -> bool:
    level = state.current_level()
    x, y = _player_tile(state)
    tid = level.tile_at(x, y)
    ex = level.exit_at(x, y)
    if down:
        return tid in _DOWN_TERRAIN or (ex is not None and ex.get("kind") in _DOWN_EXIT_KINDS)
    if ex is not None and ex.get("kind") in _UP_EXIT_KINDS:
        return True
    if level.kind == "town" and (x == 0 or y == 0 or x == level.width - 1 or y == level.height - 1):
        return any(e.get("kind") == "leave" for e in level.exits)
    return False


def in_sight(state: GameState, rules_def: dict[str, Any]) -> list[dict[str, Any]]:
    """List what the GM model may send the hero to or target."""
    player = state.player()
    px, py = _player_tile(state)
    out: list[dict[str, Any]] = []
    level, tdefs = state.current_level(), terrain_map(rules_def)
    reachable, _ = _paths(state, tdefs, [])
    for ent in _floor_items(state, remembered=True):
        assert ent.pos is not None
        tile = (ent.pos[1], ent.pos[2])
        thing: dict[str, Any] = {
            "id": ent.id,
            "name": ent.name,
            "pos": list(tile),
            "visible": tile in level.visible,
            "reachable": tile in reachable,
        }
        if is_container(ent):
            thing["container"] = True
        out.append(thing)
    for ent in _visible(state, "actor"):
        assert ent.pos is not None
        entry: dict[str, Any] = {"id": ent.id, "name": ent.name, "pos": [ent.pos[1], ent.pos[2]]}
        if _is_hostile(player, ent):
            entry["hostile"] = True
        if is_merchant(ent):
            entry["merchant"] = True
        out.append(entry)
    for (x, y), name in _landmarks(state, tdefs).items():
        out.append({"name": name, "pos": [x, y]})
    for entry in out:
        dx, dy = entry["pos"][0] - px, entry["pos"][1] - py
        entry["steps"] = max(abs(dx), abs(dy))
        if entry["steps"]:
            entry["direction"] = bearing(dx, dy)
    # Things seen earlier come last, so that they never crowd out what is in view.
    out.sort(key=lambda e: (not e.get("visible", True), int(e["steps"])))
    return out[:30]


def nearby_merchants(state: GameState, rules: RulesInterface) -> list[dict[str, Any]]:
    """List visible merchants and their stock with exact item ids and prices."""
    rdef = rules.define()
    px, py = _player_tile(state)
    out: list[dict[str, Any]] = []
    for ent in _visible(state, "actor"):
        if not is_merchant(ent) or ent.pos is None:
            continue
        stock: list[dict[str, Any]] = []
        for iid in ent.inventory[:24]:
            item = state.entities.get(iid)
            if item is None:
                continue
            stock.append(
                {
                    "id": item.id,
                    "name": item.name,
                    "price": buy_price(state, item, rules),
                    "stats_text": format_item_stats(item, rules_def=rdef, include_slot=True),
                }
            )
        out.append(
            {
                "id": ent.id,
                "name": ent.name,
                "pos": [ent.pos[1], ent.pos[2]],
                "steps": max(abs(ent.pos[1] - px), abs(ent.pos[2] - py)),
                "stock": stock,
            }
        )
    out.sort(key=lambda m: int(m["steps"]))
    return out


def order_context(state: GameState, rules: RulesInterface) -> str:
    """Describe in a few lines what an order can be about.

    It uses names, as small models mix up ids. Only equal things in different places get a ``#id``.
    """
    rdef, player = rules.define(), state.player()
    seen = in_sight(state, rdef)
    names = [str(e["name"]) for e in seen]

    def _kind(item: Entity) -> str:
        kind = next((k for k, tags in LOOT_KINDS.items() if tags & seen_as(item)[1]), "")
        worn_on = str(item_slot(item, rdef))
        return kind or ("jewelry" if worn_on.startswith(_APPAREL["jewelry"]) else "")

    def _line(title: str, parts: Iterable[str]) -> list[str]:
        text = "; ".join(p for p in parts if p)
        return [f"{title}: {text}"] if text else []

    floor, folk, places = [], [], []
    for e in seen:
        ent = state.entities.get(e["id"]) if "id" in e else None
        name = str(e["name"])
        if ent is not None and names.count(name) > 1:
            name = f"{name} #{ent.id}"
        notes = [f"{e['steps']} steps {e['direction']}" if e["steps"] else "here"]
        if ent is None:
            places.append(f"{name} ({notes[0]})")
        elif ent.kind == "item":
            notes.insert(0, _kind(ent))
            notes += [] if e["visible"] else ["seen earlier"]
            notes += [] if e["reachable"] else ["can't be reached"]
            floor.append(f"{name} ({', '.join(n for n in notes if n)})")
        else:
            role = "enemy" if _is_hostile(player, ent) else "merchant" if is_merchant(ent) else ""
            folk.append(f"{name} ({', '.join(n for n in (role, *notes) if n)})")
    worn = {i: slot for slot, i in player.equipment.items()}
    pack = []
    for item in (e for i in player.inventory if (e := state.entities.get(i)) is not None):
        notes = [_kind(item), "worn" if item.id in worn else ""]
        extra = ", ".join(n for n in notes if n)
        pack.append(f"{item.name} ({extra})" if extra else item.name)
    known = set(player.state.get("abilities", ()))
    stat_pts, skill_pts = pending_points(player)
    skills = collect_available_skills(rdef, state.world_concept) if skill_pts else []
    lines = [
        *_line("On the floor", floor),
        *_line("People and monsters", folk),
        *_line("Places", places),
        *_line("In the pack", dict.fromkeys(pack)),
        *_line(
            "Abilities",
            (str(a.get("name", a["id"])) for a in rdef.get("abilities", ()) if a["id"] in known),
        ),
        *_line(
            f"Stats to raise ({stat_pts} points)",
            (str(s.get("name", s["id"])) for s in trainable_stats(rdef)) if stat_pts else (),
        ),
        *_line(f"Skills to train ({skill_pts} points)", (str(s["name"]) for s in skills)),
    ]
    for shop in nearby_merchants(state, rules):
        lines += _line(f"For sale at {shop['name']}", (str(i["name"]) for i in shop["stock"]))
    return "\n".join(lines)


# --- Understanding the player -------------------------------------------------------------

_DIRECTION_RE = re.compile(
    r"\b(?:(north|nord|south|sud)[\s-]*(east|ost|west)|(north|nord|south|sud|east|ost|west)"
    r"|(ne|nw|se|sw))(?:ern|wards?)?\b"
)
_CONTINUE_RE = re.compile(
    r"(?:ok(?:ay)?|yes|please|just|\W)*"
    r"(?:continue|resume|proceed|carry on|go on|keep (?:going|walking|exploring))"
    r"(?:please|\W)*"
)
_SPREE_RE = re.compile(
    r"/?kill\s*(?:'|th)?em\s*all|/?killall"
    r"|kill (?:all|everyone|everybody|everything)(?: (?:the )?(?:enemies|monsters|foes|hostiles))?"
    r"(?: (?:here|around|around (?:me|you|us|here)|in sight))?"
)
_FILLER = frozenset(
    "please lets let's let us can could you now ok okay gm hey the that this those a an to "
    "toward towards over there in on at of from up then just some direction side my".split()
)
_NON_DIRECT_WORDS = frozenset(
    "don't dont not never should could would what why how compare before after all best "
    "and then if when which show tell list explain help".split()
)
_EXPLORE_VERBS = frozenset({"explore", "scout"})
_EXPLORE_WORDS = frozenset(
    "dark darkness unexplored unseen unknown area areas room rooms map level place floor "
    "everything everywhere around rest all surroundings dungeon cave caves corner corners part "
    "parts more further remaining whole".split()
)
_PICKUP_VERBS = frozenset({"pick", "grab", "take", "get", "collect", "fetch", "loot"})
_GO_VERBS = frozenset({"go", "walk", "head", "move", "run", "step", "travel", "approach"})
_EQUIP_VERBS = frozenset({"equip", "wear", "wield"})
_BEST_WORDS = frozenset({"best", "properly", "strongest"})
_CLOTHES_WORDS = frozenset({"clothes", "clothing", "apparel", "armor", "armour", "outfit"})
_OUTFIT_WORDS = (
    _EQUIP_VERBS
    | _BEST_WORDS
    | _CLOTHES_WORDS
    | frozenset(
        "a all and available backpack bag can carry carrying could dress equipment everything for "
        "from gear gm got have hero i in inventory item items me my myself now of on our "
        "pack please possible put stuff that the there things to up us we weapon weapons "
        "with you yourself".split()
    )
)
_UNEQUIP_VERBS = frozenset({"unequip", "remove"})
_DROP_VERBS = frozenset({"drop"})
_USE_VERBS = frozenset({"use", "eat", "quaff", "read"})
_DRINK_VERBS = frozenset({"drink"})
_SLEEP_VERBS = frozenset({"sleep", "nap", "rest"})
_WAIT_VERBS = frozenset({"wait"})
_DESCEND_VERBS = frozenset({"descend", "enter", "dive", "delve"})
_ASCEND_VERBS = frozenset({"ascend", "leave"})
_CLIMB_OUT_VERBS = _GO_VERBS | _ASCEND_VERBS | {"climb", "return"}
_DESCEND_WORDS = frozenset(
    {
        "stairs",
        "down",
        "dungeon",
        "entrance",
        "cave",
        "portal",
        "shaft",
        "silo",
        "door",
        "gate",
        "hole",
        "pit",
        "nearby",
        "here",
        "closest",
        "nearest",
        "inside",
        "in",
        "into",
        "below",
        "from",
        "you",
    }
)
_ASCEND_WORDS = frozenset(
    {
        "stairs",
        "up",
        "level",
        "area",
        "town",
        "out",
        "outside",
        "surface",
        "exit",
        "nearby",
        "here",
        "from",
        "you",
    }
)
_DOWN_HINT_WORDS = frozenset(
    {"down", "dungeon", "entrance", "cave", "portal", "shaft", "silo", "hole", "pit", "below"}
)
_ALL_ORDER_VERBS = (
    _EXPLORE_VERBS
    | _PICKUP_VERBS
    | _GO_VERBS
    | _EQUIP_VERBS
    | _UNEQUIP_VERBS
    | _DROP_VERBS
    | _USE_VERBS
    | _DRINK_VERBS
    | _SLEEP_VERBS
    | _WAIT_VERBS
    | _DESCEND_VERBS
    | _ASCEND_VERBS
)
_ALL_WORDS = frozenset({"all", "everything", "anything"})
_SWEEP_WORDS = _ALL_WORDS | frozenset(
    "here visible around nearby sight i see room floor level whole entire item items thing "
    "things stuff loot".split()
)
_WHOLE_FLOOR_RE = re.compile(r"\b(?:(?:this|whole|entire) floor|level|loot (?:the )?floor)\b")
_DONT_STOP_RE = re.compile(
    r"\b(?:(?:don'?t|do not|never) stop|without (?:stopping|a stop)|non-?stop)\b"
)
_EXPLORE_TOO_RE = re.compile(
    r"\bexplor(?:e|ing)\b|\bunexplored\b|\b(?:until|till)\b.*\bexplored\b"
)
_WORD_RE = re.compile(r"(?:[^\W_]|')+")
_ANY_ITEM_WORDS = frozenset({"it", "item", "thing", "loot"})
_WATER_WORDS = frozenset({"water", "waterskin", "skin", "flask", "sip"})


def _words(text: str) -> set[str]:
    return set(_WORD_RE.findall(text.lower().replace("_", " ")))


def _read(text: str) -> tuple[str, list[str], str]:
    """Split a request into its verb, the words that matter and a direction."""
    direction = ""

    def _note(match: re.Match[str]) -> str:
        nonlocal direction
        parts = "".join(g[0] if len(g) > 2 else g for g in match.groups() if g)
        direction = parts.replace("o", "e")  # "ost"
        return " "

    rest = _DIRECTION_RE.sub(_note, text.lower())
    tokens = [t for t in _WORD_RE.findall(rest) if t not in _FILLER]
    return (tokens[0] if tokens else ""), tokens[1:], direction


def looks_like_order(text: str) -> bool:
    """Whether ``text`` starts like an order to act, even if its goal is unknown."""
    return _read(text)[0] in _ALL_ORDER_VERBS


def format_autopilot_help() -> str:
    """Return a GM-chat reference of zero-LLM and LLM-assisted autopilot commands."""
    return (
        "The GM plays for you, until you press a key (one AI call per decision):\n"
        "  /autopilot go [goal]   Goals to try: level 10, level up, quest, quests,\n"
        "    gold 500, depth 3, explore, surface, turns 300, survive, or your own words\n"
        "Zero-LLM Autopilot (instant, no AI call):\n"
        '  Resume: "continue", "keep exploring", "carry on"\n'
        '  Explore: "explore", "explore north", "scout the remaining rooms"\n'
        '  Loot: "loot", "pick up everything here", "loot the whole floor",\n'
        '    "loot, don\'t stop" (also explores the rest of the floor),\n'
        '    "grab <item>", "take <item> to the east"\n'
        '  Fight: "killemall", "kill all enemies" (also the K key): strikes down every\n'
        "    enemy around, and stops only when badly hurt\n"
        '  Move: "walk north 5 steps", "go to <npc/item>", "approach the altar",\n'
        '    "walk to the stairs", "go to town", "go to <known town or dungeon>"\n'
        '  Exits: "go down", "enter the dungeon", "ascend the stairs", "leave this level"\n'
        '  Rest/Drink: "sleep until rested", "wait 10 turns",\n'
        '    "drink from waterskin", "drink <pack drink>"\n'
        '  Pack: "equip <item>", "unequip <slot/item>", "use <consumable>", "drop <item>"\n'
        '  Item page open: "put it on", "take it off", "put it down", "drink it"\n'
        "LLM-assisted Autopilot (uses GM model):\n"
        '  Combat: "shoot the nearest goblin", "attack <foe>", "cast <ability> at <foe>"\n'
        '  Trade: "buy <item>", "sell all spare weapons and armor",\n'
        '    "sell everything except potions"\n'
        '  Altars/Travel/Train: "climb back to the surface", "swear oath to <god>",\n'
        '    "sacrifice <item>", "train <stat>", "learn <skill>"\n'
        '  Multi-step: "equip <weapon>, then loot the room and go down"\n'
        "Any key stops a walk; autopilot pauses automatically when danger or loot appears.\n"
        "When it breaks off, the keys go to the map at once."
    )


def _nearest(state: GameState, tiles: Iterable[tuple[Tile, Any]], direction: str) -> Any:
    px, py = _player_tile(state)
    found = [
        (max(abs(x - px), abs(y - py)), i, value)
        for i, ((x, y), value) in enumerate(tiles)
        if _towards(direction, x - px, y - py)
    ]
    return min(found)[2] if found else None


def _pile_name(item: Entity) -> str:
    count = item_qty(item)
    return f"{count} {item.name}" if count > 1 else item.name


def _taken_by_stepping(item: Entity) -> bool:
    return is_container(item) or bool(item.stats.get("gold_amount"))


def _item_order(item: Entity) -> Order:
    if is_container(item):
        # Its contents spill onto the floor, and the player wants those.
        return Order("loot", f"looting {item.name}", items=(item.id,))
    return Order("pickup", f"fetching {item.name}", entity_id=item.id)


def order_for_item(item: Entity) -> Order:
    """Return the order to fetch, or to open, the item the player pointed at."""
    return replace(_item_order(item), direct=True)


def walk_order(state: GameState, rules_def: dict[str, Any], tile: Tile) -> Order | None:
    """Return the order to walk to a tile that is unexplored or can be walked on, else nothing."""
    level = state.current_level()
    if level.is_remembered(*tile) and not _walkable(level, *tile, terrain_map(rules_def)):
        return None
    return Order("go", "walking there", pos=tile, direct=True)


def first_step(state: GameState, rules_def: dict[str, Any], tile: Tile) -> Tile | None:
    """Return the tile next to the hero on the way to ``tile``, or ``None`` without a way."""
    for blocked in (_actor_tiles(state), []):
        cost, prev = _paths(state, terrain_map(rules_def), blocked)
        if tile in cost:
            return next(iter(_route(prev, tile)), None)
    return None


def visit_order(person: Entity) -> Order:
    """Return the order to walk up to ``person``."""
    return Order("go", f"walking to {person.name}", entity_id=person.id, direct=True)


def quest_order(*, bold: bool = False) -> Order:
    """Return the order to walk to the goal of the current quest, through stairs and gates."""
    return Order("quest", "following the quest", direct=True, bold=bold)


def loot_order(*, bold: bool = False) -> Order:
    """Return the order to pick up everything in view, or else what was seen on this floor."""
    return Order("loot", "picking up everything", bold=bold)


def outfit_order(part: str = "") -> Order:
    """Return the order to put on the best gear in the pack, or only a ``part`` of it."""
    return Order("outfit", "putting on the best gear", part=part)


def _parse_outfit(text: str) -> Order | None:
    """Understand "equip the best gear I have" and the like, if nothing else is asked."""
    words = _words(text)
    verb = words & (_EQUIP_VERBS | {"dress"}) or {"put", "on"} <= words or {"gear", "up"} <= words
    if not (verb and words & _BEST_WORDS and words <= _OUTFIT_WORDS):
        return None
    clothes, arms = bool(words & _CLOTHES_WORDS), bool(words & {"weapon", "weapons"})
    return outfit_order("" if clothes == arms else "apparel" if clothes else "weapon")


def spree_order() -> Order:
    """Return the order to strike down every enemy around the hero, whatever else turns up."""
    return Order("spree", "killing spree", bold=True)


def approach_order(foe: Entity, reach: int = 1) -> Order:
    """Return the order to come close enough to ``foe`` to hit it."""
    return Order("approach", f"approaching {foe.name}", entity_id=foe.id, reach=reach, direct=True)


def _go_direction(
    state: GameState, rules_def: dict[str, Any], direction: str, steps: int
) -> Order | None:
    pos = _tile_in_direction(state, terrain_map(rules_def), direction, steps)
    label = f"walking {_DIRECTION_NAMES[direction]}"
    return Order("go", label, pos=pos, steps=steps) if pos else None


def _known_words(item: Entity) -> set[str]:
    """Return the words that fit an item, as far as the hero knows it."""
    template_id, tags = seen_as(item)
    return _words(item.name) | _words(template_id) | tags


def _match_pack_item(
    state: GameState,
    names: set[str],
    predicate: Callable[[Entity], bool] | None = None,
) -> Entity | None:
    """Match a unique item in the player's pack by name/template/tags."""
    if not names:
        return None
    player = state.player()
    hits: list[Entity] = []
    for iid in player.inventory:
        item = state.entities.get(iid)
        if item is None:
            continue
        if predicate is not None and not predicate(item):
            continue
        known = _known_words(item)
        if names <= known:
            hits.append(item)
    if len(hits) == 1 or (hits and all(h.template_id == hits[0].template_id for h in hits)):
        return hits[0]
    return None


def _exit_order(state: GameState, *, down: bool, direction: str = "") -> Order:
    kind = "descend" if down else "ascend"
    label = "descending" if down else "ascending"
    if _standing_on_exit(state, down=down):
        return Order(kind, label)
    tiles = _known_exit_tiles(state, down=down)
    if tiles:
        chosen = _nearest(state, [(t, t) for t in tiles], direction)
        if chosen is None and not direction:
            chosen = tiles[0]
        if chosen is not None:
            go_step = Order("go", "walking to the entrance", pos=chosen)
            act_step = Order(kind, label)
            return Order("sequence", f"walking to entrance and {label}", queue=(go_step, act_step))
    return Order(kind, label)


def _has_non_direct_phrasing(text: str) -> bool:
    low = text.lower()
    if "?" in low or "do not" in low or "->" in low:
        return True
    raw_words = set(_WORD_RE.findall(low))
    return bool(raw_words & _NON_DIRECT_WORDS)


def _means_loot_and_explore(text: str) -> bool:
    """Whether the player wants to loot on and on, as in "loot, don't stop"."""
    low = text.lower().replace("’", "'")
    rest = _DONT_STOP_RE.sub(" ", low)
    if "?" in low or (rest == low and not _EXPLORE_TOO_RE.search(low)):
        return False
    words = _words(rest) - _FILLER
    loots = "loot" in words or "looting" in words or (words & _PICKUP_VERBS and words & _ALL_WORDS)
    extra = {"and", "then", "while", "until", "till", "is", "looting", "keep"}
    explores = {"explore", "exploring", "explored"}
    return bool(loots) and words <= (
        _PICKUP_VERBS | _SWEEP_WORDS | _EXPLORE_WORDS | explores | extra
    )


def _place_order(state: GameState, text: str) -> Order | None:
    """Understand "go to town" and "go back to <name of a known town or dungeon>"."""
    from udom.gm import quests

    verb, rest, direction = _read(text)
    if verb not in _GO_VERBS | {"return"} or _has_non_direct_phrasing(text):
        return None
    goal = [w for w in rest if w != "back"]
    place = ""
    if not direction and "town" in goal and set(goal) <= {"town", "nearest", "closest"}:
        if state.current_level().kind != "town":
            place = quests.nearest_town(state)
    elif goal or direction:
        # A name such as "North Keep" holds a direction, so it is read the same way.
        names = sorted(quests.place_names(state))
        place = next((n for n in names if _read(f"go {n}")[1:] == (goal, direction)), "")
    order = _travel_order(state, {"target": place}, _ValidationSim(), "", bold=False)
    return order if isinstance(order, Order) else None


def parse_order(state: GameState, rules_def: dict[str, Any], text: str) -> Order | None:
    """Understand a plain unambiguous order without AI, or return ``None`` when in doubt."""
    if _SPREE_RE.fullmatch(text.lower().strip(" .!")):
        return spree_order()
    if (order := _parse_outfit(text)) is not None:
        return order
    verb, rest, direction = _read(text)
    if not direction and _means_loot_and_explore(text):
        return Order("loot", "looting and exploring", whole_floor=True, explore=True)
    if (
        state.current_level().kind == "dungeon"
        and not direction
        and (verb == "surface" or (verb in _CLIMB_OUT_VERBS and "surface" in rest))
        and set(rest) <= _ASCEND_WORDS | {"back", "dungeon"}
        and not _has_non_direct_phrasing(text)
    ):
        return Order("climb", "climbing to the surface", surface=True)
    if (order := _place_order(state, text)) is not None:
        return order
    if verb in _EXPLORE_VERBS and set(rest) <= _EXPLORE_WORDS:
        return Order("explore", "exploring", direction=direction)
    if verb in _PICKUP_VERBS and not direction and set(rest) <= _SWEEP_WORDS:
        # "Loot the room" means everything, but "take the item" means one thing.
        if _ALL_WORDS & set(rest) or (verb == "loot" and not {"item", "thing"} & set(rest)):
            whole = bool(_WHOLE_FLOOR_RE.search(text.lower()))
            return Order("loot", "picking up everything", whole_floor=whole)
    if verb in _PICKUP_VERBS and rest:
        items = []
        for item in _visible(state, "item"):
            known = _known_words(item)
            if set(rest) <= known | _ANY_ITEM_WORDS and item.pos is not None:
                items.append(((item.pos[1], item.pos[2]), item))
        # Falling back to index order in `_nearest` keeps entities out of comparisons.
        chosen = _nearest(state, items, direction)
        return _item_order(chosen) if chosen is not None else None

    if verb in _GO_VERBS:
        low_tokens = _WORD_RE.findall(text.lower())
        if not direction and rest == ["down"]:
            return _exit_order(state, down=True)
        if not direction and ("up" in low_tokens and not rest):
            return _exit_order(state, down=False)
        if rest and set(rest) <= _DESCEND_WORDS and (set(rest) & _DOWN_HINT_WORDS):
            if _standing_on_exit(state, down=True) or _known_exit_tiles(state, down=True):
                return _exit_order(state, down=True, direction=direction)
        steps = [int(t) for t in rest if t.isdigit()]
        names = {t for t in rest if not t.isdigit()} - {"step", "steps", "tile", "tiles"}
        if not names:
            if not direction or len(steps) > 1 or steps == [0]:
                return None
            return _go_direction(state, rules_def, direction, steps[0] if steps else 0)
        if steps:
            return None
        entities = [
            ((e.pos[1], e.pos[2]), Order("go", f"walking to {e.name}", entity_id=e.id))
            for e in (*_visible(state, "item"), *_visible(state, "actor"))
            if e.pos is not None and names <= _words(e.name)
        ]
        chosen = _nearest(state, entities, direction)
        if chosen is not None:
            return chosen
        level = state.current_level()
        tdefs = terrain_map(rules_def)
        matching = {
            tid
            for tid in set(level.terrain)
            if names <= _words(_terrain_name(tid, tdefs)) | _words(tid)
        }
        here = _player_tile(state)
        tiles = []
        for idx in sorted(level.memory):
            tile = (idx % level.width, idx // level.width)
            if level.terrain[idx] in matching and tile != here:
                name = _terrain_name(level.terrain[idx], tdefs)
                tiles.append((tile, Order("go", f"walking to the {name.lower()}", pos=tile)))
        return _nearest(state, tiles, direction)

    if _has_non_direct_phrasing(text):
        return None

    if verb in _DESCEND_VERBS and (not rest or set(rest) <= _DESCEND_WORDS):
        return _exit_order(state, down=True, direction=direction)
    if verb in _ASCEND_VERBS and (not rest or set(rest) <= _ASCEND_WORDS):
        return _exit_order(state, down=False, direction=direction)

    if direction:
        return None
    if verb in _SLEEP_VERBS and (not rest or set(rest) <= {"awhile", "until", "rested"}):
        return Order("sleep", "sleeping")
    if verb in _WAIT_VERBS:
        cleaned = [t for t in rest if t not in {"turn", "turns", "a", "one"}]
        if not cleaned:
            return Order("wait", "waiting 1 turn", steps=1)
        if len(cleaned) == 1 and cleaned[0].isdigit() and 1 <= int(cleaned[0]) <= _MAX_STEPS:
            n = int(cleaned[0])
            return Order("wait", f"waiting {n} turn{'s' if n != 1 else ''}", steps=n)
        return None
    if verb in _DRINK_VERBS:
        if not rest or set(rest) <= _WATER_WORDS:
            return Order("drink", "drinking")
        item = _match_pack_item(state, set(rest), lambda it: "drink" in it.tags)
        return Order("use", f"drinking {item.name}", item_id=item.id) if item is not None else None
    if verb in _EQUIP_VERBS:
        item = _match_pack_item(state, set(rest), lambda it: bool(item_slot(it, rules_def)))
        return Order("equip", f"equipping {item.name}", item_id=item.id) if item else None
    if verb in _UNEQUIP_VERBS:
        player = state.player()
        names = set(rest)
        for slot, iid in player.equipment.items():
            ent = state.entities.get(iid)
            label_words = _words(SLOT_LABELS.get(slot, slot)) | _words(slot)
            ent_words = (_words(ent.name) | _words(seen_as(ent)[0])) if ent is not None else set()
            if names and names <= label_words | ent_words:
                nm = ent.name if ent is not None else slot
                return Order("unequip", f"unequipping {nm}", item_id=iid, slot=slot)
        return None
    if verb in _DROP_VERBS:
        item = _match_pack_item(state, set(rest))
        return Order("drop", f"dropping {item.name}", item_id=item.id) if item else None
    if verb in _USE_VERBS:
        item = _match_pack_item(state, set(rest), lambda it: "consumable" in it.tags)
        return Order("use", f"using {item.name}", item_id=item.id) if item else None
    return None


def refers_to_it(text: str) -> bool:
    return "it" in _words(text)


def parse_item_order(
    state: GameState, rules_def: dict[str, Any], text: str, item: Entity
) -> Order | None:
    """Understand a plain order about the ``item`` whose page is open, like "put it on"."""
    verb, rest, direction = _read(text)
    if direction or _has_non_direct_phrasing(text):
        return None
    left = set(rest) - {"it", "item", "one", "thing"} - _words(item.name)
    spoken = _words(text)
    if (verb in _EQUIP_VERBS or (verb == "put" and "on" in spoken)) and not left:
        if item_slot(item, rules_def):
            return Order("equip", f"equipping {item.name}", item_id=item.id)
    elif (verb in _UNEQUIP_VERBS and not left) or (verb == "take" and left == {"off"}):
        worn = next((s for s, i in state.player().equipment.items() if i == item.id), "")
        if worn:
            return Order("unequip", f"unequipping {item.name}", item_id=item.id, slot=worn)
    elif (verb in _DROP_VERBS and not left) or (verb == "put" and left == {"down"}):
        return Order("drop", f"dropping {item.name}", item_id=item.id)
    elif verb in _USE_VERBS | _DRINK_VERBS and not left and "consumable" in item.tags:
        # A bare "drink" means the waterskin, unless this is a drink.
        if verb not in _DRINK_VERBS or rest or "drink" in item.tags:
            return Order("use", f"using {item.name}", item_id=item.id)
    return None


@dataclass
class _ValidationSim:
    """Tracks expected inventory/position changes while validating a multi-step sequence."""

    pending_items: set[int] = field(default_factory=set)
    pending_equipped: dict[int, str] = field(default_factory=dict)
    pending_removed: set[int] = field(default_factory=set)
    pending_stock_taken: set[int] = field(default_factory=set)
    pending_unequipped_slots: set[str] = field(default_factory=set)
    will_move: bool = False
    used_stat_pts: int = 0
    used_skill_pts: int = 0

    def has_item(self, state: GameState, iid: int) -> bool:
        if iid in self.pending_removed:
            return False
        if iid in self.pending_items:
            return state.entities.get(iid) is not None
        return iid in state.player().inventory and state.entities.get(iid) is not None


def _tile_arg(ref: Any) -> Tile | None:
    if isinstance(ref, (list, tuple)) and len(ref) == 2 and all(_is_int(v) for v in ref):
        return ref[0], ref[1]
    return None


def _singular(text: str) -> set[str]:
    return {w.removesuffix("s") for w in _words(text)}


def _not_seen(state: GameState, kinds: Iterable[str], ref: Any = None) -> OrderError:
    """Say that the thing meant isn't in sight, and what is."""
    items = "actor" not in kinds
    what = f"'{ref[:40]}'" if isinstance(ref, str) else "that item" if items else "that target"
    names = dict.fromkeys(e.name for kind in kinds for e in _visible(state, kind))
    return OrderError(
        "item_not_found" if items else "target_not_found",
        f"I don't see {what} here.",
        f"In sight: {', '.join(list(names)[:6])}." if names else "",
    )


def _plain_ref(ref: Any) -> Any:
    """Return the id in ``"12"`` or ``"Hand Axe #12"``, and anything else as it is."""
    match = re.search(r"(?:^|#)(\d+)$", ref.strip()) if isinstance(ref, str) else None
    return int(match[1]) if match else ref


def _named(pool: Iterable[Entity], text: str) -> list[Entity] | OrderError:
    """Return the things called ``text``, or an error if it fits different ones."""
    pool = list(pool)
    hits = [e for e in pool if e.name.lower() == text.strip().lower()]
    words = _singular(text)
    hits = hits or [e for e in pool if words and words <= _singular(e.name)]
    if len({"gold" if "gold" in e.tags else e.template_id or e.name for e in hits}) > 1:
        names = ", ".join(dict.fromkeys(e.name for e in hits))
        return OrderError(
            "ambiguous_name", f"'{text[:40]}' could mean several things.", f"{names}."
        )
    return hits


def resolve_entity(
    state: GameState,
    ref: Any,
    *,
    kinds: Iterable[str] = ("item", "actor"),
    include_remembered: bool = False,
) -> Entity | OrderError:
    """Find what the GM model means by an id, a name or ``[x, y]``.

    ``ref`` is one of these, or an order that holds it in any of the usual fields. Things in view
    come first, then with ``include_remembered`` the items on tiles seen earlier.
    """
    kinds = tuple(kinds)
    pools = [[e for kind in kinds for e in _visible(state, kind)]]
    if include_remembered and "item" in kinds:
        pools.append(_floor_items(state, remembered=True))
    fields = ("item_id", "target", "id", "name", "pos")
    refs = [ref.get(key) for key in fields] if isinstance(ref, dict) else [ref]
    refs = [r for r in refs if r not in (None, "", [])]
    if not refs:
        return OrderError("missing_target", "The order doesn't say what is meant.")
    for one in map(_plain_ref, refs):
        tile = _tile_arg(one)
        for pool in pools:
            if _is_int(one):
                hits = [e for e in pool if e.id == one]
            elif tile is not None:
                hits = [e for e in pool if e.pos is not None and e.pos[1:] == tile]
            elif isinstance(one, str):
                named_so = _named(pool, one)
                if isinstance(named_so, OrderError):
                    return named_so
                hits = named_so
            else:
                hits = []
            if hits:
                places = [((e.pos[1], e.pos[2]), e) for e in hits if e.pos is not None]
                return _nearest(state, places, "")
    named = next((r for r in refs if isinstance(r, str) and not r.strip().isdigit()), None)
    return _not_seen(state, kinds, named)


def _pack_item(state: GameState, raw: dict[str, Any], sim: _ValidationSim) -> Entity | OrderError:
    """Return the item in the pack that the order means by id or name."""
    player = state.player()
    pack = [
        state.entities.require(i)
        for i in dict.fromkeys([*player.inventory, *sorted(sim.pending_items)])
        if sim.has_item(state, i)
    ]
    worn = set(player.equipment.values()) | set(sim.pending_equipped)
    found = _pick(pack, raw)
    if found is None:
        return OrderError("missing_item", "The order doesn't say which item in your pack.")
    if isinstance(found, OrderError):
        return found
    if not found:
        return OrderError("not_in_pack", "That item isn't in your pack.")
    # Of two equal things, the spare one is meant.
    return min(found, key=lambda e: e.id in worn)


def _pick(pool: list[Entity], raw: dict[str, Any]) -> list[Entity] | OrderError | None:
    """Return what an order means in ``pool`` by id or name; ``None`` if it names nothing."""
    refs = [raw.get(key) for key in ("item_id", "target", "id", "name")]
    refs = [_plain_ref(r) for r in refs]
    refs = [r for r in refs if _is_int(r) or (isinstance(r, str) and r.strip())]
    for ref in refs:
        found = _named(pool, ref) if isinstance(ref, str) else [e for e in pool if e.id == ref]
        if found:
            return found
    return [] if refs else None


def _launcher_for(
    state: GameState, rules_def: dict[str, Any], ammo_type: str | None = None
) -> Entity | None:
    """Return the weapon in hand if it fits, else the strongest in the pack, loaded ones first."""
    player = state.player()
    pack = [e for i in player.inventory if (e := state.entities.get(i)) is not None]
    fitting = [
        e
        for e in pack
        if is_launcher(e, rules_def)
        and (ammo_type is None or item_ammo_type(e, rules_def) == ammo_type)
    ]
    return max(
        fitting,
        key=lambda e: (
            player.equipment.get("ranged") == e.id,
            find_matching_ammo(player, e, state.entities, rules_def) is not None,
            float(e.stats.get("dmg_max", 0)),
        ),
        default=None,
    )


def _aim(state: GameState, raw: dict[str, Any], missing: str) -> dict[str, Any] | OrderError:
    """Return what a shot or an ability is aimed at, as fields of an ``Order``."""
    target = raw.get("target") or raw.get("name")
    pos = _tile_arg(raw.get("pos")) or _tile_arg(target)
    if target and _tile_arg(target) is None:
        foe = resolve_entity(state, target, kinds=("actor",))
        return foe if isinstance(foe, OrderError) else {"entity_id": foe.id}
    if pos is not None and state.current_level().is_remembered(*pos):
        return {"pos": pos}
    return OrderError("missing_target", missing)


def _by_id_or_name(defs: Iterable[dict[str, Any]], ref: Any) -> dict[str, Any] | None:
    text = str(ref or "").strip().lower()
    defs = [d for d in defs if text]
    return next(
        (d for key in ("id", "name") for d in defs if str(d.get(key, "")).lower() == text), None
    )


def _loot_names(raw: dict[str, Any]) -> tuple[str, ...]:
    """Return the kinds and names that limit a sweep; empty means everything."""
    names: list[str] = []
    for key in ("filter", "only", "item_id", "target", "name"):
        value = raw.get(key)
        for text in value if isinstance(value, list) else [value]:
            if isinstance(text, str) and not text.strip().isdigit():
                names += re.split(r",|&|\band\b", text.lower())
    names = [n.strip() for n in names if n.strip()]
    if any(_words(n) <= _SWEEP_WORDS for n in names):
        return ()
    return tuple(dict.fromkeys(names))


def _means_many(raw: dict[str, Any]) -> bool:
    """Whether a ``pickup`` is really a sweep, as small models at times write it."""
    if raw.get("scope") or raw.get("filter") or raw.get("only"):
        return not any(_is_int(raw.get(k)) for k in ("item_id", "target", "id"))
    texts = [v for k in ("item_id", "target", "name") if isinstance(v := raw.get(k), str)]
    return any(_words(t) & _ALL_WORDS for t in texts) and not _loot_names(raw)


def _fits(item: Entity, names: tuple[str, ...]) -> bool:
    """Whether ``item`` is of one of the kinds or names; no names means that all fit."""
    template_id, seen = seen_as(item)
    known = _singular(f"{item.name} {template_id}") | seen
    for name in names:
        tags = LOOT_KINDS.get(name) or LOOT_KINDS.get(name.removesuffix("s"), frozenset())
        if tags & seen or (_singular(name) and _singular(name) <= known):
            return True
    return not names


def _loot_order(
    state: GameState, raw: dict[str, Any], sim: _ValidationSim, *, bold: bool
) -> Order | OrderError:
    if raw.get("except"):
        return OrderError(
            "bad_filter", "I can't leave things out of a sweep.", "Name what to pick up instead."
        )
    names = _loot_names(raw)
    scope = str(raw.get("scope") or "").lower()
    explore = scope in ("explore", "unexplored")
    whole = explore or scope in ("floor", "level", "map")
    refs = {
        k: v
        for k in ("item_id", "target", "id", "pos")
        if (v := raw.get(k)) and (not isinstance(v, str) or v.strip().isdigit())
    }
    items: tuple[int, ...] = ()
    if refs and not (names or raw.get("filter") or raw.get("only")):
        thing = resolve_entity(state, refs, kinds=("item",), include_remembered=True)
        if not isinstance(thing, OrderError):
            items = (thing.id,)
        elif not raw.get("scope"):
            return thing
    wanted = [e.id for e in _floor_items(state, remembered=whole) if _fits(e, names)]
    sim.pending_items.update(items or wanted)
    sim.will_move = True
    label = f"picking up {', '.join(names) or 'everything'}"
    return Order(
        "loot", label, items=items, names=names, whole_floor=whole, explore=explore, bold=bold
    )


#: The compact commands with an ``op``, and the action each one stands for.
_OPS: dict[str, dict[str, str]] = {
    "item": {"equip": "equip", "unequip": "unequip", "use": "use", "drop": "drop"},
    "combat": {"attack": "attack", "shoot": "shoot", "ability": "ability"},
    "trade": {"buy": "buy", "sell": "sell"},
    "travel": {
        "descend": "descend",
        "ascend": "ascend",
        "exit": "go_to_exit",
        "surface": "climb_to_surface",
    },
    "rest": {"wait": "wait", "sleep": "sleep", "drink": "drink"},
    "altar": {
        "sacrifice": "sacrifice",
        "swear_patron": "swear_patron",
        "convert": "convert_altar",
        "desecrate": "desecrate_altar",
    },
    "train": {"stat": "train_stat", "skill": "train_skill"},
}
_DIRECTION_IDS = {name.replace("-", ""): key for key, name in _DIRECTION_NAMES.items()}


def _plain_steps(raw: Any) -> list[Any]:
    """Return the single actions in the GM model's answer, with compact commands spelled out.

    A command that can't be spelled out becomes an ``OrderError``.
    """
    if isinstance(raw, list):
        return [step for one in raw for step in _plain_steps(one)]
    if not isinstance(raw, dict):
        return [raw]
    raw = dict(raw)
    action = raw.get("action")
    if action in ("sequence", "seq"):
        steps = raw.get("actions") or raw.get("steps")
        return _plain_steps(steps) if isinstance(steps, list) else []
    if action == "move":
        raw["action"] = "go"
    elif action == "travel" and "op" not in raw and set(raw) & {"target", "name", "direction"}:
        pass  # A walk to a place, not the compact command for stairs.
    elif isinstance(action, str) and action in _OPS:
        ops = _OPS[action]
        plain = ops.get(str(raw.pop("op", "")).lower())
        if plain is None:
            return [
                OrderError(
                    "unknown_op",
                    f"The order '{action}' has no valid `op`.",
                    f"Use {', '.join(ops)}.",
                )
            ]
        raw["action"] = action = plain

    where = raw.pop("to", None)
    if isinstance(where, str):
        key = where.strip().lower()
        key = key if key in DIRECTIONS else _DIRECTION_IDS.get(re.sub(r"[ -]", "", key), "")
        raw["direction" if key else "target"] = key or where
    elif where is not None:
        raw["pos" if _tile_arg(where) else "target"] = where
    trained = {"train_stat": "stat", "train_skill": "skill"}.get(str(action), "")
    for short, field_name in (
        ("ref", trained or "item_id"),
        ("item", "item_id"),
        ("turns", "steps"),
        ("using", "ability_id" if action == "ability" else "item_id"),
        ("target", trained),
    ):
        if field_name and short in raw:
            raw.setdefault(field_name, raw.pop(short))

    goods = raw.pop("items", None)
    if goods is None and action == "buy":
        goods = raw.pop("only", None)
    if goods in (None, []):
        return [raw]
    goods = goods if isinstance(goods, list) else [goods]
    if action == "sell" and all(isinstance(g, str) and not g.strip().isdigit() for g in goods):
        return [{**raw, "only": goods}]
    return [{**raw, "item_id": g} for g in goods]


def _altar_order(
    state: GameState, rules_def: dict[str, Any], raw: dict[str, Any], sim: _ValidationSim
) -> Order | OrderError:
    """Return an altar rite, with the walk to the nearest known altar if it needs one."""
    action, level = raw["action"], state.current_level()
    known = [t for t in _landmarks(state, terrain_map(rules_def)) if level.tile_at(*t) == "altar"]
    here = _player_tile(state)
    if level.tile_at(*here) == "altar" and here not in known:
        known.append(here)
    gods: dict[Tile, dict[str, Any] | None] = {}
    for x, y in known:
        broken = is_altar_shattered(state.altar_overrides, level.id, x, y)
        gods[(x, y)] = (
            None
            if broken
            else altar_god_for_pos(state.pantheon, level.id, x, y, overrides=state.altar_overrides)
        )
    if not known:
        return OrderError("no_altar", "I haven't seen an altar here yet.", "Explore first.")
    wanted = _by_id_or_name(state.pantheon, raw.get("god_id"))
    convert = action == "convert_altar"
    if raw.get("god_id") and wanted is None or (convert and wanted is None):
        return OrderError("unknown_god", "The order names no god of this world.")
    if not convert:
        gods = {t: g for t, g in gods.items() if g is not None}
        if not gods:
            return OrderError("no_altar", "This altar is shattered.")
        if wanted is not None:
            gods = {t: g for t, g in gods.items() if g is not None and g["id"] == wanted["id"]}
            if not gods:
                return OrderError("no_altar", f"I haven't seen an altar of {wanted['name']} here.")
    tile = _nearest(state, [(t, t) for t in gods], "")
    god = wanted if convert else gods[tile]
    assert god is not None
    gid, name = str(god["id"]), str(god.get("name", god["id"]))
    if action == "sacrifice":
        item = _pack_item(state, raw, sim)
        if isinstance(item, OrderError):
            return item
        sim.pending_removed.add(item.id)
        sim.pending_equipped.pop(item.id, None)
        rite = Order(action, f"sacrificing {item.name} to {name}", item_id=item.id, god_id=gid)
    else:
        label = {
            "convert_altar": f"consecrating altar to {name}",
            "swear_patron": f"swearing oath to {name}",
            "desecrate_altar": f"desecrating altar of {name}",
        }[action]
        rite = Order(action, label, god_id=gid)
    if tile == here and not sim.will_move:
        return rite
    sim.will_move = True
    walk = Order("go", "walking to the altar", pos=tile)
    return Order("sequence", f"walking to the altar and {rite.label}", queue=(walk, rite))


#: What the hero says to a person. The game answers without AI.
_TALK_LINES = {"work": "Do you have work for me?", "rumors": "Have you heard any rumors?"}


def _travel_order(
    state: GameState, raw: dict[str, Any], sim: _ValidationSim, direction: str, *, bold: bool
) -> Order | OrderError:
    """Return the order to enter a known town or dungeon, or to walk to the next map."""
    from udom.gm import quests

    name = str(raw.get("target") or raw.get("name") or "").strip()
    if name:
        if name.lower() in ("town", "nearest town"):
            name = quests.nearest_town(state) or name
        spot = quests.place_entrance(state, name)
        if spot is None:
            return OrderError("unknown_place", f"I know no town or dungeon called {name[:40]}.")
        place, inside, _ = spot
        if inside == state.current_level_id:
            return OrderError("no_way", f"We are in {place} already.")
        sim.will_move = True
        return Order("travel", f"travelling to {place}", names=(place,), direct=True, bold=bold)
    if direction not in ("n", "e", "s", "w"):
        return OrderError(
            "missing_target", "The order names no known place.", "Or use n, e, s or w."
        )
    if state.current_level().kind != "overworld_chunk":
        return OrderError("no_way", "We can only cross to the next land outdoors.")
    sim.will_move = True
    label = f"crossing the land to the {_DIRECTION_NAMES[direction]}"
    return Order("travel", label, direction=direction, direct=True, bold=bold)


def nearest_water(state: GameState, rules_def: dict[str, Any]) -> Tile | None:
    """Return the closest water the hero has seen on this level."""
    level, wet, here = state.current_level(), water_tiles(rules_def), _player_tile(state)
    known = [
        (idx % level.width, idx // level.width) for idx in level.memory if level.terrain[idx] in wet
    ]
    return min(known, key=lambda t: (chebyshev(here, t), t), default=None)


def _refill_order(
    state: GameState, rules_def: dict[str, Any], sim: _ValidationSim
) -> Order | OrderError:
    water = nearest_water(state, rules_def)
    if water is None:
        return OrderError("no_water", "I haven't seen any water here yet.", "Explore first.")
    drink_up = Order("drink", "drinking and refilling")
    if chebyshev(_player_tile(state), water) <= 1 and not sim.will_move:
        return drink_up
    sim.will_move = True
    walk = Order("go", "walking to the water", pos=water, direct=True)
    return Order("sequence", "walking to the water to drink", queue=(walk, drink_up))


def _fight_order(
    state: GameState, rules_def: dict[str, Any], raw: dict[str, Any], sim: _ValidationSim
) -> Order | OrderError:
    """Return the order to strike an enemy, again and again, until something changes."""
    foe = resolve_entity(state, raw, kinds=("actor",))
    if isinstance(foe, OrderError):
        return foe
    if not _is_hostile(state.player(), foe):
        return OrderError("not_hostile", f"{foe.name} is not an enemy.")
    means = str(raw.get("with") or "").strip()
    blow: Order | OrderError = Order("attack", "", entity_id=foe.id)
    if means.lower() == "ranged":
        blow = _validate_step(state, rules_def, {"action": "shoot", "target": foe.id}, sim)
    elif means and means.lower() != "melee":
        step = {"action": "ability", "ability_id": means, "target": foe.id}
        blow = _validate_step(state, rules_def, step, sim)
        if isinstance(blow, Order) and blow.entity_id is None:
            return OrderError("bad_target", f"{means} has no target.", "Use `ability` for it.")
    if isinstance(blow, OrderError):
        return blow
    limit = raw.get("stop_below")
    limit = max(1, min(95, limit)) if _is_int(limit) else _FIGHT_UNTIL
    sim.will_move = True
    return replace(blow, kind="fight", label=f"fighting {foe.name}", stop_below=limit)


def _validate_step(
    state: GameState,
    rules_def: dict[str, Any],
    raw: Any,
    sim: _ValidationSim,
) -> Order | OrderError:
    if isinstance(raw, OrderError):
        return raw
    action = raw.get("action") if isinstance(raw, dict) else None
    if not isinstance(action, str):
        return OrderError("missing_action", "The order names no action.")
    level = state.current_level()
    player = state.player()
    direction = str(raw.get("direction") or "").lower()
    if direction not in DIRECTIONS:
        direction = ""

    bold = raw.get("ignore_enemies") is True
    names_goods = bool(raw.get("only") or raw.get("except"))
    # Small models at times name the goods but pick the wrong action.
    if action == "sell_all" or (names_goods and action in ("sell", "go_to_exit")):
        if not names_goods:
            # A model that forgets the limit must not sell the whole pack.
            return OrderError(
                "missing_goods", "The order doesn't say what to sell.", "Name the kinds or items."
            )
        sim.will_move = True
        return _sell_all_order(state, rules_def, raw)

    if action == "go_to_exit" and raw.get("target"):
        # Meant for a merchant or an item, not for the way out.
        return OrderError("bad_target", "The way out was mixed up with something else.")

    if action == "climb_to_surface" or (action == "ascend" and bold):
        sim.will_move = True
        surface = action == "climb_to_surface"
        label = "climbing to the surface" if surface else "climbing up"
        return Order("climb", label, surface=surface, bold=bold)

    if action == "go_to_exit":
        sim.will_move = True
        exits = _known_exit_tiles(state, down=False)
        if not exits:
            return Order("ascend", "ascending")  # Says that there is no way up here.
        way_up = _nearest(state, [(t, t) for t in exits], "")
        return Order("go", "walking to the exit", pos=way_up, bold=bold)

    if action == "explore":
        sim.will_move = True
        return Order("explore", "exploring", direction=direction)

    if action == "quest":
        from udom.gm import quests

        if quests.current_quest(state) is None:
            return OrderError("no_quest", "There is no open quest.", "Ask people for work.")
        sim.will_move = True
        return quest_order(bold=bold)

    if action == "travel":
        return _travel_order(state, raw, sim, direction, bold=bold)

    if action == "refill":
        return _refill_order(state, rules_def, sim)

    if action == "talk":
        person = resolve_entity(state, raw, kinds=("actor",))
        if isinstance(person, OrderError):
            return person
        if _is_hostile(player, person):
            return OrderError("hostile", f"{person.name} is an enemy.", "Fight or flee.")
        sim.will_move = True
        about = str(raw.get("about") or "").lower()
        about = about if about in _TALK_LINES else ""
        label = f"talking to {person.name}"
        return Order("talk", label, entity_id=person.id, about=about, direct=True)

    if action == "fight":
        return _fight_order(state, rules_def, raw, sim)

    if action in ("loot", "pickup_all") or (action == "pickup" and _means_many(raw)):
        return _loot_order(state, raw, sim, bold=bold)

    if action == "pickup":
        # Naming a thing seen earlier is enough to go back for it.
        thing = resolve_entity(state, raw, kinds=("item",), include_remembered=True)
        if isinstance(thing, OrderError):
            return thing
        sim.pending_items.add(thing.id)
        sim.will_move = True
        return _item_order(thing)

    if action == "go":
        from udom.gm import quests

        raw_pos = raw.get("pos") or raw.get("target")
        pos = _tile_arg(raw_pos)
        if pos is not None and not level.is_remembered(*pos):
            pos = None
        found = resolve_entity(state, {**raw, "pos": None})
        target = None if isinstance(found, OrderError) else found
        if target is not None:
            sim.will_move = True
            return Order("go", f"walking to {target.name}", entity_id=target.id, bold=bold)
        name = raw.get("target") or raw.get("name")
        if pos is None and isinstance(name, str) and (words := _singular(name)):
            if words & {"exit", "out"}:
                return _validate_step(
                    state, rules_def, {"action": "go_to_exit", "ignore_enemies": bold}, sim
                )
            marks = _landmarks(state, terrain_map(rules_def)).items()
            pos = _nearest(state, [(t, t) for t, n in marks if words <= _singular(n)], "")
        if pos is not None:
            sim.will_move = True
            place = _terrain_name(level.tile_at(*pos), terrain_map(rules_def))
            return Order("go", f"walking to the {place.lower()}", pos=pos, bold=bold)
        if pos is None and isinstance(name, str) and (
            name.lower() == "town" or quests.place_entrance(state, name)
        ):
            return _travel_order(state, {"target": name}, sim, "", bold=bold)
        steps = raw.get("steps")
        if direction:
            order = _go_direction(
                state, rules_def, direction, steps if _is_int(steps) and steps > 0 else 0
            )
            if order is None:
                return OrderError(
                    "no_way", f"I see no open way to the {_DIRECTION_NAMES[direction]}."
                )
            sim.will_move = True
            return replace(order, bold=bold)
        if isinstance(found, OrderError) and found.code != "missing_target":
            return found
        if raw_pos:
            return OrderError("unknown_place", "We haven't seen that place yet.", "Explore first.")
        return OrderError("missing_target", "The order doesn't say where to go.")

    if action == "equip_best":
        only = raw.get("only")
        only = {only} if isinstance(only, str) else set(map(str, only or ()))
        weapon, rest = "weapon" in only, only - {"weapon", "everything"}
        part = "weapon" if weapon and not rest else "apparel" if rest and not weapon else ""
        return outfit_order(part)

    if action in ("equip", "drop", "use"):
        item = _pack_item(state, raw, sim)
        if isinstance(item, OrderError):
            return item
        iid = item.id
        if action == "equip":
            worn = {s: i for s, i in player.equipment.items()
                    if s not in sim.pending_unequipped_slots}
            worn.update({s: i for i, s in sim.pending_equipped.items()})
            slot = place_for(item, worn, rules_def)
            if not slot:
                return OrderError("not_equippable", f"{item.name} can't be equipped.")
            sim.pending_equipped[iid] = slot
            sim.pending_unequipped_slots.discard(slot)
            return Order("equip", f"equipping {item.name}", item_id=iid, slot=slot)
        if action == "drop":
            sim.pending_removed.add(iid)
            sim.pending_equipped.pop(iid, None)
            return Order("drop", f"dropping {item.name}", item_id=iid)
        if "consumable" not in item.tags:
            return OrderError("not_usable", f"{item.name} can't be used up.")
        sim.pending_removed.add(iid)
        return Order("use", f"using {item.name}", item_id=iid)

    if action == "unequip":
        worn = {**player.equipment, **{s: i for i, s in sim.pending_equipped.items()}}
        slot = str(raw.get("slot") or "").strip()
        names = [str(raw.get(k) or "").strip().lower() for k in ("item_id", "target", "name")]
        slot = slot or next((s for s in worn if {s, SLOT_LABELS.get(s, s).lower()} & {*names}), "")
        iid = _item_id_arg(raw)
        if iid is None and not slot:
            pool = [e for i in worn.values() if (e := state.entities.get(i)) is not None]
            picked = _pick(pool, raw)
            if isinstance(picked, OrderError):
                return picked
            if picked == []:
                return OrderError("not_equipped", "You aren't wearing that item.")
            iid = picked[0].id if picked else None
        if iid is not None:
            cur_slot = next((s for s, eq in player.equipment.items() if eq == iid), None)
            if cur_slot is None:
                cur_slot = sim.pending_equipped.get(iid)
            if cur_slot is None or cur_slot in sim.pending_unequipped_slots:
                return OrderError("not_equipped", "You aren't wearing that item.")
            item = state.entities.get(iid)
            label = f"unequipping {item.name}" if item is not None else f"unequipping {cur_slot}"
            sim.pending_equipped.pop(iid, None)
            sim.pending_unequipped_slots.add(cur_slot)
            return Order("unequip", label, item_id=iid, slot=cur_slot)
        if slot and (
            (slot in player.equipment and slot not in sim.pending_unequipped_slots)
            or slot in sim.pending_equipped.values()
        ):
            sim.pending_unequipped_slots.add(slot)
            return Order("unequip", f"unequipping {SLOT_LABELS.get(slot, slot)}", slot=slot)
        if slot:
            return OrderError("not_equipped", f"Nothing is equipped there: {slot}.")
        return OrderError("missing_target", "The order doesn't say what to take off.")

    if action == "drink":
        return Order("drink", "drinking")

    if action == "wait":
        raw_steps = raw.get("steps", 1)
        if not _is_int(raw_steps) or raw_steps < 1:
            return OrderError("bad_steps", "The order doesn't say how many turns to wait.")
        n = min(_MAX_STEPS, int(raw_steps))
        return Order("wait", f"waiting {n} turn{'s' if n != 1 else ''}", steps=n)

    if action == "sleep":
        return Order("sleep", "sleeping")

    if action in ("descend", "ascend"):
        down = action == "descend"
        if _standing_on_exit(state, down=down) or sim.will_move:
            return Order(action, "descending" if down else "ascending")
        tiles = _known_exit_tiles(state, down=down)
        if tiles:
            chosen: Tile | None = None
            raw_pos = raw.get("pos")
            if (
                isinstance(raw_pos, (list, tuple))
                and len(raw_pos) == 2
                and _is_int(raw_pos[0])
                and _is_int(raw_pos[1])
                and (raw_pos[0], raw_pos[1]) in tiles
            ):
                chosen = (raw_pos[0], raw_pos[1])
            else:
                raw_dir = str(raw.get("direction") or "")
                chosen = _nearest(state, [(t, t) for t in tiles], raw_dir)
                if chosen is None and not raw_dir:
                    chosen = tiles[0]
            if chosen is not None:
                sim.will_move = True
                go_step = Order("go", "walking to the entrance", pos=chosen)
                act_step = Order(action, "descending" if down else "ascending")
                return Order(
                    "sequence",
                    f"walking to entrance and {act_step.label}",
                    queue=(go_step, act_step),
                )
        way = "down" if down else "up"
        return OrderError("no_exit", f"I haven't seen a way {way} there yet.", "Explore first.")

    if action == "attack":
        foe = resolve_entity(state, raw, kinds=("actor",))
        if isinstance(foe, OrderError):
            return foe
        if not _is_hostile(player, foe):
            return OrderError("not_hostile", f"{foe.name} is not an enemy.")
        sim.will_move = True
        return Order("attack", f"attacking {foe.name}", entity_id=foe.id)

    if action == "shoot":
        raw_iid = raw.get("item_id")
        if raw_iid is None:
            raw_iid = player.equipment.get("ranged") or player.equipment.get("missile")
        if raw_iid is None:
            spare = _launcher_for(state, rules_def)
            raw_iid = spare.id if spare is not None else None
        if raw_iid is None:
            return OrderError("no_weapon", "You have no ranged weapon.")
        item = _pack_item(state, {"item_id": raw_iid}, sim)
        if isinstance(item, OrderError):
            return item
        if is_weapon_ammo(item, rules_def):
            ammo, item = item, _launcher_for(state, rules_def, item_ammo_type(item, rules_def))
            if item is None:
                return OrderError("no_weapon", f"You have no weapon that fires {ammo.name}.")
        if not is_ranged_item(item, rules_def):
            return OrderError("no_weapon", f"{item.name} is not a ranged weapon.")
        aim = _aim(state, raw, "The order doesn't say what to shoot at.")
        if isinstance(aim, OrderError):
            return aim
        foe_name = state.entities.require(aim["entity_id"]).name if "entity_id" in aim else ""
        label = f"shooting {item.name}" + (f" at {foe_name}" if foe_name else "")
        return Order("shoot", label, item_id=item.id, **aim)

    if action == "ability":
        ab = _by_id_or_name(rules_def.get("abilities", ()), raw.get("ability_id"))
        ab_id = str(ab["id"]) if ab is not None else ""
        known = set(player.state.get("abilities", ()))
        if ab is None or ab_id not in known:
            abilities = rules_def.get("abilities", ())
            names = [str(a.get("name", a["id"])) for a in abilities if a.get("id") in known]
            return OrderError(
                "unknown_ability",
                "You don't have that ability.",
                f"You know: {', '.join(names)}." if names else "",
            )
        targeting = str(ab.get("targeting", "self"))
        name = str(ab.get("name", ab_id))
        if targeting == "self":
            return Order("ability", f"using {name}", ability_id=ab_id)
        aim = _aim(state, raw, f"The order doesn't say where to aim {name}.")
        if isinstance(aim, OrderError):
            return aim
        foe_name = state.entities.require(aim["entity_id"]).name if "entity_id" in aim else ""
        label = f"casting {name}" + (f" on {foe_name}" if foe_name else "")
        return Order("ability", label, ability_id=ab_id, **aim)

    if action in ("buy", "sell"):
        shops = [e for e in _visible(state, "actor") if is_merchant(e) and e.pos is not None]
        mid = raw.get("target")
        if mid is not None:
            chosen_shop = _pick(shops, {"target": mid})
            shops = chosen_shop if isinstance(chosen_shop, list) else []
        merch = _nearest(state, [((e.pos[1], e.pos[2]), e) for e in shops if e.pos], "")
        if merch is None:
            traders = [e.name for e in _visible(state, "actor") if is_merchant(e)]
            return OrderError(
                "no_merchant",
                "The order names no merchant in sight.",
                f"In sight: {', '.join(traders)}." if traders else "Walk to a merchant first.",
            )
        if action == "sell":
            item = _pack_item(state, {k: raw.get(k) for k in ("item_id", "name")}, sim)
            if isinstance(item, OrderError):
                return item
            sim.pending_removed.add(item.id)
            sim.pending_equipped.pop(item.id, None)
            sim.will_move = True
            return Order("sell", f"selling {item.name}", entity_id=merch.id, item_id=item.id)
        stock = [
            e
            for i in merch.inventory
            if i not in sim.pending_stock_taken and (e := state.entities.get(i)) is not None
        ]
        offers = _pick(stock, {k: raw.get(k) for k in ("item_id", "name")})
        if isinstance(offers, OrderError):
            return offers
        if not offers:
            return OrderError("not_for_sale", f"{merch.name} doesn't sell that item.")
        item, iid = offers[0], offers[0].id
        sim.pending_items.add(iid)
        sim.pending_stock_taken.add(iid)
        sim.will_move = True
        return Order("buy", f"buying {item.name}", entity_id=merch.id, item_id=iid)

    if action == "train_stat":
        sp, _ = pending_points(player)
        if sp - sim.used_stat_pts <= 0:
            return OrderError("no_points", "You have no stat points to spend.")
        sdef = _by_id_or_name(trainable_stats(rules_def), raw.get("stat"))
        if sdef is None:
            return OrderError("unknown_stat", "There is no such stat to raise.")
        stat_id = str(sdef["id"])
        sim.used_stat_pts += 1
        return Order("train_stat", f"raising {sdef.get('name', stat_id)}", stat_id=stat_id)

    if action == "train_skill":
        _, kp = pending_points(player)
        if kp - sim.used_skill_pts <= 0:
            return OrderError("no_points", "You have no skill points to spend.")
        avail = collect_available_skills(rules_def, state.world_concept)
        sdef = _by_id_or_name(avail, raw.get("skill"))
        if sdef is None:
            return OrderError("unknown_skill", "You can't train such a skill.")
        skill_id = str(sdef["id"])
        sim.used_skill_pts += 1
        return Order("train_skill", f"training {sdef.get('name', skill_id)}", skill_id=skill_id)

    if action in ("sacrifice", "swear_patron", "convert_altar", "desecrate_altar"):
        return _altar_order(state, rules_def, raw, sim)

    return OrderError("unknown_action", f"I don't know the action '{action[:30]}'.")


def _goods_meant(
    pack: list[Entity], names: Any, rules_def: dict[str, Any]
) -> tuple[list[tuple[Entity, bool]], list[str]]:
    """Return the items meant by kinds and names, each with whether it was named.

    The second list holds what is unknown, so that nothing is sold by mistake.
    """
    if not isinstance(names, list):
        return [], [str(names)]
    found: list[tuple[Entity, bool]] = []
    unknown: list[str] = []
    for name in names:
        text = str(name).lower().strip()
        kind = text if text in _APPAREL or text in SELL_KINDS else text.removesuffix("s")
        if text in ("unequipped", "everything", "all"):
            hits = [(e, False) for e in pack]
        elif kind in _APPAREL or kind in SELL_KINDS:
            worn_kinds = ("armor", "shield") if kind == "apparel" else (kind,)
            tags = frozenset[str]().union(*(SELL_KINDS.get(k, ()) for k in worn_kinds))
            slots = _APPAREL.get(kind, ())
            hits = [
                (e, False)
                for e in pack
                if tags & seen_as(e)[1] or str(item_slot(e, rules_def)).startswith(tuple(slots))
            ]
        else:
            words = {w.removesuffix("s") for w in _words(text)}
            hits = [
                (e, True)
                for e in pack
                if words and words <= {w.removesuffix("s") for w in _words(e.name)}
            ]
            if not hits:
                unknown.append(str(name))
        found += hits
    return found, unknown


def _sell_all_order(
    state: GameState, rules_def: dict[str, Any], raw: dict[str, Any]
) -> Order | OrderError:
    player = state.player()
    in_use = {*player.equipment.values(), *other_set(player)}
    pack = [e for iid in player.inventory if (e := state.entities.get(iid)) is not None]
    wanted, unknown = _goods_meant(pack, raw.get("only") or ["everything"], rules_def)
    # Worn items are never sold, so a model that lists them as exceptions means nothing more.
    spare = raw.get("except") or []
    if isinstance(spare, list):
        spare = [n for n in spare if not str(n).lower().startswith("equipped")]
    spared, unknown_too = _goods_meant(pack, spare, rules_def)
    if unknown or unknown_too:
        named = ", ".join([*unknown, *unknown_too])
        return OrderError(
            "unknown_goods", f"Not in your pack: {named[:80]}.", "Nothing was sold."
        )
    if wanted and all(e.id in in_use for e, _ in wanted):
        named = ", ".join(dict.fromkeys(e.name for e, _ in wanted))
        return OrderError(
            "in_use", f"Worn or in the other weapon set: {named[:80]}.", "Take it off to sell it."
        )
    wanted = [(e, by_name) for e, by_name in wanted if e.id not in in_use]
    keep = {e.id for e, _ in spared}
    named = {e.id for e, by_name in wanted if by_name}
    goods = {e.id: e for e, _ in wanted if e.id not in keep}
    unique = {i for i, e in goods.items() if e.state.get("unique") and i not in named}
    merchants = [e for e in _visible(state, "actor") if is_merchant(e)]
    merchant = _nearest(
        state, [((e.pos[1], e.pos[2]), e) for e in merchants if e.pos is not None], ""
    )
    return Order(
        "sell_many",
        "selling goods",
        entity_id=merchant.id if merchant is not None else None,
        items=tuple(i for i in goods if i not in unique),
        kept=tuple(unique),
    )


def _flatten_orders(orders: Iterable[Order]) -> list[Order]:
    flat: list[Order] = []
    for o in orders:
        if o.queue:
            flat.extend(_flatten_orders(o.queue))
        else:
            flat.append(o)
    return flat


def parse_order_from_ai(
    state: GameState, rules_def: dict[str, Any], raw: Any
) -> tuple[Order | None, OrderError | None]:
    """Check the GM model's ``autopilot`` object or sequence against the legal game state.

    Returns the order, or why there is none. A sequence keeps its valid steps, so it can come
    with an error about those left out.
    """
    sim = _ValidationSim()
    several = isinstance(raw, list) or (
        isinstance(raw, dict) and raw.get("action") in ("sequence", "seq")
    )
    raw = _plain_steps(raw)
    if not several and len(raw) == 1:
        checked = _validate_step(state, rules_def, raw[0], sim)
        return (None, checked) if isinstance(checked, OrderError) else (checked, None)

    built: list[Order] = []
    errors: list[OrderError] = []
    for item in raw[:_MAX_SEQUENCE]:
        step = _validate_step(state, rules_def, item, sim)
        if isinstance(step, OrderError):
            errors.append(step)
        else:
            built.append(step)
    flat = _flatten_orders(built)
    if not flat:
        return None, errors[0] if errors else OrderError("empty", "The order has no steps.")
    order = flat[0] if len(flat) == 1 else None
    order = order or Order("sequence", f"{len(flat)} actions", queue=tuple(flat))
    if not errors:
        return order, None
    left_out = f"Left out {len(errors)} of {min(len(raw), _MAX_SEQUENCE)} steps."
    return order, replace(errors[0], reason=f"{left_out} {errors[0].reason}")


def order_from_ai(state: GameState, rules_def: dict[str, Any], raw: Any) -> Order | None:
    """Like ``parse_order_from_ai``, without the reason for a refusal."""
    return parse_order_from_ai(state, rules_def, raw)[0]


# --- Execution ----------------------------------------------------------------------------


def fully_explored(state: GameState, rules_def: dict[str, Any]) -> bool:
    """Whether no unexplored place of this level can be reached."""
    cost, _ = _paths(state, terrain_map(rules_def), [])
    return _frontier(state, cost, "", _player_tile(state)) is None


class Autopilot:
    """Carries out one order or queued sequence and remembers it for 'continue'."""

    def __init__(self) -> None:
        self.last: Order | None = None
        # A detour, such as fetching an item, returns to the exploring it interrupted.
        self._exploring: Order | None = None
        self.order = Order("explore", "")
        self._queue: list[Order] = []
        self._is_sequence = False
        self._completed: list[str] = []
        self._before_snap: Any = None
        self._had_stat_change = False
        self._rules: RulesInterface | None = None
        self._wait_left = 0
        self._sleep_turns = 0
        self._sleep_needs: dict[str, float] = {}
        self._intentional_transition = False
        self._floors = 0
        # The quest being followed, and the levels crossed on the way.
        self._quest_id: int | None = None
        self._crossed: set[str] = set()
        self._level_at_start = ""
        self._need_tiers: dict[str, int] = {}
        # Peaceful folk move about, so each one is announced only once per session.
        self._met: set[int] = set()
        self._origin: Tile = (0, 0)
        self._level_id = ""
        self._steps = 0
        self._blocked_turns = 0
        self._dangers: set[int] = set()
        self._adjacent: set[int] = set()
        self._life = 0.0
        self._statuses: set[str] = set()
        self._last_message: Any = None
        self._memory: set[int] = set()
        # The sweep under way. "Continue" goes on with it, so it outlives an interruption.
        self._sweep: tuple[Order, str] | None = None
        self._wanted: set[int] = set()
        # The enemies of a killing spree, by where they were last seen, and all their names.
        self._prey: dict[int, Tile] = {}
        self._prey_names: dict[int, str] = {}
        self._whole_floor = False
        self._gained: list[str] = []
        self._opened: list[str] = []
        self._purse = 0
        # For the report: why the run ended, and how things were when it began.
        self._why = "completed"
        self._start: dict[str, Any] = {}
        self._news_kind = "event"
        self.last_report: dict[str, Any] = {}

    @property
    def is_sleeping(self) -> bool:
        return self.order.kind == "sleep"

    @property
    def arrived(self) -> bool:
        """Whether the last order was carried out to its end."""
        return self._why == "completed"

    @property
    def broke_off(self) -> bool:
        """Whether the player or an event ended the last run, so that the player has to act.

        An order that could not even begin doesn't count.
        """
        return self._why == "user_interrupt" or self.last_report.get("status") == "stopped"

    @property
    def is_walk_step(self) -> bool:
        return self.order.kind in _WALK_KINDS

    def parse(self, state: GameState, rules_def: dict[str, Any], text: str) -> Order | None:
        """Like ``parse_order``, and also understands 'continue'."""
        if self.last is not None and _CONTINUE_RE.fullmatch(text.lower().strip()):
            return self.last
        return parse_order(state, rules_def, text)

    def start(self, state: GameState, rules_def: dict[str, Any], order: Order) -> None:
        """Take over the hero. Dangers already in view are the player's own decision."""
        self.last = order
        if order.queue:
            self._queue = list(order.queue[1:])
            self.order = order.queue[0]
            self._is_sequence = len(order.queue) > 1
        else:
            self._queue = []
            self.order = order
            self._is_sequence = False
        if self.order.kind == "explore":
            self._exploring = self.order
        self._completed = []
        self._before_snap = snapshot_entity(state.player(), state.entities)
        self._had_stat_change = False
        self._rules = None
        self._intentional_transition = False
        self._floors = 0
        self._quest_id = None
        self._crossed = {state.current_level_id}
        self._level_at_start = state.current_level_id
        self._why = "completed"
        self._start = self._measure(state, rules_def)
        self._prepare_step(state)
        self._origin = _player_tile(state)
        self._level_id = state.current_level_id
        self._dangers = {e.id for e in self._hostiles(state)}
        self._met.update(e.id for e in _visible(state, "actor"))
        self._remember(state, rules_def)
        if self.order.kind == "attack" and self.order.entity_id is not None:
            self._adjacent.add(self.order.entity_id)

    def _measure(self, state: GameState, rules_def: dict[str, Any]) -> dict[str, Any]:
        player = state.player()
        pack = [e for i in player.inventory if (e := state.entities.get(i)) is not None]
        return {
            "turn": state.turn,
            "life": int(player.stats.get(str(rules_def.get("life_stat", "hp")), 0)),
            "pack": {e.id: item_qty(e) for e in pack},
            "foes": {e.id for e in self._hostiles(state)},
        }

    def report(self, state: GameState, rules_def: dict[str, Any]) -> dict[str, Any]:
        """Return what the run that just ended really did, and keep it as ``last_report``."""
        if not self._start:
            return {}
        now, was = self._measure(state, rules_def), self._start
        turns = now["turn"] - was["turn"]
        why = self._why if state.alive else "won" if state.won else "died"
        gained = [i for i, qty in now["pack"].items() if qty > was["pack"].get(i, 0)]
        foes = sorted(now["foes"] - was["foes"])
        self.last_report = {
            "status": "done" if why == "completed" else "stopped" if turns else "failed",
            "reason": why,
            "turns": turns,
            "gained_items": [state.entities.require(i).name for i in gained],
            "hp_delta": now["life"] - was["life"],
            "spotted": [state.entities.require(i).name for i in foes],
        }
        return self.last_report

    def _prepare_step(self, state: GameState) -> None:
        self._steps = 0
        self._blocked_turns = 0
        self._wait_left = max(1, self.order.steps) if self.order.kind == "wait" else 0
        self._sleep_turns = 0
        self._sleep_needs = needs_levels(state.player()) if self.order.kind == "sleep" else {}
        self._prey, self._prey_names = {}, {}
        if self.order.kind == "loot":
            self._prepare_loot(state)

    def _prepare_loot(self, state: GameState) -> None:
        order = self.order
        self._gained, self._opened = [], []
        self._purse = int(state.player().stats.get("gold", 0))
        if (
            self._sweep is not None
            and self._sweep[0] is order
            and self._sweep[1] == state.current_level_id
        ):
            return
        self._sweep = (order, state.current_level_id)
        self._wanted = set(order.items)
        in_view = any(_fits(e, order.names) for e in _floor_items(state))
        self._whole_floor = order.whole_floor or not in_view

    def expected_steps(self, state: GameState, rules_def: dict[str, Any]) -> int | None:
        """Return the length of the planned walk, or ``None`` when it can't be known."""
        if self.order.kind not in ("go", "pickup"):
            return None
        route = self._plan(state, terrain_map(rules_def))
        return len(route) if isinstance(route, list) else 1

    def pause_for_key(self, state: GameState, rules: RulesInterface) -> str:
        """Save remaining queued steps on manual interrupt and return closing words."""
        self._why = "user_interrupt"
        self._note_loot(state, rules.define())
        remaining: list[Order] = []
        if self.order.kind != "done":
            cur = self.order
            if cur.kind == "wait" and self._wait_left > 0:
                cur = replace(cur, steps=self._wait_left)
            remaining.append(cur)
        remaining.extend(self._queue)
        if self._is_sequence or self._queue or self.order.kind not in _WALK_KINDS:
            if len(remaining) > 1:
                self.last = Order("sequence", f"{len(remaining)} actions", queue=tuple(remaining))
            elif remaining:
                self.last = remaining[0]
        if self._completed:
            return self._finish_text(state, rules, tail="Stopped. What next?")
        return "Stopped. What next?"

    def _outfit_steps(self, state: GameState, rules_def: dict[str, Any]) -> list[Order]:
        """Return the orders that lead from what is worn to the best gear in the pack."""
        hero, store = state.player(), state.entities
        best = best_outfit(hero, store, rules_def, self.order.part)
        steps = [
            Order("unequip", "", item_id=i, slot=s)
            for s, i in hero.equipment.items()
            # A new ring would else push a good one off the hand that it was made for.
            if s in RING_SLOTS and i not in best.values()
        ]
        # A weapon for two hands makes room first, or it would push the shield off again.
        slots = sorted(best, key=lambda s: (s not in WEAPON_SLOTS, s != "off_hand"))
        new = [best[s] for s in slots if best[s] not in hero.equipment.values()]
        return steps + [
            Order("equip", f"equipping {store.require(i).name}", item_id=i) for i in new
        ]

    def _finish_step(self, label: str, *, note: bool = True) -> None:
        if note and label:
            self._completed.append(label)
        self.order = replace(self.order, kind="done", label=label)

    def _abort(
        self, state: GameState, rules: RulesInterface, reason: str, why: str = "blocked"
    ) -> str:
        self._why = why
        self._note_loot(state, rules.define())
        if self._completed:
            return self._finish_text(state, rules, tail=reason)
        return reason

    def _stat_summary(self, state: GameState, rules: RulesInterface | None) -> str:
        if not self._had_stat_change or self._before_snap is None:
            return ""
        after_snap = snapshot_entity(state.player(), state.entities)
        changes = format_equip_stat_changes(self._before_snap, after_snap, rules=rules)
        if rules is not None:
            drv = rules.derive(after_snap)
        else:
            from udom.rules.stock.core import derive as stock_derive

            drv = stock_derive(after_snap)
        dmin = int(round(float(drv.get("dmg_min", 0))))
        dmax = int(round(float(drv.get("dmg_max", 0))))
        hit = _fmt_num(round(float(drv.get("to_hit", 0)), 2))
        df = _fmt_num(round(float(drv.get("defense", 0)), 2))
        arm = _fmt_num(round(float(drv.get("armor", 0)), 2))
        spl = _fmt_num(round(float(drv.get("spell_power", 0)), 2))
        spd = _fmt_num(round(float(drv.get("speed", 0)), 2))
        return (
            f"Stats: {changes}. "
            f"Now: Dmg {dmin}-{dmax}, Hit {hit}, Def {df}, Arm {arm}, Spl {spl}, Spd {spd}."
        )

    def _finish_text(
        self, state: GameState, rules: RulesInterface | None, *, tail: str = "What next?"
    ) -> str:
        parts: list[str] = []
        if self._completed:
            summary = "; ".join(self._completed)
            if not summary.endswith((".", "!", "?")):
                summary += "."
            parts.append(summary)
        stat_txt = self._stat_summary(state, rules)
        if stat_txt:
            parts.append(stat_txt)
        if tail:
            parts.append(tail)
        return " ".join(parts)

    def act(self, state: GameState, rules: RulesInterface) -> int | str:
        """Take one step and return its energy cost, or return the closing words."""
        self._rules = rules
        kind = self.order.kind
        rdef = rules.define()
        player = state.player()

        if kind == "climb":
            return self._act_climb(state, rules, rdef)

        if kind == "loot":
            return self._act_loot(state, rules, rdef)

        if kind == "approach":
            return self._act_approach(state, rules, rdef)

        if kind == "quest":
            return self._act_quest(state, rules, rdef)

        if kind == "travel":
            return self._act_travel(state, rules, rdef)

        if kind == "talk":
            return self._act_talk(state, rules, rdef)

        if kind == "fight":
            return self._act_fight(state, rules, rdef)

        if kind == "spree":
            return self._act_spree(state, rules, rdef)

        if kind in _WALK_KINDS:
            return self._act_walk(state, rules, rdef)

        if kind == "outfit":
            steps = self._outfit_steps(state, rdef)
            self._queue = [*steps, *self._queue]
            self._is_sequence = bool(self._queue)
            self._finish_step("" if steps else "You already wear the best that you have")
            return 0

        if kind == "equip":
            iid = self.order.item_id or 0
            item = state.entities.get(iid)
            if item is None or iid not in player.inventory:
                return self._abort(state, rules, "That item is no longer in your pack. What next?")
            if iid in player.equipment.values():
                self._finish_step(f"{item.name} is already equipped")
                return 0
            res = equip(state, player.id, iid, rdef, rules=rules)
            if not res.ok:
                return self._abort(state, rules, f"Cannot equip {item.name}. {ASK}")
            self._had_stat_change = True
            self._finish_step(f"Equipped {item.name}")
            return res.cost

        if kind == "unequip":
            slot = self.order.slot
            if self.order.item_id is not None:
                found = next(
                    (s for s, eq in player.equipment.items() if eq == self.order.item_id), ""
                )
                slot = found or slot
            if not slot or slot not in player.equipment:
                return self._abort(state, rules, "Nothing is equipped in that slot. What next?")
            item = state.entities.get(player.equipment[slot])
            label = item.name if item is not None else SLOT_LABELS.get(slot, slot)
            res = unequip(state, player.id, slot, rules=rules)
            if not res.ok:
                return self._abort(state, rules, f"Cannot unequip {label}. {ASK}")
            self._had_stat_change = True
            self._finish_step(f"Unequipped {label}")
            return res.cost

        if kind == "drop":
            iid = self.order.item_id or 0
            item = state.entities.get(iid)
            if item is None or iid not in player.inventory:
                return self._abort(state, rules, "That item is no longer in your pack. What next?")
            was_equipped = iid in player.equipment.values()
            res = drop(state, player.id, iid, rules=rules)
            if not res.ok:
                return self._abort(state, rules, f"Cannot drop {item.name}. {ASK}")
            if was_equipped:
                self._had_stat_change = True
            self._finish_step(f"Dropped {item.name}")
            return res.cost

        if kind == "use":
            iid = self.order.item_id or 0
            item = state.entities.get(iid)
            if item is None or iid not in player.inventory:
                return self._abort(state, rules, "That item is no longer in your pack. What next?")
            name = item.name
            res = use_item(state, player.id, iid, rules)
            if not res.ok:
                msg = state.messages[-1].text if state.messages else f"Cannot use {name}."
                return self._abort(state, rules, f"{msg} {ASK}")
            self._finish_step(f"Used {name}")
            return res.cost

        if kind == "drink":
            ok = drink(state, rules)
            if not ok:
                msg = state.messages[-1].text if state.messages else "You cannot drink right now."
                return self._abort(state, rules, f"{msg} {ASK}")
            self._finish_step("Drank")
            return 100

        if kind == "wait":
            res = wait(state, player.id, rules)
            self._wait_left -= 1
            if self._wait_left <= 0:
                n = max(1, self.order.steps)
                self._finish_step(f"Waited {n} turn{'s' if n != 1 else ''}")
            return res.cost

        if kind == "sleep":
            if self._sleep_turns == 0:
                threats = self._hostiles(state)
                if threats:
                    return self._abort(
                        state, rules, f"You can't sleep with {threats[0].name} so close. {ASK}"
                    )
                if needs_levels(player)["sleep"] > _TOO_AWAKE:
                    return self._abort(state, rules, "You aren't tired. What next?")
                self._sleep_needs = needs_levels(player)
            return wait(state, player.id, rules).cost

        if kind == "descend":
            from udom.engine.level import provide_location_level

            res = descend_or_enter(state, player.id, rules, level_provider=provide_location_level)
            if not res.ok:
                msg = state.messages[-1].text if state.messages else "There is no way down here."
                return self._abort(state, rules, f"{msg} {ASK}")
            self._intentional_transition = True
            self._finish_step(f"Entered {state.current_level().name}")
            return res.cost

        if kind == "ascend":
            res = ascend_or_leave(state, player.id, rules)
            if not res.ok:
                msg = state.messages[-1].text if state.messages else "There is no way up here."
                return self._abort(state, rules, f"{msg} {ASK}")
            self._intentional_transition = True
            self._finish_step(f"Returned to {state.current_level().name}")
            return res.cost

        if kind == "attack":
            return self._act_attack(state, rules, rdef)

        if kind == "shoot":
            return self._act_shoot(state, rules, rdef)

        if kind == "ability":
            return self._act_ability(state, rules, rdef)

        if kind == "sell_many":
            return self._act_sell_many(state, rules, rdef)

        if kind in ("buy", "sell"):
            return self._act_trade(state, rules, rdef)

        if kind == "train_stat":
            ok, msg = spend_stat_point(state, self.order.stat_id, rdef)
            if not ok:
                return self._abort(state, rules, f"{msg} {ASK}")
            self._had_stat_change = True
            self._last_message = state.messages[-1] if state.messages else None
            self._finish_step(msg)
            return 0

        if kind == "train_skill":
            ok, msg = spend_skill_point(state, self.order.skill_id, rdef)
            if not ok:
                return self._abort(state, rules, f"{msg} {ASK}")
            self._had_stat_change = True
            self._last_message = state.messages[-1] if state.messages else None
            self._finish_step(msg)
            return 0

        if kind in ("sacrifice", "swear_patron", "convert_altar", "desecrate_altar"):
            if player.pos is None:
                return self._abort(state, rules, "You are not on the map. What next?")
            lid, ax, ay = player.pos
            level = state.current_level()
            if level.tile_at(ax, ay) != "altar":
                return self._abort(state, rules, "You must stand at an altar for that. What next?")
            shattered = is_altar_shattered(state.altar_overrides, lid, ax, ay)
            agod = (
                None
                if shattered
                else altar_god_for_pos(
                    state.pantheon, lid, ax, ay, overrides=state.altar_overrides
                )
            )
            agid = str(agod.get("id", "")) if agod is not None else ""
            if kind == "sacrifice":
                if shattered or not agid:
                    return self._abort(state, rules, "This altar is shattered. What next?")
                iid = self.order.item_id or 0
                item = state.entities.get(iid)
                sac_tpl = item.template_id if item is not None else ""
                name = item.name if item is not None else "item"
                ok, gain, msg = PietyTracker(rdef).sacrifice_item(state, agid, iid)
                if not ok:
                    return self._abort(state, rules, f"{msg} {ASK}")
                if sac_tpl:
                    from pathlib import Path

                    from udom.config import data_dir
                    from udom.gm.quests import on_altar_sacrificed
                    from udom.rules.client import STOCK_DIR

                    src_dir = Path(state.rules_dir) if state.rules_dir else STOCK_DIR
                    versions_root = data_dir() / "runs" / state.run_id / "rules"
                    on_altar_sacrificed(
                        state,
                        agid,
                        (lid, ax, ay),
                        sac_tpl,
                        rules,
                        source_rules_dir=src_dir,
                        versions_root=versions_root,
                    )
                self._had_stat_change = True
                self._last_message = state.messages[-1] if state.messages else None
                self._finish_step(f"Sacrificed {name} (+{gain} favor)")
                return 100
            if kind == "swear_patron":
                if shattered or not agid:
                    return self._abort(state, rules, "This altar is shattered. What next?")
                res_p = swear_patron(state, agid)
                if not res_p.ok:
                    return self._abort(state, rules, f"{res_p.message} {ASK}")
                self._had_stat_change = True
                self._last_message = state.messages[-1] if state.messages else None
                sworn = agod.get("name", agid) if agod else agid
                self._finish_step(f"Swore patron oath to {sworn}")
                return 100
            if kind == "convert_altar":
                res_c = convert_altar(
                    state,
                    self.order.god_id,
                    previous_god_id=None if shattered else agid,
                    altar_pos=(lid, ax, ay),
                )
                if not res_c.ok:
                    return self._abort(state, rules, f"{res_c.message} {ASK}")
                from udom.gm.quests import on_altar_consecrated

                on_altar_consecrated(state, self.order.god_id, (lid, ax, ay), rules)
                self._had_stat_change = True
                self._last_message = state.messages[-1] if state.messages else None
                self._finish_step(res_c.message)
                return 100
            if shattered or not agid:
                return self._abort(state, rules, "This altar is already shattered. What next?")
            res_d = desecrate_altar(state, agid, altar_pos=(lid, ax, ay))
            from udom.gm.quests import on_altar_desecrated

            on_altar_desecrated(state, (lid, ax, ay), rules)
            self._had_stat_change = True
            self._last_message = state.messages[-1] if state.messages else None
            self._finish_step(res_d.message)
            return 100

        return self._abort(state, rules, "I don't know how to do that. What next?")

    def _act_climb(
        self, state: GameState, rules: RulesInterface, rdef: dict[str, Any]
    ) -> int | str:
        """Take one step to the way up, or climb it. The way is planned anew on every floor."""
        if _standing_on_exit(state, down=False):
            res = ascend_or_leave(state, state.player_id, rules)
            if not res.ok:
                return self._abort(state, rules, f"{state.messages[-1].text} {ASK}")
            self._intentional_transition = True
            self._floors += 1
            self._steps = 0
            return res.cost
        if self.order.surface and state.current_level().kind != "dungeon":
            return "We are already out of the dungeon. What next?"
        exits = _known_exit_tiles(state, down=False)
        if not exits:
            return self._abort(state, rules, f"I haven't seen a way up here yet. {ASK}")
        self.order = replace(self.order, pos=_nearest(state, [(t, t) for t in exits], ""))
        return self._act_walk(state, rules, rdef)

    def _act_walk(
        self, state: GameState, rules: RulesInterface, rdef: dict[str, Any]
    ) -> int | str:
        route = self._plan(state, terrain_map(rdef))
        if isinstance(route, str):
            return self._abort(state, rules, route)
        player = state.player()
        if not route:
            if self.order.kind == "pickup":
                item = state.entities.get(self.order.entity_id or 0)
                name = _pile_name(item) if item is not None else ""
                res = pickup(state, player.id, self.order.entity_id)
                if not res.ok:
                    return self._abort(state, rules, "It is gone. What next?")
                self._finish_step(f"I picked up {name}.")
                if not self._queue and not self._is_sequence:
                    self.last = self._exploring
                return res.cost
            if self._queue or self._is_sequence:
                self._finish_step(f"Arrived ({self.order.label})", note=False)
                return 0
            self.last = self._exploring
            return "Here we are. What next?"
        target = state.entities.get(self.order.entity_id or 0)
        cost = self._step_to(state, rules, route[0])
        if isinstance(cost, str):
            return cost
        if target is not None and state.entities.get(target.id) is None:
            # Gold is taken by stepping on it.
            self._finish_step(f"We got the {target.name}.")
            if not self._queue and not self._is_sequence:
                self.last = self._exploring
        return cost

    def _act_quest(
        self, state: GameState, rules: RulesInterface, rdef: dict[str, Any]
    ) -> int | str:
        """Take one step to the goal of the current quest, or cross to the next level.

        Goals move and change, so the way is looked up anew every turn.
        """
        from udom.gm import quests

        quest = quests.current_quest(state)
        if self._quest_id is not None and (quest is None or quest["id"] != self._quest_id):
            old = next((q for q in state.quests if q["id"] == self._quest_id), None)
            if old is not None and old["status"] == "reached":
                return f"Here we are: {old['name']}."
            return "That quest has moved on. What next?"
        if quest is None:
            words = "We have no open quest. Ask people for work: stand next to them, press j."
            return self._abort(state, rules, words)
        self._quest_id = quest["id"]
        if self._steps >= _MAX_SEARCH_STEPS:
            return self._abort(state, rules, "That was a long walk. Shall we keep going?")
        lost = f"I don't know the way. {quests.next_step(state, quest)}"
        found = quests.goal_and_ways(state)
        if found is None:
            return self._abort(state, rules, lost)
        goal_pos, ways = found
        level, here, tdefs = state.current_level(), _player_tile(state), terrain_map(rdef)
        ends = None
        if level.id == goal_pos[0]:
            goal = ways[level.id]
            if not self._goal_leads_down(state, goal):
                who = state.entities.actor_at(level.id, *goal)
                if who is not None and who.id != state.player_id:
                    if _is_hostile(state.player(), who) and goal in level.visible:
                        words = f"{who.name} is in sight. What next?"
                        return self._abort(state, rules, words, "hostile_spotted")
                    beside = True
                else:
                    beside = level.tile_at(*goal) == LOCKED or (
                        level.is_remembered(*goal) and not _walkable(level, *goal, tdefs)
                    )
                ends = [goal]
                if beside:
                    ends = [(goal[0] + dx, goal[1] + dy) for dx, dy in DIRECTIONS.values()]
                if here in ends:
                    spot = (level.id, *here)
                    lying = [e.name for e in state.entities.items_on(level.id) if e.pos == spot]
                    if lying:
                        return f"Here we are. {', '.join(lying[:3])} here: press j to take it."
                    return f"Here we are. {quests.next_step(state, quest)}"
        return self._go_on(state, rules, rdef, ways, lost, ends)

    def _go_on(
        self,
        state: GameState,
        rules: RulesInterface,
        rdef: dict[str, Any],
        ways: dict[str, Tile],
        lost: str,
        ends: list[Tile] | None = None,
    ) -> int | str:
        """Take one step on ``ways``, which has a tile for each level on it, or change levels.

        With ``ends``, walk to one of these tiles of this level instead.
        """
        level, here, tdefs = state.current_level(), _player_tile(state), terrain_map(rdef)
        sides: dict[Tile, Tile] = {}
        if level.id in ways:
            goal = ways[level.id]
            ends = ends or [goal]
        elif level.kind == "overworld_chunk":
            goal, sides = self._over_the_edge(state, ways)
            ends = list(sides)
        else:
            outs = [e for e in level.exits if e.get("kind") in _UP_EXIT_KINDS]
            ends = [(int(e["pos"][0]), int(e["pos"][1])) for e in outs]
            goal = min(ends, key=lambda t: (chebyshev(here, t), t), default=here)
            if level.kind == "town" and ends:
                ends += _border(level)

        if not ends:
            return self._abort(state, rules, lost)
        if here not in ends:
            route = self._route_on(state, tdefs, goal, ends)
            if isinstance(route, str):
                return self._abort(state, rules, route)
            return self._step_to(state, rules, route[0])

        hero = state.player_id
        if sides:
            res = move_or_bump(
                state, hero, *sides[here], rules, edge_transition=handle_overworld_edge
            )
        elif level.id in ways:
            res = descend_or_enter(state, hero, rules, level_provider=provide_location_level)
        else:
            res = ascend_or_leave(state, hero, rules)
        if not res.ok:
            return self._abort(state, rules, f"The way is blocked. {ASK}")
        self._intentional_transition = True
        return res.cost

    def _act_travel(
        self, state: GameState, rules: RulesInterface, rdef: dict[str, Any]
    ) -> int | str:
        """Take one step to a known town or dungeon and enter it, or to the next map."""
        from udom.gm import quests

        if self._steps >= _MAX_SEARCH_STEPS:
            return self._abort(state, rules, "That was a long walk. Shall we keep going?")
        level, here = state.current_level(), _player_tile(state)
        if not self.order.names:
            step = DIRECTIONS[self.order.direction]
            if level.id != self._level_at_start:
                self._finish_step(f"Crossed to {level.name}")
                return 0
            edge = _border(level)
            ends = [t for t in edge if not level.in_bounds(t[0] + step[0], t[1] + step[1])]
            if here not in ends:
                goal = min(ends, key=lambda t: (chebyshev(here, t), t))
                route = self._route_on(state, terrain_map(rdef), goal, ends)
                if isinstance(route, str):
                    return self._abort(state, rules, route)
                return self._step_to(state, rules, route[0])
            res = move_or_bump(
                state, state.player_id, *step, rules, edge_transition=handle_overworld_edge
            )
            if not res.ok:
                return self._abort(state, rules, f"The way is blocked. {ASK}")
            self._intentional_transition = True
            return res.cost
        name = self.order.names[0]
        lost = f"I don't know the way to {name}. {ASK}"
        spot = quests.place_entrance(state, name)
        if spot is None:
            return self._abort(state, rules, lost)
        _, inside, goal_pos = spot
        if level.id == inside:
            self._finish_step(f"Entered {level.name}")
            return 0
        return self._go_on(state, rules, rdef, quests.ways_in(state, goal_pos), lost)

    def _act_talk(self, state: GameState, rules: RulesInterface, rdef: dict[str, Any]) -> int | str:
        """Walk up to a person and talk. This hands over finished quests, too."""
        from udom.gm.dialogue import Line, greeting, run_dialogue_turn, tell_chat

        person, tile = self._foe_and_tile(state)
        if person is None:
            return self._abort(state, rules, "They are gone. What next?")
        if tile not in state.current_level().visible:
            return self._abort(state, rules, f"I lost sight of {person.name}. What next?")
        cost = self._step_toward(state, rules, rdef, person)
        if cost != 0:
            return cost
        lines = greeting(state, person, rules)
        said = _TALK_LINES.get(self.order.about, "")
        if said:
            answer = run_dialogue_turn(state, f"e:{person.id}", person.name, said, rules)
            lines += [Line("hero", said), Line("npc", answer.reply)]
        tell_chat(state, person, lines)
        # What the person said is no reason to stop.
        self._last_message = state.messages[-1] if state.messages else None
        self._finish_step(f"Talked to {person.name}")
        return 100

    def _act_fight(
        self, state: GameState, rules: RulesInterface, rdef: dict[str, Any]
    ) -> int | str:
        """Strike, shoot or cast once. The order stays until the enemy is dead."""
        fight = self.order
        foe, tile = self._foe_and_tile(state)
        if foe is None:
            self._finish_step(f"{fight.label.removeprefix('fighting ')} is gone")
            return 0
        if tile not in state.current_level().visible:
            return self._abort(state, rules, f"I lost sight of {foe.name}. What next?")
        if self._steps >= _MAX_STEPS:
            return self._abort(state, rules, f"That is a long fight. {ASK}")
        blow = self._act_attack
        reach = 1
        if fight.ability_id:
            blow = self._act_ability
            known = (a for a in rdef.get("abilities", ()) if a["id"] == fight.ability_id)
            reach = max(1, int(next(known, {}).get("range", 1) or 1))
        elif fight.item_id is not None:
            blow = self._act_shoot
            arm = state.entities.get(fight.item_id)
            reach = int(arm.stats.get("range", 6)) if arm is not None else 1
        self._steps += 1
        if blow != self._act_attack and shot_problem(state, tile, reach, rdef):
            cost = self._step_toward(state, rules, rdef, foe)
            if cost != 0:
                return cost
        done = list(self._completed)
        outcome = blow(state, rules, rdef)
        if not isinstance(outcome, str):
            self._completed, self.order = done, fight
        return outcome

    def _act_spree(
        self, state: GameState, rules: RulesInterface, rdef: dict[str, Any]
    ) -> int | str:
        """Strike, shoot or chase the nearest enemy, until none is left around the hero."""
        level, here, hero = state.current_level(), _player_tile(state), state.player()
        seen = {e.id: (e.pos[1], e.pos[2]) for e in self._hostiles(state) if e.pos is not None}
        # Whoever fled is looked for where he was last seen, and then forgotten.
        fled = {
            i: tile
            for i, tile in self._prey.items()
            if i not in seen and state.entities.get(i) is not None and tile not in level.visible
        }
        self._prey = {**fled, **seen}
        self._prey_names.update({i: state.entities.require(i).name for i in seen})
        if self._prey and self._steps >= _MAX_SEARCH_STEPS:
            return self._abort(state, rules, f"That is a long fight. {ASK}")

        life = str(rdef.get("life_stat", "hp"))
        near = [i for i, tile in seen.items() if chebyshev(here, tile) <= 1]
        if near:
            foe = min(near, key=lambda i: (state.entities.require(i).stats.get(life, 0), i))
            x, y = seen[foe]
            self._steps += 1
            res = move_or_bump(state, hero.id, x - here[0], y - here[1], rules)
            if not res.ok:
                return self._abort(state, rules, f"Cannot attack {self._prey_names[foe]}. {ASK}")
            return res.cost
        arm = ranged_in_hand(state, rdef)
        if arm is not None and is_launcher(arm, rdef):
            reach = int(arm.stats.get("range", 6))
            aims = [t for t in seen.values() if not shot_problem(state, t, reach, rdef)]
            if aims:
                self._steps += 1
                aim = min(aims, key=lambda t: (chebyshev(here, t), t))
                res = throw_or_shoot(state, hero.id, arm.id, aim, rules)
                if not res.ok:
                    return self._abort(state, rules, f"Cannot shoot {arm.name}. {ASK}")
                return res.cost

        route = self._route_to_prey(state, rdef, seen)
        # Changing takes a turn. Whoever is two steps away would be here before the first shot.
        if not route or min(chebyshev(here, t) for t in seen.values()) > 2:
            cost = self._draw_launcher(state, rules, rdef, list(seen.values()))
            if cost:
                self._steps += 1
                return cost
        route = route or self._route_to_prey(state, rdef, fled)
        if route:
            return self._step_to(state, rules, route[0])
        slain = Counter(n for i, n in self._prey_names.items() if state.entities.get(i) is None)
        words = ""
        if slain:
            names = ", ".join(f"{n} x{k}" if k > 1 else n for n, k in slain.most_common())
            words = f"The killing spree is over. Slain: {names}"
        if seen:
            far = ", ".join(dict.fromkeys(self._prey_names[i] for i in seen))
            words += f"{'. ' if words else ''}I can't safely reach {far}"
        elif not words:
            words = "The enemies got away" if self._prey_names else "I see no enemies here"
        if not slain:
            return self._abort(state, rules, f"{words}. What next?")
        self._finish_step(words)
        return 0

    @staticmethod
    def _draw_launcher(
        state: GameState, rules: RulesInterface, rdef: dict[str, Any], prey: list[Tile]
    ) -> int:
        """Take up the other, loaded launcher if it can hit any of ``prey``. Return the cost."""
        hero = state.player()
        arm = weapon_to_swap_to(hero, state.entities, rdef, "ranged")
        if (
            arm is None
            or arm.id in hero.equipment.values()
            or not is_launcher(arm, rdef)
            or not total_matching_ammo(hero, arm, state.entities, rdef)
        ):
            return 0
        reach = int(arm.stats.get("range", 6))
        if all(shot_problem(state, tile, reach, rdef) for tile in prey):
            return 0
        res = swap_weapon(state, hero.id, rdef, rules=rules, to_slot="ranged")
        return res.cost if res.ok else 0

    @staticmethod
    def _route_to_prey(
        state: GameState, rdef: dict[str, Any], prey: dict[int, Tile]
    ) -> list[Tile] | None:
        """Return the shortest safe way next to any of ``prey``."""
        ends = {(x + dx, y + dy) for x, y in prey.values() for dx, dy in DIRECTIONS.values()}
        people = _actor_tiles(state)
        # Those standing in the way may move on, so ways past them come second.
        for blocked in (people, []) if ends else ():
            cost, prev = _paths(state, terrain_map(rdef), blocked)
            if known := [t for t in ends if t in cost]:
                return _route(prev, min(known, key=lambda t: (cost[t], t)))
        return None

    def _fight_news(self, state: GameState, rules_def: dict[str, Any]) -> str:
        """Return what ends a fight early: low life, another enemy, or a harmful status."""
        hero = state.player()
        stat = str(rules_def.get("life_stat", "hp"))
        life = float(hero.stats.get(stat, 0))
        top = float(hero.stats.get(f"{stat}_max", life))
        if life < self._life and life * 100 < top * self.order.stop_below:
            self._news_kind = "took_damage"
            return f"We are hurt ({int(life)}/{int(top)}). {ASK}"
        fresh = [e.name for e in self._hostiles(state) if e.id not in self._dangers]
        if fresh:
            self._news_kind = "hostile_spotted"
            return f"Danger! {', '.join(fresh[:3])}. {ASK}"
        self._news_kind = "event"
        return self._new_harm(state, rules_def)

    @staticmethod
    def _goal_leads_down(state: GameState, goal: Tile) -> bool:
        """Whether the goal is a way to a deeper place, and not a thing that lies on it."""
        level = state.current_level()
        ex = level.exit_at(*goal)
        down = level.tile_at(*goal) in _DOWN_TERRAIN or (
            ex is not None and ex.get("kind") in _DOWN_EXIT_KINDS
        )
        spot = (level.id, *goal)
        return down and all(e.pos != spot for e in state.entities.items_on(level.id))

    @staticmethod
    def _over_the_edge(state: GameState, ways: dict[str, Tile]) -> tuple[Tile, dict[Tile, Tile]]:
        """Return the goal in this map's coordinates, and the border tiles that face it.

        Each border tile comes with the step that leaves the map there.
        """
        level = state.current_level()
        sides: dict[Tile, Tile] = {}
        for level_id, (x, y) in ways.items():
            there = state.levels[level_id]
            if there.chunk_coord is None or level.chunk_coord is None:
                continue
            east = there.chunk_coord[0] - level.chunk_coord[0]
            south = there.chunk_coord[1] - level.chunk_coord[1]
            for tile in _border(level):
                if east and tile[0] == (level.width - 1 if east > 0 else 0):
                    sides[tile] = (1 if east > 0 else -1, 0)
                elif south and tile[1] == (level.height - 1 if south > 0 else 0):
                    sides[tile] = (0, 1 if south > 0 else -1)
            return (x + east * level.width, y + south * level.height), sides
        return _player_tile(state), sides

    def _route_on(
        self, state: GameState, tdefs: dict[str, dict[str, Any]], goal: Tile, ends: list[Tile]
    ) -> list[Tile] | str:
        """Return the way to one of ``ends``, or else into the dark towards ``goal``."""
        people = _actor_tiles(state)
        for blocked in (people, []) if people else ([],):
            cost, prev = _paths(state, tdefs, blocked)
            near = [(cost[t] + 200 * chebyshev(t, goal), t) for t in ends if t in cost]
            if near:
                return _route(prev, min(near)[1])
        return self._route_into_dark(state, tdefs, goal)

    def _step_to(self, state: GameState, rules: RulesInterface, nxt: Tile) -> int | str:
        """Step onto the neighboring tile ``nxt``, or wait for whoever stands there."""
        player = state.player()
        blocker = state.entities.actor_at(state.current_level_id, *nxt)
        if blocker is not None:
            if _is_hostile(player, blocker):
                return self._abort(state, rules, f"{blocker.name} blocks our way. {ASK}")
            return self._wait(state, rules)
        self._steps += 1
        self._blocked_turns = 0
        x, y = _player_tile(state)
        res = move_or_bump(state, player.id, nxt[0] - x, nxt[1] - y, rules)
        if not res.ok:
            return self._abort(state, rules, "The way is blocked. " + ASK)
        return res.cost

    def _act_loot(
        self, state: GameState, rules: RulesInterface, rdef: dict[str, Any]
    ) -> int | str:
        """Walk to the nearest wanted thing and take it, until none is left.

        With ``explore``, then look for more in the nearest dark place.
        """
        order, level = self.order, state.current_level()
        if not order.items:
            known = _floor_items(state, remembered=self._whole_floor)
            self._wanted.update(e.id for e in known if _fits(e, order.names))
        left = [e for e in state.entities.items_on(level.id) if e.id in self._wanted]
        route = self._route_to_loot(state, rdef, left)
        if route is None and order.explore:
            route = self._route_to_dark(state, terrain_map(rdef))
        if route is None:
            return self._finish_loot(state, rules, left)
        if self._steps >= (_MAX_SEARCH_STEPS if order.explore else _MAX_STEPS):
            return self._abort(state, rules, "That was a long walk. Shall we keep going?")

        here = _player_tile(state)
        tile = route[0] if route else here
        boxes = [e for e in state.entities.at(level.id, *tile, kind="item") if is_container(e)]
        cost: int | str
        if route:
            cost = self._step_to(state, rules, tile)
        else:
            mine = [e for e in left if e.pos is not None and e.pos[1:] == here]
            item = next((e for e in mine if not _taken_by_stepping(e)), None)
            if item is None:
                take_from_floor(state, rdef)
                cost = 100
            else:
                name = _pile_name(item)
                res = pickup(state, state.player_id, item.id, rules_def=rdef)
                if not res.ok:
                    return self._abort(state, rules, f"I can't pick up {name}. {ASK}")
                self._gained.append(name)
                cost = res.cost
        opened = [box for box in boxes if state.entities.get(box.id) is None]
        if opened:
            self._opened += [box.name for box in opened]
            if any(box.id in self._wanted for box in opened):
                self._wanted.update(e.id for e in state.entities.at(level.id, *tile, kind="item"))
            # The message on what was inside is no reason to stop.
            self._last_message = state.messages[-1]
        return cost

    @staticmethod
    def _route_to_loot(
        state: GameState, rdef: dict[str, Any], things: list[Entity]
    ) -> list[Tile] | None:
        """Return the shortest safe way to any of ``things``; empty if one lies right here."""
        if not things:
            return None
        tdefs = terrain_map(rdef)
        tiles = {(e.pos[1], e.pos[2]) for e in things if e.pos is not None}
        people = _actor_tiles(state)
        # Those standing in the way may move on, so ways past them come second.
        for blocked in (people, []) if people else ([],):
            cost, prev = _paths(state, tdefs, blocked)
            ends = [t for t in tiles if t in cost]
            if ends:
                return _route(prev, min(ends, key=lambda t: (cost[t], t)))
        return None

    def _route_to_dark(
        self, state: GameState, tdefs: dict[str, dict[str, Any]], direction: str = ""
    ) -> list[Tile] | None:
        """Return the shortest safe way to an unexplored place."""
        people = _actor_tiles(state)
        for blocked in (people, []) if people else ([],):
            cost, prev = _paths(state, tdefs, blocked)
            goal = _frontier(state, cost, direction, self._origin)
            if goal is not None:
                return _route(prev, goal)
        return None

    def _route_into_dark(
        self, state: GameState, tdefs: dict[str, dict[str, Any]], goal: Tile
    ) -> list[Tile] | str:
        """Return the way to the edge of the known map that best leads to ``goal``.

        Places much farther from it than the start don't count, so that a spot inside solid
        rock doesn't send the hero around the whole floor. The goal of a quest does exist, so
        for it every place counts.
        """
        level, here = state.current_level(), _player_tile(state)
        limit = chebyshev(self._origin, goal) + _DETOUR
        people = _actor_tiles(state)
        for blocked in (people, []) if people else ([],):
            cost, prev = _paths(state, tdefs, blocked)
            edges = [
                (spent + 200 * chebyshev(tile, goal), tile)
                for tile, spent in cost.items()
                if tile != here
                and (self.order.kind in _CROSSING_KINDS or chebyshev(tile, goal) <= limit)
                and _borders_dark(level, tile)
            ]
            if edges:
                return _route(prev, min(edges)[1])
        return "I find no way there. " + ASK

    def _finish_loot(
        self, state: GameState, rules: RulesInterface, left: list[Entity]
    ) -> int | str:
        """Say what was taken and what is out of reach."""
        self._sweep = None
        names = " or ".join(self.order.names)
        far = ", ".join(list(dict.fromkeys(e.name for e in left))[:6])
        took = self._note_loot(state, rules.define())
        if far:
            words = f"I can't safely reach {far}"
        elif not took:
            words = f"I see no {names} to pick up" if names else "I see nothing to pick up"
        else:
            words = ""
        if self.order.explore:
            words += f"{'. ' if words else ''}I see no more dark places we can reach"
            self._exploring = None
        if not self._queue and not self._is_sequence:
            self.last = self._exploring
            if not took:
                if not (far or self.order.explore) and self._route_to_dark(
                    state, terrain_map(rules.define())
                ):
                    words += '. Say "loot and explore" to search the dark places too'
                return self._abort(state, rules, f"{words}. What next?")
        self._finish_step(words, note=bool(words))
        return 0

    def _note_loot(self, state: GameState, rdef: dict[str, Any]) -> bool:
        """Add what the sweep took so far to the closing words."""
        if self.order.kind != "loot":
            return False
        purse = int(state.player().stats.get("gold", 0))
        gains = list(self._gained)
        if purse > self._purse:
            gains.append(f"{purse - self._purse} {stat_name(rdef, 'gold').lower()}")
        if self._opened:
            self._completed.append(f"Opened {', '.join(self._opened)}")
        if gains:
            self._completed.append(f"Picked up {', '.join(gains)}")
        took = bool(gains or self._opened)
        self._gained, self._opened, self._purse = [], [], purse
        return took

    def _step_toward(
        self, state: GameState, rules: RulesInterface, rdef: dict[str, Any], target: Entity
    ) -> int | str:
        """Walk one step toward ``target`` until adjacent; returns 0 if already adjacent."""
        here = _player_tile(state)
        assert target.pos is not None
        goal = (target.pos[1], target.pos[2])
        if chebyshev(here, goal) <= 1:
            return 0
        tdefs = terrain_map(rdef)
        people = _actor_tiles(state)
        cost, prev = _paths(state, tdefs, people)
        route = self._route_to(goal, True, cost, prev)
        if route is None and people:
            route = self._route_to(goal, True, *_paths(state, tdefs, ()))
        if route is None:
            return self._abort(state, rules, f"I see no safe way to {target.name}. {ASK}")
        nxt = route[0]
        blocker = state.entities.actor_at(state.current_level_id, *nxt)
        if blocker is not None:
            if _is_hostile(state.player(), blocker) and blocker.id != target.id:
                return self._abort(state, rules, f"{blocker.name} blocks our way. {ASK}")
            return self._wait(state, rules)
        self._steps += 1
        self._blocked_turns = 0
        res = move_or_bump(state, state.player_id, nxt[0] - here[0], nxt[1] - here[1], rules)
        return res.cost if res.ok else self._abort(state, rules, "The way is blocked. " + ASK)

    def _act_attack(
        self, state: GameState, rules: RulesInterface, rdef: dict[str, Any]
    ) -> int | str:
        foe = state.entities.get(self.order.entity_id or 0)
        if foe is None or foe.pos is None or foe.pos[0] != state.current_level_id:
            return self._abort(state, rules, "The target is gone. What next?")
        if (foe.pos[1], foe.pos[2]) not in state.current_level().visible:
            return self._abort(state, rules, f"I lost sight of {foe.name}. What next?")
        step_res = self._step_toward(state, rules, rdef, foe)
        if step_res != 0:
            return step_res
        px, py = _player_tile(state)
        res = move_or_bump(state, state.player_id, foe.pos[1] - px, foe.pos[2] - py, rules)
        if not res.ok:
            return self._abort(state, rules, f"Cannot attack {foe.name}. {ASK}")
        if res.reason == DREW_WEAPON:
            return res.cost
        self._finish_step(f"Attacked {foe.name}")
        return res.cost

    def _act_approach(
        self, state: GameState, rules: RulesInterface, rdef: dict[str, Any]
    ) -> int | str:
        foe, tile = self._foe_and_tile(state)
        if foe is None:
            return self._abort(state, rules, "The target is gone. What next?")
        if tile not in state.current_level().visible:
            return self._abort(state, rules, f"I lost sight of {foe.name}. What next?")
        if self._steps >= _MAX_STEPS:
            return self._abort(state, rules, "That was a long walk. Shall we keep going?")
        near = chebyshev(_player_tile(state), tile) <= 1
        if near or (self.order.reach > 1 and not shot_problem(state, tile, self.order.reach, rdef)):
            self._finish_step(f"Reached {foe.name}")
            return 0
        return self._step_toward(state, rules, rdef, foe)

    def _foe_and_tile(self, state: GameState) -> tuple[Entity | None, Tile]:
        foe = state.entities.get(self.order.entity_id or 0)
        if foe is None or foe.pos is None or foe.pos[0] != state.current_level_id:
            return None, (0, 0)
        return foe, (foe.pos[1], foe.pos[2])

    def _act_shoot(
        self, state: GameState, rules: RulesInterface, rdef: dict[str, Any]
    ) -> int | str:
        player = state.player()
        iid = self.order.item_id or 0
        item = state.entities.get(iid)
        if item is None or iid not in player.inventory:
            return self._abort(
                state, rules, "That weapon/ammo is no longer in your pack. What next?"
            )
        tpos = self._resolve_target_pos(state)
        if tpos is None:
            return self._abort(state, rules, "Target is gone or out of sight. What next?")
        tdefs = terrain_map(rdef)
        level = state.current_level()
        origin = _player_tile(state)
        max_range = int(item.stats.get("range", 6))
        if chebyshev(origin, tpos) > max_range:
            return self._abort(state, rules, f"Out of range ({max_range}). {ASK}")
        if not has_line_of_sight(level, origin, tpos, tdefs):
            return self._abort(state, rules, f"No clear line of sight. {ASK}")
        if (
            is_launcher(item, rdef)
            and find_matching_ammo(player, item, state.entities, rdef) is None
        ):
            lbl = ammo_type_label(item_ammo_type(item, rdef), rdef) or "ammo"
            return self._abort(state, rules, f"Out of {lbl} for your {item.name}. {ASK}")
        if is_launcher(item, rdef) and player.equipment.get("ranged") != iid:
            # Taking the weapon in hand is a turn of its own. The shot follows in the next one.
            res = equip(state, player.id, iid, rdef, rules=rules)
            if not res.ok:
                return self._abort(state, rules, f"Cannot equip {item.name}. {ASK}")
            return res.cost
        res = throw_or_shoot(state, player.id, iid, tpos, rules)
        if not res.ok:
            msg = state.messages[-1].text if state.messages else f"Cannot shoot {item.name}."
            return self._abort(state, rules, f"{msg} {ASK}")
        self._finish_step(f"Shot {item.name}")
        return res.cost

    def _act_ability(
        self, state: GameState, rules: RulesInterface, rdef: dict[str, Any]
    ) -> int | str:
        ab_id = self.order.ability_id
        ab = next((a for a in rdef.get("abilities", ()) if a.get("id") == ab_id), None)
        if ab is None:
            return self._abort(state, rules, "Unknown ability. What next?")
        targeting = str(ab.get("targeting", "self"))
        tpos: Tile | None = None
        if targeting != "self":
            tpos = self._resolve_target_pos(state)
            if tpos is None:
                return self._abort(state, rules, "Target is gone or out of sight. What next?")
        res = use_ability(state, state.player_id, ab_id, tpos, rules)
        if not res.ok:
            fallback = f"Cannot use {ab.get('name', ab_id)}."
            msg = state.messages[-1].text if state.messages else fallback
            return self._abort(state, rules, f"{msg} {ASK}")
        self._finish_step(f"Used {ab.get('name', ab_id)}")
        return res.cost

    def _act_trade(
        self, state: GameState, rules: RulesInterface, rdef: dict[str, Any]
    ) -> int | str:
        merch = state.entities.get(self.order.entity_id or 0)
        if merch is None or merch.pos is None or merch.pos[0] != state.current_level_id:
            return self._abort(state, rules, "The merchant is gone. What next?")
        if not is_merchant(merch):
            return self._abort(state, rules, f"{merch.name} does not trade. What next?")
        step_res = self._step_toward(state, rules, rdef, merch)
        if step_res != 0:
            return step_res
        iid = self.order.item_id or 0
        if self.order.kind == "buy":
            if iid not in merch.inventory:
                return self._abort(state, rules, "That item is no longer for sale. What next?")
            msg = trade_buy(state, merch, iid, rules)
            if iid not in state.player().inventory:
                return self._abort(state, rules, f"{msg} {ASK}")
            self._finish_step(msg.rstrip("."))
            return 0
        if iid not in state.player().inventory:
            return self._abort(state, rules, "You don't have that item anymore. What next?")
        msg = trade_sell(state, merch, iid, rules)
        if iid in state.player().inventory:
            return self._abort(state, rules, f"{msg} {ASK}")
        self._finish_step(msg.rstrip("."))
        return 0

    def _act_sell_many(
        self, state: GameState, rules: RulesInterface, rdef: dict[str, Any]
    ) -> int | str:
        """Walk to the merchant and sell all chosen items at once."""
        merch = state.entities.get(self.order.entity_id or 0)
        if merch is None or merch.pos is None or merch.pos[0] != state.current_level_id:
            return self._abort(state, rules, "I see no merchant here. What next?")
        step_res = self._step_toward(state, rules, rdef, merch)
        if step_res != 0:
            return step_res
        player = state.player()
        purse = int(player.stats.get("gold", 0))
        sold = 0
        refused: list[str] = []
        for iid in self.order.items:
            item = state.entities.get(iid)
            if item is None or iid not in player.inventory:
                continue
            trade_sell(state, merch, iid, rules)
            if iid in player.inventory:
                refused.append(item.name)
            else:
                sold += 1
        self.last = None
        gained = int(player.stats.get("gold", 0)) - purse
        money = stat_name(rdef, "gold").lower()
        text = (
            f"Sold {sold} item{'s' if sold != 1 else ''} to {merch.name} for {gained} {money}."
            if sold
            else "Nothing sold."
        )
        if refused:
            text += f" Not wanted: {', '.join(dict.fromkeys(refused))}."
        unique = [e.name for iid in self.order.kept if (e := state.entities.get(iid)) is not None]
        if unique:
            text += f" Kept, one of a kind: {', '.join(unique)}. Name it to sell it."
        self._finish_step(text)
        return 0

    def _resolve_target_pos(self, state: GameState) -> Tile | None:
        if self.order.entity_id is not None:
            ent = state.entities.get(self.order.entity_id)
            if ent is None or ent.pos is None or ent.pos[0] != state.current_level_id:
                return None
            pos = (ent.pos[1], ent.pos[2])
            return pos if pos in state.current_level().visible else None
        return self.order.pos

    def notice(self, state: GameState, rules_def: dict[str, Any]) -> str:
        """Return what the player must hear about after this turn, or an empty string."""
        if self.order.kind == "sleep":
            return self._notice_sleep(state, rules_def)

        moved = state.current_level_id != self._level_id
        if moved and self._intentional_transition and self.order.kind == "climb":
            return self._notice_floor(state, rules_def)
        if moved and self._intentional_transition and self.order.kind in _CROSSING_KINDS:
            self._intentional_transition = moved = False
            self._level_id = state.current_level_id
            self._steps = 0
            if self._level_id in self._crossed:
                words = f"We were in {state.current_level().name} before. {ASK}"
                self._remember(state, rules_def)
                return self._abort(state, self._rules, words)
            self._crossed.add(self._level_id)
        if self._intentional_transition:
            self._intentional_transition = False
            self._level_id = state.current_level_id
            found = ""
        else:
            found = "" if moved else self._news(state, rules_def)
            if self.order.kind == "fight":
                found = self._fight_news(state, rules_def)
            if self.order.bold:
                found = self._low_life(state, rules_def) if found else ""
                if not found and self.order.kind in _CROSSING_KINDS | {"loot"}:
                    found = self._needs_care(state, rules_def)
        self._remember(state, rules_def)
        if moved:
            reason = f"We are in {state.current_level().name} now. {ASK}"
            return self._abort(state, self._rules, reason, "new_place")

        if found:
            if self._queue:
                # An unfinished walk is still needed to reach what comes next.
                walk = [self.order] if self.order.kind in ("go", "loot") else []
                queue = (*walk, *self._queue)
                self.last = Order("sequence", f"{len(queue)} actions", queue=queue)
            return self._abort(state, self._rules, found, self._news_kind)

        if self.order.kind == "done":
            if self._queue:
                self.order = self._queue.pop(0)
                self._prepare_step(state)
                if self.order.kind == "explore":
                    self._exploring = self.order
                if self.order.kind == "attack" and self.order.entity_id is not None:
                    self._adjacent.add(self.order.entity_id)
                self._remember(state, rules_def)
                return ""
            if not self._is_sequence and self.order.kind == "done" and not self._had_stat_change:
                if self.order.label.startswith(("I picked up ", "We got the ")):
                    return f"{self.order.label} What next?"
            return self._finish_text(state, self._rules)

        return ""

    def _notice_floor(self, state: GameState, rules_def: dict[str, Any]) -> str:
        """Decide after a climb whether to go on to the next floor."""
        self._intentional_transition = False
        self._level_id = state.current_level_id
        level = state.current_level()
        self._met.update(e.id for e in _visible(state, "actor"))
        self._remember(state, rules_def)
        floors = f"Climbed {self._floors} floor{'s' if self._floors != 1 else ''}."
        if not self.order.surface or level.kind != "dungeon":
            self.last = None
            return f"{floors} We are in {level.name} now. {ASK}"
        foes = self._hostiles(state)
        if foes and not self.order.bold:
            self._why = "hostile_spotted"
            return f"{floors} Danger! {foes[0].name} is here in {level.name}. {ASK}"
        return ""

    def _low_life(self, state: GameState, rules_def: dict[str, Any]) -> str:
        stat = str(rules_def.get("life_stat", "hp"))
        stats = state.player().stats
        life = float(stats.get(stat, 0))
        top = float(stats.get(f"{stat}_max", life))
        if life >= self._life or life * 3 > top:
            return ""
        return f"We are badly hurt ({int(life)}/{int(top)}). {ASK}"

    def _needs_care(self, state: GameState, rules_def: dict[str, Any]) -> str:
        """Return what a round that ignores enemies must stop for, besides low life."""
        hero = state.player()
        stat = str(rules_def.get("life_stat", "hp"))
        life = float(hero.stats.get(stat, 0))
        top = float(hero.stats.get(f"{stat}_max", life))
        if (self._life - life) * 4 >= top > 0:
            return f"That was a heavy blow ({int(life)}/{int(top)}). {ASK}"
        for need in NEEDS:
            tier = need_tier(needs_levels(hero)[need.id])
            if tier > self._need_tiers.get(need.id, 0):
                return f"{(need.low, need.critical, need.empty)[tier - 1]} {ASK}"
        return self._new_harm(state, rules_def)

    def _new_harm(self, state: GameState, rules_def: dict[str, Any]) -> str:
        gained = set(state.player().statuses) - self._statuses
        bad = [
            str(s["name"])
            for s in rules_def.get("statuses", ())
            if s["id"] in gained and "harmful" in s.get("tags", ())
        ]
        return f"Something changed: {', '.join(bad)}. {ASK}" if bad else ""

    def _notice_sleep(self, state: GameState, rules_def: dict[str, Any]) -> str:
        self._sleep_turns += 1
        player = state.player()
        life = str(rules_def.get("life_stat", "hp"))
        cur_hp = float(player.stats.get(life, 0.0))
        if cur_hp < self._life:
            self._remember(state, rules_def)
            return self._abort(
                state,
                self._rules,
                f"Pain wakes you after {self._sleep_turns} turns. {ASK}",
            )
        threats = self._hostiles(state)
        if threats:
            self._remember(state, rules_def)
            return self._abort(
                state,
                self._rules,
                f"You wake with a start: {threats[0].name} after {self._sleep_turns} turns. {ASK}",
            )
        now = needs_levels(player)
        if any(now[k] <= CRITICAL < self._sleep_needs.get(k, FULL) for k in ("food", "water")):
            self._remember(state, rules_def)
            return self._abort(
                state,
                self._rules,
                f"Hunger or thirst wakes you after {self._sleep_turns} turns. {ASK}",
            )
        if state.turn % _SLEEP_HEAL_EVERY == 0:
            heal = {"op": "heal", "target": player.id, "amount": 1.0, "stat": life}
            apply_ops(state, [heal], rules_def)
        self._remember(state, rules_def)
        if now["sleep"] >= FULL:
            label = f"Woke up rested after {self._sleep_turns} turns (sleep {now['sleep']:.0f})"
            self._finish_step(label)
            if self._queue:
                self.order = self._queue.pop(0)
                self._prepare_step(state)
                self._remember(state, rules_def)
                return ""
            return self._finish_text(state, self._rules)
        return ""

    # Planning

    def _plan(self, state: GameState, tdefs: dict[str, dict[str, Any]]) -> list[Tile] | str:
        """Return the tiles still to walk (empty on arrival), or why it can't go on."""
        order = self.order
        level = state.current_level()
        here = _player_tile(state)
        if self._steps >= _MAX_STEPS:
            return "That was a long walk. Shall we keep going?"
        if order.kind == "explore":
            route = self._route_to_dark(state, tdefs, order.direction)
            if route is not None:
                return route
            where = f" to the {_DIRECTION_NAMES[order.direction]}" if order.direction else ""
            self.last = self._exploring = None
            return f"I see no more dark places we can reach{where}. What next?"

        people = _actor_tiles(state)
        cost, prev = _paths(state, tdefs, people)
        goal = order.pos
        beside = False
        if order.entity_id is not None:
            entity = state.entities.get(order.entity_id)
            if entity is None or entity.pos is None or entity.pos[0] != level.id:
                return "It is gone. What next?"
            goal = (entity.pos[1], entity.pos[2])
            if entity.kind == "actor":
                if goal not in level.visible:
                    return f"I lost sight of {entity.name}. What next?"
                beside = True
        assert goal is not None
        beside = beside or not _walkable(level, *goal, tdefs)
        if here == goal or (beside and order.kind == "go" and chebyshev(here, goal) <= 1):
            return []
        if beside and order.kind == "pickup":
            return "I can't reach it safely. " + ASK
        if order.direct and order.pos is not None and not level.is_remembered(*goal):
            return self._route_into_dark(state, tdefs, goal)
        route = self._route_to(goal, beside, cost, prev)
        if route is None and people:
            # Someone stands in the way. They may move on.
            route = self._route_to(goal, beside, *_paths(state, tdefs, ()))
        if route is None and order.direct and order.pos is not None:
            return self._route_into_dark(state, tdefs, goal)
        return route if route is not None else "I see no safe way there. " + ASK

    @staticmethod
    def _route_to(
        goal: Tile, beside: bool, cost: dict[Tile, int], prev: dict[Tile, Tile]
    ) -> list[Tile] | None:
        ends = [goal]
        if beside:
            ends = [(goal[0] + dx, goal[1] + dy) for dx, dy in DIRECTIONS.values()]
        ends = [tile for tile in ends if tile in cost]
        return _route(prev, min(ends, key=lambda t: (cost[t], t))) if ends else None

    def _wait(self, state: GameState, rules: RulesInterface) -> int | str:
        self._blocked_turns += 1
        if self._blocked_turns > _MAX_BLOCKED_TURNS:
            return self._abort(state, rules, "Someone is standing in our way. " + ASK)
        return wait(state, state.player_id, rules).cost

    # Watching

    @staticmethod
    def _hostiles(state: GameState) -> list[Entity]:
        player = state.player()
        return [e for e in _visible(state, "actor") if _is_hostile(player, e)]

    def _remember(self, state: GameState, rules_def: dict[str, Any]) -> None:
        player = state.player()
        here = _player_tile(state)
        self._dangers.update(e.id for e in self._hostiles(state))
        self._adjacent = {
            e.id
            for e in self._hostiles(state)
            if e.pos is not None and chebyshev(here, (e.pos[1], e.pos[2])) <= 1
        }
        self._life = float(player.stats.get(str(rules_def.get("life_stat", "hp")), 0))
        self._statuses = set(player.statuses)
        self._need_tiers = {k: need_tier(v) for k, v in needs_levels(player).items()}
        self._last_message = state.messages[-1] if state.messages else None
        self._memory = set(state.current_level().memory)

    def _news(self, state: GameState, rules_def: dict[str, Any]) -> str:
        self._news_kind = "found_something"
        player = state.player()
        here = _player_tile(state)
        level = state.current_level()

        def _where(tile: Tile) -> str:
            steps = chebyshev(here, tile)
            if steps == 0:
                return "right here"
            way = _DIRECTION_NAMES[bearing(tile[0] - here[0], tile[1] - here[1])]
            return f"{steps} step{'s' if steps > 1 else ''} to the {way}"

        def _name(ent: Entity) -> str:
            assert ent.pos is not None
            return f"{ent.name}, {_where((ent.pos[1], ent.pos[2]))}"

        life_stat = str(rules_def.get("life_stat", "hp"))
        life = float(player.stats.get(life_stat, 0))
        hurt = life < self._life
        hostiles = self._hostiles(state)
        close = [
            e
            for e in hostiles
            if e.id not in self._adjacent
            and not (self.order.kind == "approach" and e.id == self.order.entity_id)
            and e.pos is not None
            and chebyshev(here, (e.pos[1], e.pos[2])) <= 1
        ]
        fresh = [e for e in hostiles if e.id not in self._dangers]
        dangers = list({e.id: e for e in (*fresh, *close)}.values())
        if hurt or dangers:
            self._news_kind = "took_damage" if hurt else "hostile_spotted"
            parts = []
            if hurt:
                top = float(player.stats.get(f"{life_stat}_max", life))
                parts.append(f"We are hurt ({int(life)}/{int(top)}).")
                dangers = dangers or [
                    e
                    for e in hostiles
                    if e.pos is not None and chebyshev(here, (e.pos[1], e.pos[2])) <= 1
                ]
            if dangers:
                parts.append(f"Danger! {'; '.join(_name(e) for e in dangers[:3])}.")
            return " ".join([*parts, ASK])

        # The log is trimmed at its start, so look back from its end.
        for message in reversed(state.messages):
            if message is self._last_message:
                break
            if message.is_story and message.importance != "normal":
                self._news_kind = "event"
                return f"{message.text} {ASK}"
        gained = set(player.statuses) - self._statuses
        if gained:
            names = {str(s["id"]): str(s["name"]) for s in rules_def.get("statuses", ())}
            changes = ", ".join(names.get(s, s) for s in sorted(gained))
            self._news_kind = "event"
            return f"Something changed: {changes}. {ASK}"
        if self.order.kind == "loot" or self.order.direct:
            return ""  # Finds are what a sweep is for.

        new_tiles = {(i % level.width, i // level.width) for i in level.memory - self._memory}
        items = [
            e
            for e in _visible(state, "item")
            if e.pos is not None
            and (e.pos[1], e.pos[2]) in new_tiles
            and e.id != self.order.entity_id
        ]
        finds = [
            f"{format_item_label(e, rules_def=rules_def)}, {_where((e.pos[1], e.pos[2]))}"
            for e in items
            if e.pos is not None
        ]
        marks = _landmarks(state, terrain_map(rules_def))
        finds += [
            f"{name[:1].upper()}{name[1:]}, {_where(tile)}"
            for tile, name in marks.items()
            if tile in new_tiles
        ]
        for ent in _visible(state, "actor"):
            if ent.id not in self._met:
                self._met.add(ent.id)
                finds.append(_name(ent))
        if not finds:
            return ""
        ask = "Shall I pick it up, or keep going?" if items and len(finds) == 1 else ASK
        return f"I see something: {'; '.join(finds[:4])}. {ask}"


def without_question(words: str) -> str:
    """Return the closing words of a run without what they ask the player."""
    for question in _QUESTIONS:
        words = words.removesuffix(question).strip()
    return words


def log_words(state: GameState, words: str) -> None:
    """Put the closing words of a run in the log, unless it says the same already."""
    words = without_question(words)
    if words and all(m.text != words for m in state.messages[-3:]):
        state.add_message(words)


#: Runs an order to its end, drawing frames with the given function, and returns the GM's words.
WalkFn = Callable[[Order, Callable[[str], None]], str]


def run_facts(report: dict[str, Any], life_name: str) -> str:
    """Return the turns and life a run took in a few words, or nothing for a short one."""
    facts = [f"{report['turns']} turns"] if report.get("turns", 0) > 1 else []
    if report.get("hp_delta", 0) < 0:
        facts.append(f"{life_name} {report['hp_delta']}")
    return ", ".join(facts)
