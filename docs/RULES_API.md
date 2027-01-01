# Rules API v1 and declarative World Laws

Generated rulesets are **declarative JSON data**. The game never executes AI-generated Python. Laws are interpreted in-process by `udom/rules/laws.py` on top of the trusted, bundled `udom/rules/stock/core.py`. This replaced the earlier Python-plus-`bwrap` design (see D-27 in `DECISIONS.md`), so it needs no OS sandbox and works the same on Linux, SteamOS and macOS.

## 1. Ruleset layout

```text
rules/v{N}/
├── content.json         # optional: themed names, descriptions, colors by stock id (D-29)
├── manifest.json        # {api_version, version, parent, created_by, files: {path: sha256}, laws: [...]}
└── laws/
    ├── law_<id>.json    # one law per file; a prayer adds, removes or replaces exactly one
    └── ...
```

**Why core and laws are separate.** The bundled core defines the *physics*: stats, races, classes, base combat, XP. Laws modify those base results through hooks.

## 2. Trust and validation

- Every law file must pass `validate_law_dict`. Unknown hooks, conditions and effect types are rejected, and numbers are range-checked.
- `verify_manifest` checks the SHA-256 of each listed file and rejects unlisted law files.
- Any `.py` file in a generated rules directory is rejected.

## 3. `core.py` contract

This is the interface of the trusted bundled core. Generated rulesets don't include a `core.py`.

```python
from udom_api import Rng, ops, Ctx, Snapshot

META = {"api_version": 1, "name": "...", "summary": "..."}

def define() -> dict:
    """Static world definition. Called once per rules version; cached."""
    return {
        "stats": [  # ordered; drives the status line
            {"id": "str", "name": "Strength", "abbr": "St", "min": 1, "max": 99,
             "display": "value", "scales_with_power": True},
            {"id": "hp", "name": "Vitality", "abbr": "HP", "min": 0, "max": 9999,
             "display": "current_max", "max_stat": "hp_max", "scales_with_power": True},
        ],
        "life_stat": "hp",                 # used by default is_dead and by bots
        "terrain": [{"id": "floor", "glyph": ".", "color": "grey", "passable": True,
                     "transparent": True, "move_cost": 100, "tags": []}],
        "damage_kinds": ["physical", "fire", ...],
        "statuses": [{"id": "poisoned", "name": "Poisoned", "max_turns": 50, "tags": ["harmful"]}],
        "slots": ["head", "body", "main_hand", "off_hand", "ring_l", "ring_r", "neck", "feet", "missile", "ranged"],
        "races": [{"id", "name", "desc", "stat_mods": {...}, "traits": [...]}],
        "classes": [{"id", "name", "desc", "stat_mods", "starting_kit": [...], "abilities": [...]}],
        "abilities": [{"id", "name", "cost": {"stat": "pp", "amount": 5}, "targeting": "self|adjacent|ray|ball|any_visible", "range": 6, "radius": 0}],
        "skills": [{"id", "name", "governing_stat", "desc"}],  # from `engine/skills.py`
        "item_categories": [...], "item_templates": [...], "monster_templates": [...],
        "xp_table": [0, 20, 50, ...],
        "piety": {"min": -100, "max": 100, "prayer_timeout": 500},
    }

def create_character(race_id: str, class_id: str, rng: Rng) -> dict: ...  # → {"stats", "inventory", "state", "abilities"}
def derive(e: Snapshot) -> dict: ...               # derived numbers (to_hit, defense, speed, ...) – pure
def speed(e: Snapshot) -> int: ...                 # energy gained per tick (100 = normal)
def melee(ctx: Ctx) -> list: ...                   # ctx.actor, ctx.target, ctx.weapon → ops
def ranged(ctx: Ctx) -> list: ...
def ability(ctx: Ctx) -> list: ...                 # ctx.ability_id, ctx.targets
def use_item(ctx: Ctx) -> list: ...
def on_turn(ctx: Ctx) -> list: ...                 # regen, statuses ticking
def on_kill(ctx: Ctx) -> list: ...                 # XP, gold (see below)
def level_up(ctx: Ctx) -> list: ...
def is_dead(e: Snapshot) -> bool: ...
def skill_check(ctx: Ctx) -> dict: ...             # ctx.stat_or_skill (id or name), ctx.difficulty → {"success": bool, "margin": int}; "luck": text if a trick helped
def terrain_enter(ctx: Ctx) -> list: ...           # e.g. lava damage
def price(ctx: Ctx) -> int: ...                    # shops
```

