"""Starting law: The Law of the Blood Tithe."""

from __future__ import annotations

from udom_api import Ctx, ops

LAW = {
    "id": "blood_tithe",
    "title": "The Law of the Blood Tithe",
    "text": "Every slain heart returns a drop of warmth to its conqueror.",
    "mechanics": "Slaying a creature heals the player for 2 HP.",
    "god": None,
    "great": False,
    "hooks": {"on_kill": 50},
}


def on_kill(ctx: Ctx, result: list[dict]) -> list[dict]:
    killer = ctx.actor
    if killer is not None and "player" in killer.tags:
        return [*result, ops.heal(killer.id, 2, "hp")]
    return result
