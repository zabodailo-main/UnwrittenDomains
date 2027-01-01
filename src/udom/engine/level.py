"""Level tiles, exits, memory bitset, and Overworld chunk grid."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

LevelKind = Literal["overworld_chunk", "dungeon", "town", "special"]
LevelOrigin = Literal["ai", "fallback", "repaired"]


def _pack_memory(bits: set[int]) -> str:
    """Encode a set of flat tile indices into a compact hex bitset string."""
    if not bits:
        return ""
    max_idx = max(bits)
    buf = bytearray((max_idx >> 3) + 1)
    for idx in bits:
        if idx >= 0:
            buf[idx >> 3] |= 1 << (idx & 7)
    return buf.hex()


def _unpack_memory(hex_str: str) -> set[int]:
    """Decode a hex bitset string into a set of flat tile indices."""
    if not hex_str:
        return set()
    buf = bytes.fromhex(hex_str)
    out: set[int] = set()
    for byte_i, byte_val in enumerate(buf):
        if not byte_val:
            continue
        base = byte_i << 3
        for bit in range(8):
            if byte_val & (1 << bit):
                out.add(base + bit)
    return out


@dataclass
class Level:
    """A single rectangular map level (dungeon floor, town, or overworld chunk)."""

    id: str
    kind: LevelKind
    name: str
    danger: int
    width: int
    height: int
    terrain: list[str]
    memory: set[int] = field(default_factory=set)
    exits: list[dict[str, Any]] = field(default_factory=list)
    origin: LevelOrigin = "fallback"
    gen_request_id: str | None = None
    feeling: str = ""
    chunk_coord: tuple[int, int] | None = None
    depth: int = 0
    locks: dict[str, int] = field(default_factory=dict)  # "x,y" of a locked door: strength.
    settled: bool = False  # Overworld maps: `wilds.settle_chunk` has filled it.
    hub: tuple[int, int] | None = None  # Where the roads meet. Older maps: in the middle.
    priests: list[list[int]] = field(default_factory=list)  # Altars that got their priest.
    visible: set[tuple[int, int]] = field(default_factory=set, repr=False, compare=False)

    @property
    def crossroads(self) -> tuple[int, int]:
        """Return the tile where the roads of an overworld map meet."""
        return self.hub or (self.width // 2, self.height // 2)

    def in_bounds(self, x: int, y: int) -> bool:
        """Return ``True`` if ``(x, y)`` is inside this level."""
        return 0 <= x < self.width and 0 <= y < self.height

    def index(self, x: int, y: int) -> int:
        """Return the flat row-major tile index for ``(x, y)``."""
        return y * self.width + x

    def tile_at(self, x: int, y: int) -> str:
        """Return the terrain ID at ``(x, y)``."""
        if not self.in_bounds(x, y):
            raise IndexError(f"out of bounds: ({x}, {y}) for {self.width}x{self.height}")
        return self.terrain[y * self.width + x]

    def set_tile(self, x: int, y: int, terrain_id: str) -> None:
        """Set the terrain ID at ``(x, y)``."""
        if not self.in_bounds(x, y):
            raise IndexError(f"out of bounds: ({x}, {y}) for {self.width}x{self.height}")
        self.terrain[y * self.width + x] = terrain_id

    def is_passable(self, x: int, y: int, terrain_defs: Mapping[str, dict[str, Any]]) -> bool:
        """Return ``True`` if ``(x, y)`` is in bounds and its terrain is passable."""
        if not self.in_bounds(x, y):
            return False
        tdef = terrain_defs.get(self.tile_at(x, y))
        return bool(tdef and tdef.get("passable", False))

    def is_transparent(self, x: int, y: int, terrain_defs: Mapping[str, dict[str, Any]]) -> bool:
        """Return ``True`` if ``(x, y)`` is in bounds and its terrain lets light through."""
        if not self.in_bounds(x, y):
            return False
        tdef = terrain_defs.get(self.tile_at(x, y))
        return bool(tdef and tdef.get("transparent", False))

    def is_remembered(self, x: int, y: int) -> bool:
        """Return ``True`` if the player has seen ``(x, y)`` before."""
        if not self.in_bounds(x, y):
            return False
        return self.index(x, y) in self.memory

    def mark_visible(self, tiles: Iterable[tuple[int, int]]) -> None:
        """Replace current visible set and permanently record tiles in memory."""
        vis: set[tuple[int, int]] = set()
        for x, y in tiles:
            if self.in_bounds(x, y):
                vis.add((x, y))
                self.memory.add(self.index(x, y))
        self.visible = vis

    def exit_at(self, x: int, y: int) -> dict[str, Any] | None:
        """Return exit metadata at ``(x, y)``, if any."""
        for ex in self.exits:
            pos = ex.get("pos")
            if pos and int(pos[0]) == x and int(pos[1]) == y:
                return ex
        return None

    def to_dict(self) -> dict[str, Any]:
        """Serialize level state (excluding transient ``visible`` set)."""
        return {
            "id": self.id,
            "kind": self.kind,
            "name": self.name,
            "danger": self.danger,
            "width": self.width,
            "height": self.height,
            "terrain": list(self.terrain),
            "memory": _pack_memory(self.memory),
            "exits": [dict(e) for e in self.exits],
            "origin": self.origin,
            "gen_request_id": self.gen_request_id,
            "feeling": self.feeling,
            "chunk_coord": list(self.chunk_coord) if self.chunk_coord is not None else None,
            "depth": self.depth,
            "settled": self.settled,
            "locks": dict(self.locks),
            "hub": list(self.hub) if self.hub is not None else None,
            "priests": [list(p) for p in self.priests],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Level:
        """Deserialize a ``Level`` from ``to_dict()`` output."""
        raw_chunk = data.get("chunk_coord")
        hub = data.get("hub")
        chunk_coord = (int(raw_chunk[0]), int(raw_chunk[1])) if raw_chunk is not None else None
        return cls(
            id=str(data["id"]),
            kind=data["kind"],
            name=str(data["name"]),
            danger=int(data["danger"]),
            width=int(data["width"]),
            height=int(data["height"]),
            terrain=[str(t) for t in data["terrain"]],
            memory=_unpack_memory(str(data.get("memory", ""))),
            exits=[dict(e) for e in data.get("exits", ())],
            origin=data.get("origin", "fallback"),
            gen_request_id=data.get("gen_request_id"),
            feeling=str(data.get("feeling", "")),
            chunk_coord=chunk_coord,
            depth=int(data.get("depth", 0)),
            settled=bool(data.get("settled", False)),
            locks={str(k): int(v) for k, v in data.get("locks", {}).items()},
            hub=(int(hub[0]), int(hub[1])) if hub else None,
            priests=[[int(x), int(y)] for x, y in data.get("priests", ())],
        )


@dataclass
class Overworld:
    """Chunked ADOM-style overworld registry."""

    chunk_size: tuple[int, int] = (64, 32)
    chunks: dict[tuple[int, int], str] = field(default_factory=dict)
    frontier: set[tuple[int, int]] = field(default_factory=set)
    # 1: a straight cross of roads on every map. A world keeps its layout, so borders match.
    layout: int = 2

    def register_chunk(self, cx: int, cy: int, level_id: str) -> None:
        """Record a generated chunk and expand the adjacent unvisited frontier."""
        coord = (cx, cy)
        self.chunks[coord] = level_id
        self.frontier.discard(coord)
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nb = (cx + dx, cy + dy)
            if nb not in self.chunks:
                self.frontier.add(nb)

    def to_dict(self) -> dict[str, Any]:
        """Serialize overworld chunk index and frontier."""
        return {
            "chunk_size": list(self.chunk_size),
            "chunks": {f"{cx},{cy}": lid for (cx, cy), lid in sorted(self.chunks.items())},
            "frontier": [[cx, cy] for cx, cy in sorted(self.frontier)],
            "layout": self.layout,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Overworld:
        """Restore an ``Overworld`` from ``to_dict()`` output."""
        raw_size = data.get("chunk_size", (64, 32))
        chunks: dict[tuple[int, int], str] = {}
        for key, lid in data.get("chunks", {}).items():
            cx_s, cy_s = str(key).split(",", 1)
            chunks[(int(cx_s), int(cy_s))] = str(lid)
        frontier = {(int(c[0]), int(c[1])) for c in data.get("frontier", ())}
        return cls(
            chunk_size=(int(raw_size[0]), int(raw_size[1])),
            chunks=chunks,
            frontier=frontier,
            layout=int(data.get("layout", 1)),
        )


def _nearest_border_passable(
    level: Level,
    target_x: int,
    target_y: int,
    edge: str,
    terrain_defs: Mapping[str, dict[str, Any]],
) -> tuple[int, int]:
    """Find the closest passable tile along the requested chunk border."""
    x = max(0, min(level.width - 1, target_x))
    y = max(0, min(level.height - 1, target_y))
    if level.is_passable(x, y, terrain_defs):
        return x, y
    if edge in ("west", "east"):
        for d in range(1, level.height):
            for ny in (y - d, y + d):
                if 0 <= ny < level.height and level.is_passable(x, ny, terrain_defs):
                    return x, ny
    else:
        for d in range(1, level.width):
            for nx in (x - d, x + d):
                if 0 <= nx < level.width and level.is_passable(nx, y, terrain_defs):
                    return nx, y
    # Fallback: search anywhere on the chunk.
    for yy in range(level.height):
        for xx in range(level.width):
            if level.is_passable(xx, yy, terrain_defs):
                return xx, yy
    return x, y


def ensure_overworld_chunk(
    state: Any,
    cx: int,
    cy: int,
    rules_def: dict[str, Any],
) -> Level:
    """Return existing overworld chunk ``(cx, cy)``, generating and caching it if absent."""
    from udom.engine.priests import ensure_priests
    from udom.engine.trade import ensure_merchants
    from udom.engine.wilds import place_names, settle_chunk
    from udom.gen.fallback.overworld import generate_overworld_chunk

    if state.overworld is None:
        state.overworld = Overworld(chunk_size=(64, 32), layout=1)
    existing_id = state.overworld.chunks.get((cx, cy))
    if existing_id is not None and existing_id in state.levels:
        return state.levels[existing_id]
    cw, ch = state.overworld.chunk_size
    lvl = generate_overworld_chunk(
        state.seed,
        cx,
        cy,
        rules_def,
        width=cw,
        height=ch,
        taken=place_names(state),
        layout=state.overworld.layout,
        land=state.world_concept.get("land"),
    )
    state.levels[lvl.id] = lvl
    state.overworld.register_chunk(cx, cy, lvl.id)
    settle_chunk(state, lvl, rules_def)
    ensure_merchants(state, lvl, rules_def)
    ensure_priests(state, lvl, rules_def)
    return lvl


def handle_overworld_edge(
    state: Any,
    actor: Any,
    dx: int,
    dy: int,
    rules_def: dict[str, Any],
) -> bool:
    """Transition onto the adjacent overworld chunk, or leave a town across its border."""
    from udom.gm.quests import announce

    if actor.pos is None:
        return False
    cur: Level = state.levels[actor.pos[0]]
    if cur.kind == "town":
        leave_ex = next(
            (
                e
                for e in cur.exits
                if e.get("kind") == "leave" and e.get("to_level") in state.levels
            ),
            None,
        )
        if leave_ex is None:
            return False
        dest_lvl = leave_ex["to_level"]
        tx, ty = leave_ex["to_pos"]
        actor.pos = (dest_lvl, int(tx), int(ty))
        state.current_level_id = dest_lvl
        state.add_message(f"You leave {cur.name} for {state.levels[dest_lvl].name}.")
        announce(state)
        return True
    if cur.kind != "overworld_chunk" or cur.chunk_coord is None:
        return False
    cx, cy = cur.chunk_coord
    x, y = actor.pos[1], actor.pos[2]
    nx, ny = x + dx, y + dy
    ncx, ncy = cx, cy
    tx, ty = nx, ny
    edge = "west"
    if nx < 0:
        ncx -= 1
        edge = "east"
    elif nx >= cur.width:
        ncx += 1
        edge = "west"
    if ny < 0:
        ncy -= 1
        edge = "south"
    elif ny >= cur.height:
        ncy += 1
        edge = "north"
    if (ncx, ncy) == (cx, cy):
        return False
    dest = ensure_overworld_chunk(state, ncx, ncy, rules_def)
    if nx < 0:
        tx = dest.width - 1
    elif nx >= cur.width:
        tx = 0
    if ny < 0:
        ty = dest.height - 1
    elif ny >= cur.height:
        ty = 0
    tdefs = {t["id"]: t for t in rules_def.get("terrain", ())}
    px, py = _nearest_border_passable(dest, tx, ty, edge, tdefs)
    actor.pos = (dest.id, px, py)
    state.current_level_id = dest.id
    state.add_message(f"You enter {dest.name} ({ncx}, {ncy}).")
    announce(state)
    return True


def provide_location_level(
    state: Any,
    from_level: Level,
    exit_info: dict[str, Any],
    rules_def: dict[str, Any],
) -> tuple[str, int, int] | None:
    """Lazily generate a town or multi-level dungeon connected back to ``from_level``."""
    from udom.engine.books import hide_rare_book
    from udom.engine.bosses import last_floor, place_boss
    from udom.engine.locks import place_locks
    from udom.engine.loot import place_containers
    from udom.engine.luck import scatter_luck
    from udom.engine.needs import add_provisions
    from udom.engine.priests import ensure_priests
    from udom.engine.recognition import disguise_floor
    from udom.engine.rng import Rng, derive_seed
    from udom.gen.fallback.bsp import generate_bsp
    from udom.gen.fallback.caves import generate_caves
    from udom.gen.fallback.names import dungeon_name, town_name
    from udom.gen.fallback.town import generate_town
    from udom.gen.fallback.tunnels import generate_tunnels
    from udom.gm.quests import place_quest_cells, plant_items

    pos = exit_info.get("pos", [0, 0])
    fx, fy = int(pos[0]), int(pos[1])

    if from_level.kind == "overworld_chunk":
        loc_kind = exit_info.get("loc_kind")
        if loc_kind is None:
            tid = from_level.tile_at(fx, fy)
            loc_kind = "town" if tid == "town_gate" else "dungeon"
        if loc_kind == "town":
            tid_num = state.next_town_id
            state.next_town_id += 1
            lid = f"town:{tid_num}"
            rng = Rng(derive_seed(state.seed, lid))
            name = str(exit_info.get("name") or town_name(rng))
            lvl, entry = generate_town(lid, name, rules_def, state.entities, rng)
            for ex in lvl.exits:
                if ex.get("kind") == "leave":
                    ex["to_level"] = from_level.id
                    ex["to_pos"] = [fx, fy]
            state.levels[lid] = lvl
            add_provisions(state, lvl, rules_def, food=3, spring=False)
            ensure_priests(state, lvl, rules_def)
            _link_exit(from_level, fx, fy, lid, entry, "enter", name)
            return lid, entry[0], entry[1]

        d_num = state.next_dungeon_id
        state.next_dungeon_id += 1
        lid = f"dng:{d_num}:1"
        rng = Rng(derive_seed(state.seed, lid))
        name = str(exit_info.get("name") or dungeon_name(rng))
        danger = int(exit_info.get("danger", from_level.danger))
        lvl, up_pos, _ = generate_bsp(
            lid, f"{name} (D1)", danger, rules_def, state.entities, rng, depth=1
        )
        for ex in lvl.exits:
            if ex.get("kind") == "up":
                ex["to_level"] = from_level.id
                ex["to_pos"] = [fx, fy]
        state.levels[lid] = lvl
        disguise_floor(state, lid, rules_def)
        scatter_luck(state, state.entities.actors_on(lid), rules_def)
        add_provisions(state, lvl, rules_def)
        place_locks(state, lvl, rules_def)
        place_containers(state, lvl, rules_def)
        state.add_message(f"{name} goes {last_floor(state.seed, f'dng:{d_num}')} floors down.")
        if danger > from_level.danger:
            state.add_message("What lives here is stronger than anything outside.", "important")
        _link_exit(from_level, fx, fy, lid, up_pos, "enter", lvl.name)
        plant_items(state, lvl, rules_def)
        place_quest_cells(state, lvl, rules_def)
        ensure_priests(state, lvl, rules_def)
        return lid, up_pos[0], up_pos[1]

    if from_level.kind == "dungeon":
        parts = from_level.id.split(":")
        d_prefix = f"{parts[0]}:{parts[1]}" if len(parts) >= 2 else "dng:1"
        next_depth = from_level.depth + 1
        lid = f"{d_prefix}:{next_depth}"
        if lid in state.levels:
            dest = state.levels[lid]
            up = next((e for e in dest.exits if e.get("kind") == "up"), None)
            if up is not None:
                return lid, int(up["pos"][0]), int(up["pos"][1])
        rng = Rng(derive_seed(state.seed, lid))
        base_name = from_level.name.split(" (D")[0]
        full_name = f"{base_name} (D{next_depth})"
        danger = from_level.danger + 1
        gen_idx = next_depth % 3
        if gen_idx == 1:
            lvl, up_pos, down_pos = generate_bsp(
                lid, full_name, danger, rules_def, state.entities, rng, depth=next_depth
            )
        elif gen_idx == 2:
            lvl, up_pos, down_pos = generate_caves(
                lid, full_name, danger, rules_def, state.entities, rng, depth=next_depth
            )
        else:
            lvl, up_pos, down_pos = generate_tunnels(
                lid, full_name, danger, rules_def, state.entities, rng, depth=next_depth
            )
        for ex in lvl.exits:
            if ex.get("kind") == "up":
                ex["to_level"] = from_level.id
                ex["to_pos"] = [fx, fy]
        state.levels[lid] = lvl
        disguise_floor(state, lid, rules_def)
        scatter_luck(state, state.entities.actors_on(lid), rules_def)
        # Saves from before bosses may be deeper already: the next new floor ends those.
        is_last = next_depth >= last_floor(state.seed, d_prefix)
        if is_last:
            floor_id = "floor" if gen_idx == 1 else "cave_floor"
            boss = place_boss(state, lvl, down_pos, floor_id, rules_def)
            if boss is not None:
                state.add_message(
                    f"This is the last floor. {boss.name} rules here, and guards a treasure.",
                    "important",
                )
        add_provisions(state, lvl, rules_def)
        place_locks(state, lvl, rules_def)
        place_containers(state, lvl, rules_def, beside=down_pos if is_last else None)
        if is_last:
            hide_rare_book(state, lid, danger)
        _link_exit(from_level, fx, fy, lid, up_pos, "down", full_name)
        plant_items(state, lvl, rules_def)
        place_quest_cells(state, lvl, rules_def)
        ensure_priests(state, lvl, rules_def)
        return lid, up_pos[0], up_pos[1]

    return None


def _link_exit(
    level: Level,
    x: int,
    y: int,
    to_level: str,
    to_pos: tuple[int, int],
    kind: str,
    name: str,
) -> None:
    existing = level.exit_at(x, y)
    if existing is not None:
        existing["to_level"] = to_level
        existing["to_pos"] = [to_pos[0], to_pos[1]]
        existing["kind"] = kind
        existing["name"] = name
    else:
        level.exits.append(
            {
                "pos": [x, y],
                "kind": kind,
                "to_level": to_level,
                "to_pos": [to_pos[0], to_pos[1]],
                "name": name,
            }
        )
