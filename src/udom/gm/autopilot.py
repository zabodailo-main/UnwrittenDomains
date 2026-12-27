"""Lets the Game Master walk the hero when the player asks for it in the GM chat.

The autopilot plans only over tiles the hero has seen, never attacks and never steps into
hazards. It stops and asks as soon as something dangerous or important turns up.
"""

from __future__ import annotations

import heapq
import math
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from udom.engine.actions import _is_hostile, move_or_bump, pickup, terrain_map, wait
from udom.engine.entities import Entity
from udom.engine.items import format_item_label
from udom.engine.level import Level
from udom.rules.api import chebyshev
from udom.rules.client import RulesInterface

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
_MAX_STEPS = 300
_MAX_BLOCKED_TURNS = 5
_ASK = "What do we do?"

AUTOPILOT_INSTRUCTION = (
    "You can walk the hero for the player. When the player asks to go somewhere, fetch an item, "
    "or explore, set `autopilot`: `action` is `pickup`, `go`, or `explore`. For `pickup` and `go` "
    "give `target` (an id) or `pos` from `in_sight`, or for `go` a `direction` "
    "(n, ne, e, se, s, sw, w, nw) with optional `steps`. `explore` takes an optional "
    "`direction`. The game walks there after your reply, turn by turn, and stops for danger, so "
    "`reply` is one short sentence about setting out and never tells what happens on the way. "
    "The autopilot can't fight, use items, or take stairs. Otherwise omit `autopilot`."
)


@dataclass(frozen=True)
class Order:
    """One thing the player asked the autopilot to do."""

    kind: str  # "go", "pickup" or "explore"
    label: str
    pos: Tile | None = None
    entity_id: int | None = None
    direction: str = ""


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


def _walkable(level: Level, x: int, y: int, tdefs: dict[str, dict[str, Any]]) -> bool:
    """Whether the hero knows this tile and can safely walk on it. Closed doors can be opened."""
    if not level.is_remembered(x, y):
        return False
    tid = level.tile_at(x, y)
    tdef = tdefs.get(tid, {})
    if "hazard" in tdef.get("tags", ()):
        return False
    return tid == "door_closed" or bool(tdef.get("passable", False))


def _paths(
    state: GameState,
    tdefs: dict[str, dict[str, Any]],
    blocked: Iterable[Tile],
) -> tuple[dict[Tile, int], dict[Tile, Tile]]:
    """Return the travel cost to every reachable known tile, and each tile's predecessor."""
    level = state.current_level()
    start = _player_tile(state)
    closed = set(blocked)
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


def _frontier(state: GameState, cost: dict[Tile, int], direction: str, origin: Tile) -> Tile | None:
    """Return the cheapest reachable tile that borders an unseen one."""
    level = state.current_level()
    here = _player_tile(state)
    best: tuple[int, Tile] | None = None
    for tile, spent in cost.items():
        x, y = tile
        if tile == here or not _towards(direction, x - origin[0], y - origin[1]):
            continue
        if (best is None or (spent, tile) < best) and any(
            level.in_bounds(x + dx, y + dy) and not level.is_remembered(x + dx, y + dy)
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))
        ):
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


def in_sight(state: GameState, rules_def: dict[str, Any]) -> list[dict[str, Any]]:
    """List what the GM model may send the hero to."""
    px, py = _player_tile(state)
    out: list[dict[str, Any]] = []
    for ent in (*_visible(state, "item"), *_visible(state, "actor")):
        assert ent.pos is not None
        x, y = ent.pos[1], ent.pos[2]
        out.append({"id": ent.id, "name": ent.name, "pos": [x, y]})
    for (x, y), name in _landmarks(state, terrain_map(rules_def)).items():
        out.append({"name": name, "pos": [x, y]})
    for entry in out:
        dx, dy = entry["pos"][0] - px, entry["pos"][1] - py
        entry["steps"] = max(abs(dx), abs(dy))
        if entry["steps"]:
            entry["direction"] = bearing(dx, dy)
    out.sort(key=lambda e: int(e["steps"]))
    return out[:30]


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
_FILLER = frozenset(
    "please lets let's let us can could you now ok okay gm hey the that this those a an to "
    "toward towards over there in on at of from up then just some direction side".split()
)
_EXPLORE_VERBS = frozenset({"explore", "scout"})
_EXPLORE_WORDS = frozenset(
    "dark darkness unexplored unseen unknown area areas room rooms map level place floor "
    "everything everywhere around rest all surroundings dungeon cave caves corner corners part "
    "parts more further remaining whole".split()
)
_PICKUP_VERBS = frozenset({"pick", "grab", "take", "get", "collect", "fetch", "loot"})
_GO_VERBS = frozenset({"go", "walk", "head", "move", "run", "step", "travel", "approach"})
_ANY_ITEM_WORDS = frozenset({"it", "item", "thing", "loot"})


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9']+", text.lower().replace("_", " ")))