- All functions are **pure**. They take snapshots, which are frozen JSON-like views of the involved entities and local context, and return values or **op lists**.
- Randomness is only available as `ctx.rng`, seeded by the engine for each call.

## 4. Effect ops (closed set, applied by the engine)

| Op | Fields |
|---|---|
| `damage` | target, amount, kind, source, math (optional; how the amount came about, shown in the log with the health left) |
| `heal` | target, amount, stat (default life_stat) |
| `mod_stat` | target, stat, delta, duration (0 = permanent) |
| `set_stat` | target, stat, value |
| `add_status` / `remove_status` | target, status, turns, data |
| `move` | target, pos (validated: passable, within range rules) |
| `knockback` | target, from, distance |
| `spawn` | template_id, pos, faction |
| `destroy` | target |
| `give_item` / `take_item` | target, template_id or item id, count |
| `set_state` | target, key, value (JSON) |
| `grant_xp` | target, amount |
| `piety` | god_id, delta |
| `reveal` | area or entity |
| `message` | text (≤ 200 chars), importance |
| `chronicle` | event_type, summary (feeds the story engine) |
| `noop` | — |

- The engine validates every op: entities exist, values are numeric, within limits, and so on.
- An invalid op is **dropped and logged**. Repeated invalid ops count against the ruleset in the sim and contract tests.

## 5. Law files (`laws/law_<id>.json`)

```json
{
  "id": "blood_tithe",
  "title": "The Law of the Blood Tithe",
  "text": "Every slain heart returns a drop of warmth to its conqueror.",
  "mechanics": "Slaying a creature heals the player for 2 HP.",
  "god": null,
  "great": false,
  "rules": [
    {
      "hook": "on_kill",
      "priority": 50,
      "when": {"actor_has_tag": "player"},
      "effect": {"type": "heal", "who": "actor", "stat": "hp", "amount": 2}
    }
  ]
}
```

- A law has 1–6 `rules`. `great` laws can't be removed by prayer.
- `when` is optional, and all of its conditions must match. The allowed keys are `VALID_WHEN_KEYS` in `laws.py`.
- Rules run in `priority` order (0–100, default 50), with ties broken by law id and then rule order.

| Hooks | Allowed effect types |
|---|---|
| `melee`, `ranged`, `ability`, `use_item`, `on_turn`, `on_kill`, `level_up`, `terrain_enter` | `damage`, `heal`, `mod_stat`, `add_status`, `remove_status`, `grant_xp`, `message` |
| `speed`, `price` | `add_value`, `mult_value` |
| `skill_check` | `skill_bonus` |
| `derive` | `derive_add` |

A positive `gold` `mod_stat` for the hero from `on_kill` lands on the floor as a pile (D-45). `price` is what merchants ask. What they pay is an engine formula that stays below it (D-46).

## 6. When laws are validated

| Path | Checks |
|---|---|
| Genesis (in game) | law schema, then contract suite |
| Prayer | patch guardrails, law schema, then contract suite |
| Loading a generated ruleset | manifest hashes, then law schema |

`validate_generated_ruleset` can also run balance simulations (BALANCE.md §4). In-game genesis and prayer currently skip that step to keep waiting times short.

## 7. Contract tests (summary)

1. `define()` validates against `schemas/define.schema.json`. All ids are unique, and all references resolve: race and class stats exist, kit templates exist.
2. Every core function exists and accepts the documented arguments.
3. **Fuzzing:** 10k random snapshots per function. No exceptions, returns well-formed ops, finishes within the time limit.
4. **Determinism:** the same seed gives the same output.
5. **Sanity:** a fresh character of every race/class pair is alive. Death is reachable in combat against a danger-matching monster but doesn't happen in a single typical hit at full health (configurable). XP increases monotonically.
6. Laws: hooks exist, priorities are valid, and the result stays well-formed after chaining.
