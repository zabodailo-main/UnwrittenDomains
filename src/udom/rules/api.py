"""Rules API v1 — shared data types and op builders for trusted core rules and JSON laws."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, TypeVar

API_VERSION = 1

__all__ = [
    "API_VERSION",
    "HOOK_NAMES",
    "VALUE_HOOKS",
    "Rng",
    "Snapshot",
    "Ctx",
    "ops",
    "clamp",
    "chebyshev",
    "manhattan",
    "dice",
    "safe_floor",
]

T = TypeVar("T")
_MASK64 = (1 << 64) - 1

HOOK_NAMES: tuple[str, ...] = (
    "derive",
    "speed",
    "melee",
    "ranged",
    "ability",
    "use_item",
    "on_turn",
    "on_kill",
    "level_up",
    "skill_check",
    "terrain_enter",
    "price",
)

VALUE_HOOKS: frozenset[str] = frozenset({"derive", "speed", "skill_check", "price"})


class Rng:
    """Pure-Python deterministic PRNG exposed to rules via ``ctx.rng``."""

    def __init__(self, seed: int) -> None:
        self._state = seed & _MASK64

    def _next_u64(self) -> int:
        self._state = (self._state + 0x9E3779B97F4A7C15) & _MASK64
        z = self._state
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & _MASK64
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & _MASK64
        return (z ^ (z >> 31)) & _MASK64

    def random(self) -> float:
        """Return a float in ``[0.0, 1.0)``."""
        return (self._next_u64() >> 11) * (1.0 / (1 << 53))

    def randrange(self, start: int, stop: int | None = None, step: int = 1) -> int:
        """Return a random integer from ``range(start, stop, step)``."""
        if stop is None:
            if start <= 0:
                raise ValueError("empty range for randrange()")
            return self._next_u64() % start
        if step == 0:
            raise ValueError("zero step for randrange()")
        width = stop - start
        if step > 0:
            if width <= 0:
                raise ValueError("empty range for randrange()")
            count = (width + step - 1) // step
        else:
            if width >= 0:
                raise ValueError("empty range for randrange()")
            count = (width + step + 1) // step
        return start + (self._next_u64() % count) * step

    def randint(self, a: int, b: int) -> int:
        """Return an integer in ``[a, b]`` inclusive."""
        if b < a:
            raise ValueError(f"empty range for randint({a}, {b})")
        return a + (self._next_u64() % (b - a + 1))

    def choice(self, seq: Sequence[T]) -> T:
        """Choose one element from a non-empty sequence."""
        if not seq:
            raise IndexError("Cannot choose from an empty sequence")
        return seq[self.randrange(len(seq))]

    def roll(self, num: int, sides: int, bonus: int = 0) -> int:
        """Roll ``num`` dice with ``sides`` faces plus ``bonus``."""
        if num < 0 or sides <= 0:
            raise ValueError(f"invalid dice: {num}d{sides}")
        return sum(self.randint(1, sides) for _ in range(num)) + bonus


@dataclass(frozen=True)
class Snapshot:
    """Read-only JSON-like view of an entity passed into rule functions."""

    id: int
    kind: str
    name: str
    template_id: str = ""
    tags: tuple[str, ...] = ()
    stats: dict[str, float] = field(default_factory=dict)
    statuses: dict[str, dict[str, Any]] = field(default_factory=dict)
    state: dict[str, Any] = field(default_factory=dict)
    equipment: dict[str, dict[str, Any]] = field(default_factory=dict)
    inventory: tuple[dict[str, Any], ...] = ()
    faction: str | None = None
    ai: str | None = None
    pos: tuple[str, int, int] | None = None

    def stat(self, stat_id: str, default: float = 0.0) -> float:
        """Return numeric stat value or ``default``."""
        val = self.stats.get(stat_id, default)
        return float(val)

    def has_tag(self, tag: str) -> bool:
        """Return ``True`` if entity carries ``tag``."""
        return tag in self.tags

    def has_status(self, status_id: str) -> bool:
        """Return ``True`` if entity currently has ``status_id``."""
        return status_id in self.statuses

    def to_dict(self) -> dict[str, Any]:
        """Serialize snapshot to a plain dict for IPC."""
        return {
            "id": self.id,
            "kind": self.kind,
            "name": self.name,
            "template_id": self.template_id,
            "tags": list(self.tags),
            "stats": dict(self.stats),
            "statuses": {k: dict(v) for k, v in self.statuses.items()},
            "state": dict(self.state),
            "equipment": {k: dict(v) for k, v in self.equipment.items()},
            "inventory": [dict(i) for i in self.inventory],
            "faction": self.faction,
            "ai": self.ai,
            "pos": list(self.pos) if self.pos is not None else None,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Snapshot:
        """Rebuild a ``Snapshot`` from a dict."""
        raw_pos = data.get("pos")
        pos = (str(raw_pos[0]), int(raw_pos[1]), int(raw_pos[2])) if raw_pos is not None else None
        return cls(
            id=int(data["id"]),
            kind=str(data["kind"]),
            name=str(data["name"]),
            template_id=str(data.get("template_id", "")),
            tags=tuple(str(t) for t in data.get("tags", ())),
            stats={str(k): float(v) for k, v in data.get("stats", {}).items()},
            statuses={str(k): dict(v) for k, v in data.get("statuses", {}).items()},
            state=dict(data.get("state", {})),
            equipment={str(k): dict(v) for k, v in data.get("equipment", {}).items()},
            inventory=tuple(dict(i) for i in data.get("inventory", ())),
            faction=data.get("faction"),
            ai=data.get("ai"),
            pos=pos,
        )


@dataclass(frozen=True)
class Ctx:
    """Context object passed to rule functions and law hooks."""

    rng: Rng
    turn: int = 0
    actor: Snapshot | None = None
    target: Snapshot | None = None
    targets: tuple[Snapshot, ...] = ()
    weapon: dict[str, Any] | None = None
    item: dict[str, Any] | None = None
    ability_id: str | None = None
    terrain_id: str | None = None
    stat_or_skill: str | None = None
    difficulty: int = 10
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serialize context (excluding ``rng``, which is rebuilt from per-call seed)."""
        return {
            "turn": int(self.turn),
            "actor": self.actor.to_dict() if self.actor is not None else None,
            "target": self.target.to_dict() if self.target is not None else None,
            "targets": [t.to_dict() for t in self.targets],
            "weapon": dict(self.weapon) if self.weapon is not None else None,
            "item": dict(self.item) if self.item is not None else None,
            "ability_id": self.ability_id,
            "terrain_id": self.terrain_id,
            "stat_or_skill": self.stat_or_skill,
            "difficulty": int(self.difficulty),
            "extra": dict(self.extra),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any], rng: Rng) -> Ctx:
        """Rebuild a ``Ctx`` from ``to_dict()`` output and a seeded ``Rng``."""
        raw_actor = data.get("actor")
        raw_target = data.get("target")
        raw_weapon = data.get("weapon")
        raw_item = data.get("item")
        return cls(
            rng=rng,
            turn=int(data.get("turn", 0)),
            actor=Snapshot.from_dict(raw_actor) if raw_actor is not None else None,
            target=Snapshot.from_dict(raw_target) if raw_target is not None else None,
            targets=tuple(Snapshot.from_dict(t) for t in data.get("targets", ())),
            weapon=dict(raw_weapon) if raw_weapon is not None else None,
            item=dict(raw_item) if raw_item is not None else None,
            ability_id=data.get("ability_id"),
            terrain_id=data.get("terrain_id"),
            stat_or_skill=data.get("stat_or_skill"),
            difficulty=int(data.get("difficulty", 10)),
            extra=dict(data.get("extra", {})),
        )


