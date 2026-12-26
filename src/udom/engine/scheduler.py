"""Energy-based speed turn scheduler."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from udom.engine.entities import Entity

ACTION_COST = 100


def grant_energy(actors: Iterable[Entity], speeds: Mapping[int, int]) -> None:
    """Grant one tick of energy to each actor using its current speed."""
    for actor in actors:
        speed = int(speeds.get(actor.id, ACTION_COST))
        actor.energy += max(1, speed)


def next_ready(actors: Iterable[Entity], threshold: int = ACTION_COST) -> Entity | None:
    """Return the ready actor with highest energy (ties broken by lowest ``id``)."""
    best: Entity | None = None
    for actor in actors:
        if actor.energy < threshold:
            continue
        if (
            best is None
            or actor.energy > best.energy
            or (actor.energy == best.energy and actor.id < best.id)
        ):
            best = actor
    return best


def spend_energy(actor: Entity, cost: int = ACTION_COST) -> None:
    """Deduct ``cost`` energy from ``actor`` after performing an action."""
    actor.energy -= max(0, cost)


def advance_until_ready(
    actors: list[Entity],
    speeds: Mapping[int, int],
    *,
    threshold: int = ACTION_COST,
    max_ticks: int = 1000,
) -> Entity | None:
    """Tick energy until at least one actor reaches ``threshold``."""
    if not actors:
        return None
    for _ in range(max_ticks):
        ready = next_ready(actors, threshold=threshold)
        if ready is not None:
            return ready
        grant_energy(actors, speeds)
    return next_ready(actors, threshold=threshold)
