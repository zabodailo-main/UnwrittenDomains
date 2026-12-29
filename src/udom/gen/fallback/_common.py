"""Shared deterministic spawning helpers for fallback level generators."""

from __future__ import annotations

from typing import Any

from udom.engine.entities import Entity, EntityStore
from udom.engine.level import Level
from udom.engine.rng import Rng


def carve_corridor(
    level: Level,
    a: tuple[int, int],
    b: tuple[int, int],
    floor_id: str,
    rng: Rng,
) -> None:
    """Carve an L-shaped corridor between two coordinates."""
    x0, y0 = a
    x1, y1 = b
    if rng.randint(0, 1) == 0:
        _h_line(level, x0, x1, y0, floor_id)
        _v_line(level, y0, y1, x1, floor_id)
    else:
        _v_line(level, y0, y1, x0, floor_id)
        _h_line(level, x0, x1, y1, floor_id)


def _h_line(level: Level, x0: int, x1: int, y: int, floor_id: str) -> None:
    for x in range(min(x0, x1), max(x0, x1) + 1):
        if 1 <= x < level.width - 1 and 1 <= y < level.height - 1:
            level.set_tile(x, y, floor_id)


def _v_line(level: Level, y0: int, y1: int, x: int, floor_id: str) -> None:
    for y in range(min(y0, y1), max(y0, y1) + 1):
        if 1 <= x < level.width - 1 and 1 <= y < level.height - 1:
            level.set_tile(x, y, floor_id)


def spawn_entity_from_template(
    store: EntityStore,
    kind: str,
    tpl: dict[str, Any],
    level_id: str,
    x: int,
    y: int,
) -> Entity:
    """Instantiate an actor or item entity from a ruleset template."""
    return store.create(
        kind,  # type: ignore[arg-type]
        str(tpl["name"]),
        str(tpl.get("glyph", "m" if kind == "actor" else "?")),
        str(tpl.get("color", "white")),
        pos=(level_id, x, y),
        template_id=str(tpl["id"]),
        tags=set(tpl.get("tags", ())),
        stats={k: float(v) for k, v in tpl.get("stats", {}).items()},
        state=dict(tpl.get("state", {})),
        faction=tpl.get("faction", "hostile" if kind == "actor" else None),
        ai=tpl.get("ai", "chase" if kind == "actor" else None),
    )


def populate_level(
    level: Level,
    store: EntityStore,
    rules_def: dict[str, Any],
    rng: Rng,
    *,
    floor_ids: set[str],
    exclude: set[tuple[int, int]],
    monster_count: int = 8,
    item_count: int = 6,
) -> None:
    """Scatter danger-appropriate monsters and items on open floor tiles."""
    candidates = [
        (x, y)
        for y in range(1, level.height - 1)
        for x in range(1, level.width - 1)
        if level.tile_at(x, y) in floor_ids and (x, y) not in exclude
    ]
    if not candidates:
        return
    rng.shuffle(candidates)

    templates = list(rules_def.get("monster_templates", ()))
    # Deeper than the strongest monster, that one's floor is the measure.
    danger = min(level.danger, max((m.get("danger", 1) for m in templates), default=1))
    monsters = [m for m in templates if abs(m.get("danger", 1) - danger) <= 2] or templates

    items = list(rules_def.get("item_templates", ()))
    idx = 0
    for _ in range(monster_count):
        if not monsters or idx >= len(candidates):
            break
        x, y = candidates[idx]
        idx += 1
        tpl = rng.choice(monsters)
        spawn_entity_from_template(store, "actor", tpl, level.id, x, y)

    for _ in range(item_count):
        if not items or idx >= len(candidates):
            break
        x, y = candidates[idx]
        idx += 1
        tpl = rng.choice(items)
        spawn_entity_from_template(store, "item", tpl, level.id, x, y)
