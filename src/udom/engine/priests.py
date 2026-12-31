"""Priests: one beside every altar, serving one god and selling scrolls, potions and books."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from udom.engine import trade
from udom.engine.rng import Rng, derive_seed
from udom.gods.pantheon import get_god, opposed_gods, priest_god

if TYPE_CHECKING:
    from udom.engine.entities import Entity
    from udom.engine.game import GameState
    from udom.engine.level import Level

_AROUND = ((1, 0), (-1, 0), (1, 1), (-1, 1), (1, -1), (-1, -1), (0, 1), (0, -1))
_RING = ((0, -1), (1, -1), (1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1))
_REACH = 2  # A priest stands at most so far from the altar.


def is_priest(actor: Entity) -> bool:
    return "priest" in actor.tags


def god_of(state: GameState, actor: Entity | None) -> dict[str, Any] | None:
    """Return the god a priest serves, or ``None`` for others and in a world without gods."""
    if actor is None or not is_priest(actor):
        return None
    god = get_god(state.pantheon, str(actor.state.get("god_id", "")))
    if god is None and state.pantheon and actor.state.get("altar"):
        god = priest_god(state.pantheon, state.seed, *actor.state["altar"])
        actor.state["god_id"] = str(god["id"])
    return god


def shunned_gods(state: GameState, actor: Entity | None) -> list[dict[str, Any]]:
    """Return the gods this person refuses to talk about."""
    god = god_of(state, actor)
    if god is None:
        return []
    ids = opposed_gods(state.pantheon, str(god["id"]))
    return [g for g in state.pantheon if g["id"] in ids]


def ensure_priests(state: GameState, level: Level, rules_def: dict[str, Any]) -> None:
    """Post a priest beside every altar that never had one, and bring them goods."""
    for idx, tid in enumerate(level.terrain):
        x, y = idx % level.width, idx // level.width
        if tid == "altar" and [x, y] not in level.priests:
            spot = _spot(state, level, x, y, rules_def)
            if spot is not None:
                level.priests.append([x, y])
                _post(state, level, (x, y), spot, rules_def)
    if state.entities.get(state.player_id) is None:
        return  # The first ones get their goods when there is a hero.
    for actor in state.entities.actors_on(level.id):
        if is_priest(actor) and "stocked" not in actor.state:
            trade.restock(state, actor, level.danger, rules_def)


def _spot(
    state: GameState, level: Level, x: int, y: int, rules_def: dict[str, Any]
) -> tuple[int, int] | None:
    """Return a free tile near the altar where nobody has to pass."""
    terrain = {t["id"]: t for t in rules_def.get("terrain", ())}

    def _open(tx: int, ty: int) -> bool:
        return level.in_bounds(tx, ty) and (
            bool(terrain.get(level.tile_at(tx, ty), {}).get("passable"))
            or level.tile_at(tx, ty).startswith("door")
        )

    def _fits(tx: int, ty: int) -> bool:
        tile = level.tile_at(tx, ty) if level.in_bounds(tx, ty) else ""
        return (
            _open(tx, ty)
            and tile not in ("altar", "road")
            and not tile.startswith("door")
            and "hazard" not in terrain[tile].get("tags", ())
            and level.exit_at(tx, ty) is None
            and (tx, ty) not in (level.crossroads, level.hub)
            and state.entities.actor_at(level.id, tx, ty) is None
            and not state.entities.at(level.id, tx, ty, kind="item")
        )

    def _in_the_way(tx: int, ty: int) -> bool:
        """Whether the tiles around this one only hang together through it."""
        ring = [_open(tx + dx, ty + dy) for dx, dy in _RING]
        gaps = sum(ring[i] and not ring[i - 1] for i in range(len(ring)))
        return gaps > 1

    near = [(x + dx, y + dy) for dx, dy in _AROUND]
    far = [
        (x + dx, y + dy)
        for dy in range(-_REACH, _REACH + 1)
        for dx in range(-_REACH, _REACH + 1)
        if max(abs(dx), abs(dy)) == _REACH
    ]
    return next((p for p in (*near, *far) if _fits(*p) and not _in_the_way(*p)), None)


def _post(
    state: GameState,
    level: Level,
    altar: tuple[int, int],
    spot: tuple[int, int],
    rules_def: dict[str, Any],
) -> None:
    from udom.gen.fallback.names import npc_name

    rng = Rng(derive_seed(state.seed, f"{level.id}:priest:{altar[0]},{altar[1]}"))
    names = list(rules_def.get("places", {}).get("first_names") or ())
    used = {e.name.split()[0] for e in state.entities.actors_on(level.id) if "npc" in e.tags}
    state.entities.create(
        "actor",
        npc_name(rng, "Priest", [n for n in names if n not in used] or names or None),
        "t",
        "white",
        pos=(level.id, *spot),
        template_id="npc_priest",
        tags={"npc", "peaceful", "merchant", "priest"},
        stats={"hp": 30.0, "hp_max": 30.0, "str": 8.0, "dex": 8.0, "cha": 12.0, "level": 1.0},
        state={"altar": [level.id, *altar]},
        faction="peaceful",
        ai="peaceful",
    )
