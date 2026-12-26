"""Starting law: The Law of Iron Momentum."""

from __future__ import annotations

from udom_api import Ctx, ops

LAW = {
    "id": "iron_momentum",
    "title": "The Law of Iron Momentum",
    "text": "A chain of blows lends weight to the blade.",
    "mechanics": "Every third kill grants a brief surge of +2 damage on melee hits.",
    "god": None,
    "great": False,
    "hooks": {"melee": 50},
}


def melee(ctx: Ctx, result: list[dict]) -> list[dict]:
    actor = ctx.actor
    target = ctx.target
    if actor is None or target is None:
        return result
    if not any(op.get("op") == "damage" for op in result):
        return result
    kills = int(actor.state.get("kills", 0))
    if kills > 0 and kills % 3 == 0:
        return [*result, ops.damage(target.id, 2, "physical", actor.id)]
    return result
