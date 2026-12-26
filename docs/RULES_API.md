# Rules API v1 and sandbox

Generated rulesets are **untrusted Python code**. They implement this contract and run **only** inside the bwrap sandbox. The one exception is the trusted stock ruleset, which may also run in-process.

## 1. Ruleset layout

```text
rules/v{N}/
├── manifest.json      # {api_version, version, parent, created_by: genesis|prayer|stock, files: {path: sha256}, laws: [...]}
├── core.py            # fixed at genesis; never patched by prayer
└── laws/
    ├── law_<id>.py    # one law per file; prayers add/remove/replace exactly one of these
    └── ...
```

**Why core and laws are separate.** Core defines the world's *physics*: stats, races, classes, base combat, XP. Laws are **hook plug-ins** that modify those base results. "One law per prayer" then becomes a structural rule that can be enforced: a patch touches exactly one file in `laws/`.

## 2. Allowed imports and language subset

- The only allowed import is `from udom_api import ...`. Inside the sandbox this module is a copy of `udom/rules/api.py`.
- **Disallowed** (AST gate):
  - `import` of anything else
  - attribute names starting with `_`
  - `exec`, `eval`, `compile`, `open`, `getattr`, `setattr`, `delattr`, `globals`, `locals`, `vars`, `__import__`, `type` with 3 args, `breakpoint`, `input`, `print`
  - `global`, `nonlocal`, `lambda` with defaults over a size limit, `async`, `await`, `yield`, `try` around bare `BaseException`
  - class definitions with metaclasses, decorators other than those exported by `udom_api`
  - string literals > 2 KB
  - files > 2,000 lines, functions > 150 lines
- **Allowed:** functions, plain classes (no dunder methods other than `__init__`), comprehensions, `math`-like helpers exported by `udom_api`, dicts, lists, tuples, sets, f-strings.
- Module-level code may contain only definitions and constant assignments.

The AST gate is **defense in depth**. The security boundary is the sandbox (§6).

## 3. `core.py` contract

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
        "slots": ["head", "body", "main_hand", "off_hand", "ring_l", "ring_r", "neck", "feet", "missile"],
        "races": [{"id", "name", "desc", "stat_mods": {...}, "traits": [...]}],
        "classes": [{"id", "name", "desc", "stat_mods", "starting_kit": [...], "abilities": [...]}],
        "abilities": [{"id", "name", "cost": {"stat": "pp", "amount": 5}, "targeting": "self|adjacent|ray|ball|any_visible", "range": 6, "radius": 0}],
        "skills": [{"id", "name", "governing_stat"}],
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
def on_kill(ctx: Ctx) -> list: ...                 # XP, drops
def level_up(ctx: Ctx) -> list: ...
def is_dead(e: Snapshot) -> bool: ...
def skill_check(ctx: Ctx) -> dict: ...             # ctx.stat_or_skill, ctx.difficulty → {"success": bool, "margin": int}
def terrain_enter(ctx: Ctx) -> list: ...           # e.g. lava damage
def price(ctx: Ctx) -> int: ...                    # shops
```

- All functions are **pure**. They take snapshots, which are frozen JSON-like views of the involved entities and local context, and return values or **op lists**.
- Randomness is only available as `ctx.rng`, seeded by the engine for each call.

## 4. Effect ops (closed set, applied by the engine)

| Op | Fields |
|---|---|
| `damage` | target, amount, kind, source |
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

## 5. Law modules (`laws/law_<id>.py`)

```python
from udom_api import ops, Ctx

LAW = {
    "id": "blood_moon",
    "title": "The Law of the Blood Moon",
    "text": "When the moon bleeds, the dead do not rest.",   # in-world Codex text
    "mechanics": "Every 1000 turns for 100 turns, slain humanoids rise as zombies.",  # plain summary
    "god": "vael",            # patron god (optional)
    "great": False,           # great laws cannot be removed by prayer
    "hooks": {"on_kill": 50, "on_turn": 50},   # hook name → priority (lower runs first)
}

def on_kill(ctx: Ctx, result: list) -> list:
    """Receives the op list produced so far; returns the modified/extended list."""
    ...
```

- Hook names are the core function names: `derive`, `speed`, `melee`, `ranged`, `ability`, `use_item`, `on_turn`, `on_kill`, `level_up`, `skill_check`, `terrain_enter`, `price`.
- For value-returning hooks (`derive`, `speed`, `skill_check`, `price`), the law receives the value and returns a modified value.
- Laws run in priority order, ties broken by law id.

## 6. Sandbox

**Process model.** There is one persistent worker per active rules version, plus separate short-lived batch workers for simulations.

**Launch** (verified flags exist in bubblewrap 0.12.0 on this machine; the exact bind set is finalised in spike M0.6):

```text
bwrap --unshare-all --die-with-parent --new-session --clearenv \
      --ro-bind /usr /usr  (+ symlinks / ro-binds for /lib, /lib64, /bin as the distro requires)
      --ro-bind <python stdlib + udom_api + worker> /opt/udom \
      --ro-bind <rules/vN> /rules \
      --proc /proc --dev /dev --tmpfs /tmp \
      --chdir /tmp \
      python3 -I -S /opt/udom/worker.py
```

- **rlimits** are set in the child before exec: `RLIMIT_CPU`, `RLIMIT_AS` (e.g. 512 MB), `RLIMIT_NPROC` (small), `RLIMIT_FSIZE = 0`, `RLIMIT_NOFILE` (small).
- **Per-call timeout:** the engine kills and restarts the worker if a call exceeds its limit (default 200 ms, 30 s for sim batches). A call that times out counts as a contract failure.
- **Protocol:** NDJSON over stdin/stdout.
  - `{"id", "fn", "args", "seed"}` → `{"id", "ok": true, "result"}` or `{"id", "ok": false, "error", "trace"}`.
  - stderr is captured and size-capped.
- **Fail closed:** no working bwrap means no generated rules (see M2.8).

## 7. Contract tests (summary)

1. `define()` validates against `schemas/define.schema.json`. All ids are unique, and all references resolve: race and class stats exist, kit templates exist.
2. Every core function exists and accepts the documented arguments.
3. **Fuzzing:** 10k random snapshots per function. No exceptions, returns well-formed ops, finishes within the time limit.
4. **Determinism:** the same seed gives the same output.
5. **Sanity:** a fresh character of every race/class pair is alive. Death is reachable in combat against a danger-matching monster but doesn't happen in a single typical hit at full health (configurable). XP increases monotonically.
6. Laws: hooks exist, priorities are valid, and the result stays well-formed after chaining.
7. Laws and `core.py` both pass the AST gate.