class _Ops:
    """Constructors for the closed set of effect ops (RULES_API.md §4)."""

    @staticmethod
    def damage(
        target: int,
        amount: float,
        kind: str = "physical",
        source: int | None = None,
        math: str = "",
    ) -> dict[str, Any]:
        """Take life from ``target``. ``math`` tells the log how ``amount`` came about."""
        op = {
            "op": "damage",
            "target": int(target),
            "amount": float(amount),
            "kind": str(kind),
            "source": int(source) if source is not None else None,
        }
        return {**op, "math": str(math)[:200]} if math else op

    @staticmethod
    def heal(target: int, amount: float, stat: str | None = None) -> dict[str, Any]:
        return {
            "op": "heal",
            "target": int(target),
            "amount": float(amount),
            "stat": str(stat) if stat is not None else None,
        }

    @staticmethod
    def mod_stat(target: int, stat: str, delta: float, duration: int = 0) -> dict[str, Any]:
        return {
            "op": "mod_stat",
            "target": int(target),
            "stat": str(stat),
            "delta": float(delta),
            "duration": int(duration),
        }

    @staticmethod
    def set_stat(target: int, stat: str, value: float) -> dict[str, Any]:
        return {"op": "set_stat", "target": int(target), "stat": str(stat), "value": float(value)}

    @staticmethod
    def add_status(
        target: int,
        status: str,
        turns: int,
        data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return {
            "op": "add_status",
            "target": int(target),
            "status": str(status),
            "turns": int(turns),
            "data": dict(data) if data is not None else {},
        }

    @staticmethod
    def remove_status(target: int, status: str) -> dict[str, Any]:
        return {"op": "remove_status", "target": int(target), "status": str(status)}

    @staticmethod
    def move(target: int, pos: tuple[int, int] | list[int]) -> dict[str, Any]:
        return {"op": "move", "target": int(target), "pos": [int(pos[0]), int(pos[1])]}

    @staticmethod
    def knockback(
        target: int,
        from_pos: tuple[int, int] | list[int],
        distance: int = 1,
    ) -> dict[str, Any]:
        return {
            "op": "knockback",
            "target": int(target),
            "from": [int(from_pos[0]), int(from_pos[1])],
            "distance": int(distance),
        }

    @staticmethod
    def spawn(
        template_id: str,
        pos: tuple[int, int] | list[int],
        faction: str | None = None,
    ) -> dict[str, Any]:
        return {
            "op": "spawn",
            "template_id": str(template_id),
            "pos": [int(pos[0]), int(pos[1])],
            "faction": str(faction) if faction is not None else None,
        }

    @staticmethod
    def destroy(target: int) -> dict[str, Any]:
        return {"op": "destroy", "target": int(target)}

    @staticmethod
    def give_item(
        target: int,
        template_id: str | None = None,
        item_id: int | None = None,
        count: int = 1,
    ) -> dict[str, Any]:
        return {
            "op": "give_item",
            "target": int(target),
            "template_id": str(template_id) if template_id is not None else None,
            "item_id": int(item_id) if item_id is not None else None,
            "count": int(count),
        }

    @staticmethod
    def take_item(
        target: int,
        template_id: str | None = None,
        item_id: int | None = None,
        count: int = 1,
    ) -> dict[str, Any]:
        return {
            "op": "take_item",
            "target": int(target),
            "template_id": str(template_id) if template_id is not None else None,
            "item_id": int(item_id) if item_id is not None else None,
            "count": int(count),
        }

    @staticmethod
    def set_state(target: int, key: str, value: Any) -> dict[str, Any]:
        return {"op": "set_state", "target": int(target), "key": str(key), "value": value}

    @staticmethod
    def grant_xp(target: int, amount: int) -> dict[str, Any]:
        return {"op": "grant_xp", "target": int(target), "amount": int(amount)}

    @staticmethod
    def piety(god_id: str, delta: int) -> dict[str, Any]:
        return {"op": "piety", "god_id": str(god_id), "delta": int(delta)}

    @staticmethod
    def reveal(
        pos: tuple[int, int] | list[int] | None = None,
        radius: int = 0,
        entity: int | None = None,
    ) -> dict[str, Any]:
        return {
            "op": "reveal",
            "pos": [int(pos[0]), int(pos[1])] if pos is not None else None,
            "radius": int(radius),
            "entity": int(entity) if entity is not None else None,
        }

    @staticmethod
    def message(text: str, importance: str = "normal") -> dict[str, Any]:
        return {"op": "message", "text": str(text)[:200], "importance": str(importance)}

    @staticmethod
    def chronicle(
        event_type: str,
        summary: str,
        weight: float = 0.5,
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        return {
            "op": "chronicle",
            "event_type": str(event_type),
            "summary": str(summary)[:200],
            "weight": float(weight),
            "tags": [str(t) for t in (tags or ())],
        }

    @staticmethod
    def noop() -> dict[str, Any]:
        return {"op": "noop"}


ops = _Ops()


def clamp(val: float, lo: float, hi: float) -> float:
    """Clamp ``val`` to ``[lo, hi]``."""
    return lo if val < lo else (hi if val > hi else val)


def chebyshev(a: tuple[int, int], b: tuple[int, int]) -> int:
    """Chebyshev (king's-move) distance between two 2D points."""
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]))


def manhattan(a: tuple[int, int], b: tuple[int, int]) -> int:
    """Manhattan distance between two 2D points."""
    return abs(a[0] - b[0]) + abs(a[1] - b[1])


def dice(rng: Rng, num: int, sides: int, bonus: int = 0) -> int:
    """Helper delegating to ``rng.roll``."""
    return rng.roll(num, sides, bonus)


def safe_floor(val: float) -> int:
    """Floor a finite float to int."""
    return int(math.floor(val))
