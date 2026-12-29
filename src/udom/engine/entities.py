"""Entity dataclass and EntityStore matching ARCHITECTURE.md §3."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

EntityKind = Literal["actor", "item", "feature"]
Pos = tuple[str, int, int]


@dataclass
class Entity:
    """A single world entity (actor, item, or level feature)."""

    id: int
    kind: EntityKind
    name: str
    glyph: str
    color: str
    pos: Pos | None = None
    template_id: str = ""
    tags: set[str] = field(default_factory=set)
    stats: dict[str, float] = field(default_factory=dict)
    statuses: dict[str, dict[str, Any]] = field(default_factory=dict)
    state: dict[str, Any] = field(default_factory=dict)
    inventory: list[int] = field(default_factory=list)
    equipment: dict[str, int] = field(default_factory=dict)
    faction: str | None = None
    ai: str | None = None
    energy: int = 0
    qty: int = 1

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a JSON-compatible dict."""
        out: dict[str, Any] = {
            "id": self.id,
            "kind": self.kind,
            "name": self.name,
            "glyph": self.glyph,
            "color": self.color,
            "pos": list(self.pos) if self.pos is not None else None,
            "template_id": self.template_id,
            "tags": sorted(self.tags),
            "stats": {str(k): float(v) for k, v in sorted(self.stats.items())},
            "statuses": {k: dict(v) for k, v in sorted(self.statuses.items())},
            "state": dict(self.state),
            "inventory": list(self.inventory),
            "equipment": dict(sorted(self.equipment.items())),
            "faction": self.faction,
            "ai": self.ai,
            "energy": self.energy,
        }
        if int(self.qty) != 1:
            out["qty"] = max(1, int(self.qty))
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Entity:
        """Deserialize an ``Entity`` from ``to_dict()`` output."""
        raw_pos = data.get("pos")
        pos: Pos | None = (
            (str(raw_pos[0]), int(raw_pos[1]), int(raw_pos[2])) if raw_pos is not None else None
        )
        return cls(
            id=int(data["id"]),
            kind=data["kind"],
            name=str(data["name"]),
            glyph=str(data["glyph"]),
            color=str(data["color"]),
            pos=pos,
            template_id=str(data.get("template_id", "")),
            tags={str(t) for t in data.get("tags", ())},
            stats={str(k): float(v) for k, v in data.get("stats", {}).items()},
            statuses={str(k): dict(v) for k, v in data.get("statuses", {}).items()},
            state=dict(data.get("state", {})),
            inventory=[int(i) for i in data.get("inventory", ())],
            equipment={str(k): int(v) for k, v in data.get("equipment", {}).items()},
            faction=data.get("faction"),
            ai=data.get("ai"),
            energy=int(data.get("energy", 0)),
            qty=max(1, int(data.get("qty", 1))),
        )


class EntityStore:
    """In-memory store of all entities with deterministic integer IDs."""

    def __init__(self) -> None:
        self._entities: dict[int, Entity] = {}
        self._next_id: int = 1

    def alloc_id(self) -> int:
        """Allocate and return the next unique entity ID."""
        eid = self._next_id
        self._next_id += 1
        return eid

    def create(
        self,
        kind: EntityKind,
        name: str,
        glyph: str,
        color: str,
        **kwargs: Any,
    ) -> Entity:
        """Create, register, and return a new ``Entity`` with a fresh ID."""
        eid = self.alloc_id()
        entity = Entity(id=eid, kind=kind, name=name, glyph=glyph, color=color, **kwargs)
        self._entities[eid] = entity
        return entity

    def add(self, entity: Entity) -> Entity:
        """Register an existing ``Entity`` and keep ``_next_id`` strictly ahead."""
        self._entities[entity.id] = entity
        if entity.id >= self._next_id:
            self._next_id = entity.id + 1
        return entity

    def get(self, entity_id: int) -> Entity | None:
        """Return an entity by ID, or ``None`` if absent."""
        return self._entities.get(entity_id)

    def require(self, entity_id: int) -> Entity:
        """Return an entity by ID, raising ``KeyError`` if missing."""
        return self._entities[entity_id]

    def remove(self, entity_id: int) -> Entity | None:
        """Remove and return an entity by ID, or ``None`` if absent."""
        return self._entities.pop(entity_id, None)

    def all(self) -> list[Entity]:
        """Return all entities ordered by ID."""
        return [self._entities[eid] for eid in sorted(self._entities)]

    def on_level(self, level_id: str, kind: EntityKind | None = None) -> list[Entity]:
        """Return all entities located on ``level_id``, optionally filtered by kind."""
        out = [
            e
            for e in self.all()
            if e.pos is not None and e.pos[0] == level_id and (kind is None or e.kind == kind)
        ]
        return out

    def at(self, level_id: str, x: int, y: int, kind: EntityKind | None = None) -> list[Entity]:
        """Return all entities at ``(level_id, x, y)``, optionally filtered by kind."""
        target: Pos = (level_id, x, y)
        return [e for e in self.all() if e.pos == target and (kind is None or e.kind == kind)]

    def actor_at(self, level_id: str, x: int, y: int) -> Entity | None:
        """Return the actor at ``(level_id, x, y)``, if any."""
        actors = self.at(level_id, x, y, kind="actor")
        return actors[0] if actors else None

    def actors_on(self, level_id: str) -> list[Entity]:
        """Return all actors on ``level_id`` ordered by ID."""
        return self.on_level(level_id, kind="actor")

    def items_on(self, level_id: str) -> list[Entity]:
        """Return all ground items on ``level_id`` ordered by ID."""
        return self.on_level(level_id, kind="item")

    def features_on(self, level_id: str) -> list[Entity]:
        """Return all features on ``level_id`` ordered by ID."""
        return self.on_level(level_id, kind="feature")

    def __len__(self) -> int:
        return len(self._entities)

    def __contains__(self, entity_id: object) -> bool:
        return entity_id in self._entities

    def to_dict(self) -> dict[str, Any]:
        """Serialize store state to JSON-compatible dict."""
        return {
            "next_id": self._next_id,
            "entities": [e.to_dict() for e in self.all()],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EntityStore:
        """Restore an ``EntityStore`` from ``to_dict()`` output."""
        store = cls()
        for raw in data.get("entities", ()):
            store.add(Entity.from_dict(raw))
        store._next_id = max(store._next_id, int(data.get("next_id", store._next_id)))
        return store