def _read(text: str) -> tuple[str, list[str], str]:
    """Split a request into its verb, the words that matter and a direction."""
    direction = ""

    def _note(match: re.Match[str]) -> str:
        nonlocal direction
        parts = "".join(g[0] if len(g) > 2 else g for g in match.groups() if g)
        direction = parts.replace("o", "e")  # "ost"
        return " "

    rest = _DIRECTION_RE.sub(_note, text.lower())
    tokens = [t for t in re.findall(r"[a-z0-9']+", rest) if t not in _FILLER]
    return (tokens[0] if tokens else ""), tokens[1:], direction


def looks_like_order(text: str) -> bool:
    """Whether ``text`` starts like an order to walk, even if its goal is unknown."""
    return _read(text)[0] in _EXPLORE_VERBS | _PICKUP_VERBS | _GO_VERBS


def _nearest(state: GameState, tiles: Iterable[tuple[Tile, Any]], direction: str) -> Any:
    px, py = _player_tile(state)
    found = [
        (max(abs(x - px), abs(y - py)), i, value)
        for i, ((x, y), value) in enumerate(tiles)
        if _towards(direction, x - px, y - py)
    ]
    return min(found)[2] if found else None


def _item_order(item: Entity) -> Order:
    return Order("pickup", f"fetching {item.name}", entity_id=item.id)


def _go_direction(
    state: GameState, rules_def: dict[str, Any], direction: str, steps: int
) -> Order | None:
    pos = _tile_in_direction(state, terrain_map(rules_def), direction, steps)
    return Order("go", f"walking {_DIRECTION_NAMES[direction]}", pos=pos) if pos else None


def parse_order(state: GameState, rules_def: dict[str, Any], text: str) -> Order | None:
    """Understand a plain order without AI, or return ``None`` when in any doubt."""
    verb, rest, direction = _read(text)
    if verb in _EXPLORE_VERBS and set(rest) <= _EXPLORE_WORDS:
        return Order("explore", "exploring", direction=direction)
    if verb in _PICKUP_VERBS and rest:
        items = []
        for item in _visible(state, "item"):
            known = _words(item.name) | _words(item.template_id) | set(item.tags)
            if set(rest) <= known | _ANY_ITEM_WORDS and item.pos is not None:
                items.append(((item.pos[1], item.pos[2]), item))
        # Falling back to index order in `_nearest` keeps entities out of comparisons.
        chosen = _nearest(state, items, direction)
        return _item_order(chosen) if chosen is not None else None
    if verb not in _GO_VERBS:
        return None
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


def order_from_ai(state: GameState, rules_def: dict[str, Any], raw: Any) -> Order | None:
    """Check the GM model's ``autopilot`` object against what the hero can see."""
    if not isinstance(raw, dict):
        return None
    action = raw.get("action")
    direction = str(raw.get("direction") or "").lower()
    if direction not in DIRECTIONS:
        direction = ""
    if action == "explore":
        return Order("explore", "exploring", direction=direction)
    if action not in ("go", "pickup"):
        return None
    level = state.current_level()
    raw_pos = raw.get("pos")
    pos: Tile | None = None
    if (
        isinstance(raw_pos, list)
        and len(raw_pos) == 2
        and all(isinstance(v, int) for v in raw_pos)
        and level.is_remembered(*raw_pos)
    ):
        pos = (raw_pos[0], raw_pos[1])
    seen = (*_visible(state, "item"), *_visible(state, "actor"))
    target = next((e for e in seen if e.id == raw.get("target")), None)
    if action == "pickup":
        if target is None and pos is not None:
            target = next((e for e in seen if e.kind == "item" and e.pos == (level.id, *pos)), None)
        return _item_order(target) if target is not None and target.kind == "item" else None
    if target is not None:
        return Order("go", f"walking to {target.name}", entity_id=target.id)
    if pos is not None:
        name = _terrain_name(level.tile_at(*pos), terrain_map(rules_def))
        return Order("go", f"walking to the {name.lower()}", pos=pos)
    steps = raw.get("steps")
    if direction:
        return _go_direction(
            state, rules_def, direction, steps if isinstance(steps, int) and steps > 0 else 0
        )
    return None


# --- Walking ------------------------------------------------------------------------------


