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
    visible: set[tuple[int, int]] = field(default_factory=set, repr=False, compare=False)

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
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Level:
        """Deserialize a ``Level`` from ``to_dict()`` output."""
        raw_chunk = data.get("chunk_coord")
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
        )


@dataclass
class Overworld:
    """Chunked ADOM-style overworld registry."""

    chunk_size: tuple[int, int] = (64, 32)
    chunks: dict[tuple[int, int], str] = field(default_factory=dict)
    frontier: set[tuple[int, int]] = field(default_factory=set)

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
        )
