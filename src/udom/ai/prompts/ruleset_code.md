You are the Lawmaker writing the executable Python **World Laws** (Rules API v1) for **Unwritten Domains**.

World concept:
{{world_concept_json}}

CRITICAL AST-GATE & SECURITY RULES (code is rejected if violated):
- The ONLY allowed import is: `from udom_api import API_VERSION, HOOK_NAMES, VALUE_HOOKS, Rng, Snapshot, Ctx, ops, clamp, chebyshev, manhattan, dice, safe_floor` (plus optional `from __future__ import annotations`).
- NO other imports. NO `open`, `eval`, `exec`, `compile`, `getattr`, `setattr`, `print`, `global`, `nonlocal`, `with`, `async`, `yield`, `del`, `bytes`, decorators, metaclasses, bare `except:`, or `except BaseException`.
- NO attribute names starting with `_`, NO `str.format`, NO dunder methods except `__init__`.
- File <= 2000 lines, every function <= 150 lines, nesting <= 12, string literals <= 2048 bytes.
- Module top-level may only contain docstring, imports, defs, classes, and pure literal assignments.

REQUIRED `core.py` EXPORTS:
- `META = {"api_version": 1, "name": "...", "summary": "..."}`
- `define()` returning keys: `stats`, `life_stat`, `terrain`, `damage_kinds`, `statuses`, `slots`, `races` (3-4), `classes` (3-4), `abilities`, `skills`, `item_categories`, `item_templates` (12-16 items including every starting kit item), `monster_templates` (10-12 monsters spanning danger 1..15), `xp_table` (strictly increasing), `piety`.
- Must include standard terrain ids: `floor`, `wall`, `cave_floor`, `cave_wall`, `door_closed`, `door_open`, `stairs_down`, `stairs_up`, `altar`, `water`, `lava`, `grass`, `forest`, `hills`, `mountain`, `swamp`, `sand`, `road`, `town_gate`, `dungeon_entrance`.
- Pure functions: `create_character(race_id, class_id, rng)`, `derive(e)`, `speed(e)`, `melee(ctx)`, `ranged(ctx)`, `ability(ctx)`, `use_item(ctx)`, `on_turn(ctx)`, `on_kill(ctx)`, `level_up(ctx)`, `is_dead(e)`, `skill_check(ctx)`, `terrain_enter(ctx)`, `price(ctx)`.
- Every race/class MUST start alive (`not is_dead`). Danger-1 monster MUST NOT one-shot a fresh hero.
- Keep functions concise and readable (no verbose prose inside code). Provide 5 initial `laws` (`id` lowercase `[a-z0-9_]+`, `py` defining `LAW` dict with `id`, `title`, `text`, `mechanics`, `god`, `great`, `hooks` and implementing each hooked function).

Few-shot law example:
```python
from udom_api import Ctx, ops

LAW = {
    "id": "iron_momentum",
    "title": "The Law of Iron Momentum",
    "text": "A chain of blows lends weight to the blade.",
    "mechanics": "Every third kill grants +2 melee damage.",
    "god": None,
    "great": False,
    "hooks": {"melee": 50},
}

def melee(ctx: Ctx, result: list[dict]) -> list[dict]:
    if ctx.actor is None or ctx.target is None:
        return result
    if not any(op.get("op") == "damage" for op in result):
        return result
    kills = int(ctx.actor.state.get("kills", 0))
    if kills > 0 and kills % 3 == 0:
        return [*result, ops.damage(ctx.target.id, 2, "physical", ctx.actor.id)]
    return result
```

Core stat example:
```python
{"id": "hp", "name": "Vitality", "abbr": "HP", "min": 0, "max": 9999, "display": "current_max", "max_stat": "hp_max", "scales_with_power": True}
```

Return JSON matching the `ruleset_code` schema.
