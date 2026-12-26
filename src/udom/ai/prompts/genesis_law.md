Write ONE bespoke starting World Law for **Unwritten Domains** matching the `law_patch` JSON schema (`action` must be `"add"`).

World concept:
{{world_concept_json}}

Law slot: {{law_slot}}
Existing law IDs (do NOT duplicate these): {{existing_laws}}

CRITICAL AST-GATE RULES (code is rejected if violated):
- Import ONLY from `udom_api` (optional `from __future__ import annotations`).
- NO other imports, NO `open`, `eval`, `exec`, `getattr`, `setattr`, `print`, `global`, `with`, `async`, `yield`, decorators, or leading-underscore attributes.
- Keep it under 35 lines. Define `LAW = {"id": ..., "title": ..., "text": ..., "mechanics": ..., "god": None, "great": False, "hooks": {...}}` and implement each hook (`melee`, `ranged`, `on_turn`, `on_kill`, `speed`, `derive`, `terrain_enter`, `price`).

Example:
```python
from udom_api import Ctx, ops

LAW = {
    "id": "salt_oath",
    "title": "The Law of the Salt Oath",
    "text": "Tide-sworn strikes bite deeper when blood is spilled.",
    "mechanics": "Adds +1 cold damage on damaging melee hits.",
    "god": None,
    "great": False,
    "hooks": {"melee": 55},
}

def melee(ctx: Ctx, result: list[dict]) -> list[dict]:
    if ctx.actor is None or ctx.target is None:
        return result
    if not any(op.get("op") == "damage" for op in result):
        return result
    return [*result, ops.damage(ctx.target.id, 1, "cold", ctx.actor.id)]
```

Return JSON matching `law_patch`.
