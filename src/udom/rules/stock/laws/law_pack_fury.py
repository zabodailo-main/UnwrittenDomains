"""Starting law: The Law of Pack Fury."""

from __future__ import annotations

from udom_api import Ctx, ops

LAW = {
    "id": "pack_fury",
    "title": "The Law of Pack Fury",
    "text": "Beasts that hunt together bite deeper.",
    "mechanics": "Pack creatures gain +1 melee damage when their HP is above half.",
    "god": None,
    "great": True,
    "hooks": {"melee": 40},
}


def melee(ctx: Ctx, result: list[dict]) -> list[dict]:
    actor = ctx.actor
    target = ctx.target
    if actor is None or target is None:
        return result
    if actor.has_tag("pack") and actor.stat("hp", 0) > actor.stat("hp_max", 1) * 0.5:
        if any(op.get("op") == "damage" for op in result):
            return [*result, ops.damage(target.id, 1, "physical", actor.id)]
    return result