class Autopilot:
    """Carries out one order at a time and remembers it for "continue"."""

    def __init__(self) -> None:
        self.last: Order | None = None
        # A detour, such as fetching an item, returns to the exploring it interrupted.
        self._exploring: Order | None = None
        self.order = Order("explore", "")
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

    def parse(self, state: GameState, rules_def: dict[str, Any], text: str) -> Order | None:
        """Like ``parse_order``, and also understands "continue"."""
        if self.last is not None and _CONTINUE_RE.fullmatch(text.lower().strip()):
            return self.last
        return parse_order(state, rules_def, text)

    def start(self, state: GameState, rules_def: dict[str, Any], order: Order) -> None:
        """Take over the hero. Dangers already in view are the player's own decision."""
        self.order = self.last = order
        if order.kind == "explore":
            self._exploring = order
        self._origin = _player_tile(state)
        self._level_id = state.current_level_id
        self._steps = 0
        self._blocked_turns = 0
        self._dangers = {e.id for e in self._hostiles(state)}
        self._met.update(e.id for e in _visible(state, "actor"))
        self._remember(state, rules_def)

    def expected_steps(self, state: GameState, rules_def: dict[str, Any]) -> int | None:
        """Return the length of the planned walk, or ``None`` when it can't be known."""
        if self.order.kind == "explore":
            return None
        route = self._plan(state, terrain_map(rules_def))
        return len(route) if isinstance(route, list) else 1

    def act(self, state: GameState, rules: RulesInterface) -> int | str:
        """Take one step and return its energy cost, or return the closing words."""
        route = self._plan(state, terrain_map(rules.define()))
        if isinstance(route, str):
            return route
        player = state.player()
        if not route:
            if self.order.kind == "pickup":
                res = pickup(state, player.id, self.order.entity_id)
                item = state.entities.get(self.order.entity_id or 0)
                if not res.ok or item is None:
                    return "It is gone. What next?"
                self.order = replace(self.order, kind="done", label=f"I picked up {item.name}.")
                self.last = self._exploring
                return res.cost
            self.last = self._exploring
            return "Here we are. What next?"
        x, y = _player_tile(state)
        nxt = route[0]
        blocker = state.entities.actor_at(state.current_level_id, *nxt)
        if blocker is not None:
            if _is_hostile(player, blocker):
                return f"{blocker.name} blocks our way. {_ASK}"
            return self._wait(state, rules)
        self._steps += 1
        self._blocked_turns = 0
        target = state.entities.get(self.order.entity_id or 0)
        res = move_or_bump(state, player.id, nxt[0] - x, nxt[1] - y, rules)
        if target is not None and state.entities.get(target.id) is None:
            # Gold and containers are taken by stepping on them.
            self.order = replace(self.order, kind="done", label=f"We got the {target.name}.")
            self.last = self._exploring
        return res.cost if res.ok else "The way is blocked. " + _ASK

    def notice(self, state: GameState, rules_def: dict[str, Any]) -> str:
        """Return what the player must hear about after this turn, or an empty string."""
        found = "" if state.current_level_id != self._level_id else self._news(state, rules_def)
        moved = state.current_level_id != self._level_id
        self._remember(state, rules_def)
        if moved:
            return f"We are in {state.current_level().name} now. {_ASK}"
        if self.order.kind == "done":
            return f"{self.order.label} {found or 'What next?'}"
        return found

    # Planning

    def _plan(self, state: GameState, tdefs: dict[str, dict[str, Any]]) -> list[Tile] | str:
        """Return the tiles still to walk (empty on arrival), or why it can't go on."""
        order = self.order
        level = state.current_level()
        here = _player_tile(state)
        people = _actor_tiles(state)
        cost, prev = _paths(state, tdefs, people)
        if self._steps >= _MAX_STEPS:
            return "That was a long walk. Shall we keep going?"
        if order.kind == "explore":
            goal = _frontier(state, cost, order.direction, self._origin)
            if goal is None and people:
                cost, prev = _paths(state, tdefs, ())
                goal = _frontier(state, cost, order.direction, self._origin)
            if goal is not None:
                return _route(prev, goal)
            where = f" to the {_DIRECTION_NAMES[order.direction]}" if order.direction else ""
            self.last = self._exploring = None
            return f"I see no more dark places we can reach{where}. What next?"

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
            return "I can't reach it safely. " + _ASK
        route = self._route_to(goal, beside, cost, prev)
        if route is None and people:
            # Someone stands in the way. They may move on.
            route = self._route_to(goal, beside, *_paths(state, tdefs, ()))
        return route if route is not None else "I see no safe way there. " + _ASK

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
            return "Someone is standing in our way. " + _ASK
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
        self._last_message = state.messages[-1] if state.messages else None
        self._memory = set(state.current_level().memory)

    def _news(self, state: GameState, rules_def: dict[str, Any]) -> str:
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
            and e.pos is not None
            and chebyshev(here, (e.pos[1], e.pos[2])) <= 1
        ]
        fresh = [e for e in hostiles if e.id not in self._dangers]
        dangers = list({e.id: e for e in (*fresh, *close)}.values())
        if hurt or dangers:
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
            return " ".join([*parts, _ASK])

        # The log is trimmed at its start, so look back from its end.
        for message in reversed(state.messages):
            if message is self._last_message:
                break
            if message.importance not in ("normal", "math"):
                return f"{message.text} {_ASK}"
        gained = set(player.statuses) - self._statuses
        if gained:
            names = {str(s["id"]): str(s["name"]) for s in rules_def.get("statuses", ())}
            changes = ", ".join(names.get(s, s) for s in sorted(gained))
            return f"Something changed: {changes}. {_ASK}"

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
        ask = "Shall I pick it up, or keep going?" if items and len(finds) == 1 else _ASK
        return f"I see something: {'; '.join(finds[:4])}. {ask}"


#: Runs an order to its end, drawing frames with the given function, and returns the GM's words.
WalkFn = Callable[[Order, Callable[[str], None]], str]
