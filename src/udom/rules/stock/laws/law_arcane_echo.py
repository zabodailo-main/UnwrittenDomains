"""Starting law: The Law of Arcane Echo."""

from __future__ import annotations

from udom_api import Ctx, ops

LAW = {
    "id": "arcane_echo",
    "title": "The Law of Arcane Echo",
    "text": "A keen mind draws back stray sparks from every spell.",
    "mechanics": "Casting an ability has a 20% chance to refund 1 PP.",
    "god": None,
    "great": False,
    "hooks": {"ability": 50},
}


def ability(ctx: Ctx, result: list[dict]) -> list[dict]:
    actor = ctx.actor
    if actor is None or actor.stat("int", 0) < 12:
        return result
    if ctx.rng.randint(1, 5) == 1:
        return [*result, ops.heal(actor.id, 1, "pp")]
    return result
