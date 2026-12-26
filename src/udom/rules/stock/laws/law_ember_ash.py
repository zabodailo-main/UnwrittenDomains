"""Starting law: The Law of Ember and Ash."""

from __future__ import annotations

from udom_api import Ctx, ops

LAW = {
    "id": "ember_ash",
    "title": "The Law of Ember and Ash",
    "text": "Steel kissed by fire remembers the forge.",
    "mechanics": "Weapons tagged 'fire' have a 25% chance to ignite targets on melee hit.",
    "god": None,
    "great": False,
    "hooks": {"melee": 60},
}


def melee(ctx: Ctx, result: list[dict]) -> list[dict]:
    target = ctx.target
    actor = ctx.actor
    if target is None or actor is None:
        return result
    if not any(op.get("op") == "damage" for op in result):
        return result
    main = actor.equipment.get("main_hand", {})
    if "fire" in main.get("tags", ()) and ctx.rng.randint(1, 4) == 1:
        return [*result, ops.add_status(target.id, "burning", 3, {"dmg": 3})]
    return result
