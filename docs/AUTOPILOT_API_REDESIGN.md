# Autopilot API Redesign — Task Specification & Agent Handoff

> **Status:** Phases 1 (**D-77**) and 2 (**D-78**) done. Phase 3 not started.
> **Written:** 2026-12-29 (after **D-76**).
> **Repo:** `UnwrittenDomains` (`udom`), branch `main`.
> **Purpose:** Self-contained design & implementation brief so another AI coding agent (e.g., on macOS) can pick up this task cold without prior conversation context.

---

## 1. Problem Statement & Observed Failure

During live play on **Bunker Meridian (D2)** (`T:1837`, `HP:125/125`, no hostiles visible, one visible floor item `?` — *Radar Pulse Beacon (Reveal r12)* — in a connected room north of `@`), the player typed in GM chat:

```text
You: pick up everything here
GM: Picking up all the items around you.
[Sys] The local model couldn't turn that into an action. Asking gemini-4-hydrogen-low.
GM: Heading over to pick up the Radar Pulse Beacon (Reveal r12).
[Sys] Autopilot could not carry out that order from here.
```

Both the local model (`phi4-mini:latest`) and the fallback cloud model (`gemini-4-hydrogen-low`) understood the player's intent, yet the autopilot silently rejected the order and gave zero actionable diagnostic feedback.

---

## 2. Verified Root Causes (Exact Files & Symbols)

All five causes below were verified directly in the repository source:

1. **No multi-item `loot` / `pickup_all` verb.**
   - `src/udom/ai/schemas/gm_chat.schema.json` (lines 12–40) defines whole-job verbs for `sell_all`, `go_to_exit`, and `climb_to_surface`, but **none for sweeping/picking up nearby floor items**.
   - Local `phi4-mini` had no single verb matching `"pick up everything here"`, produced prose with no valid order, and triggered handover.

2. **Field-name inconsistency trap (`target` vs `item_id`).**
   - In `src/udom/gm/autopilot.py` (`_validate_step()`), `equip`, `unequip`, `drop`, and `use` call `_item_id_arg(raw)`, which accepts either `item_id` or `target`.
   - `pickup` (around lines 789–799) **only** reads `raw.get("target")` (or `raw.get("pos")`).
   - If a model emits `{"action": "pickup", "item_id": <id>}` (or omits `target`), `_validate_step()` silently returns `None`.

3. **Silent opaque rejection (no error reason or self-repair).**
   - `order_from_ai()` returns `Order | None`, discarding *why* validation failed.
   - `src/udom/ui/views/gm_chat.py` (around lines 1705–1711) turns every `None` into the same generic message:
     `"Autopilot could not carry out that order from here."`
   - Neither the player nor the model learns whether the problem was a wrong field name, missing/stale entity ID, non-visible item, or blocked path.

4. **Strict-FOV blindness & container side-effects.**
   - `in_sight()` (`src/udom/gm/autopilot.py`, lines 351–374) and `pickup` validation only check `_visible(state, "item")` (current FOV). Items sitting on **remembered** floor tiles (`level.memory`) of the current level vanish from the targetable set as soon as the hero steps around a pillar.
   - Stepping on a container (`&`) spawns new loot entities whose IDs did not exist when the AI built an upfront `sequence` of `pickup` actions.

5. **Overloaded flat schema competing with chat/lore/art/god_ops.**
   - `src/udom/ai/schemas/gm_chat.schema.json` bundles **27 autopilot action verbs** and ~14 overlapping optional arguments into one flat object alongside `reply`, `reasoning`, `illustration`, `new_lore`, and `god_ops`.
   - Small local models and fast cloud models routinely drop or mismatch fields when action parsing competes with narration and lore generation.

---

## 3. Target Architecture: Simple `AI <-> Game` Autopilot API

**Core principle:**
> The AI decides ***intent*** (high-level goal + optional filter/scope).
> Deterministic Python owns ***tactics*** (Dijkstra pathfinding, entity/slot lookup, container opening & re-looting, door opening, hazard avoidance, turn loops, and stop conditions).

### 3.1 Compact Orthogonal Command Set

Replace the 27 overlapping flat verbs (while keeping backward-compatible aliases for legacy names/fields during migration) with ~10 orthogonal goal commands:

| Command | Arguments | Deterministic Engine Behavior |
|---|---|---|
| `move` | `to` (entity id, name, or `[x,y]`) **or** `direction` + `steps?`, `ignore_enemies?` | Dijkstra pathing over known walkable tiles, opens closed doors, avoids hazards |
| `explore` | `direction?`, `ignore_enemies?` | Frontier search toward nearest unseen tile; stops on foes/items/landmarks |
| `loot` | `target?` (id/name/pos), `filter?` (`"all"`, kind, or item name), `scope?` (`"here"\|"visible"\|"floor"`), `ignore_enemies?` | Nearest-first sweep across matching floor items, gold, and containers; **re-scans tile after opening a container** to pick up spilled loot |
| `item` | `op` (`"equip"\|"unequip"\|"use"\|"drop"`), `ref` (id, name, or slot) | Fuzzy ID/name/slot resolution, logs stat recalculation delta |
| `combat` | `op` (`"attack"\|"shoot"\|"ability"`), `target` (id/name/pos), `using?` | Auto-uses equipped launcher+ammo if `using` omitted; respects range/LOS |
| `trade` | `op` (`"buy"\|"sell"`), `items?` / `only?` / `except?`, `ignore_enemies?` | Walks to nearest known merchant; confirms bulk sells before executing |
| `travel` | `op` (`"descend"\|"ascend"\|"exit"\|"surface"`), `ignore_enemies?` | Finds known stairs/entrance and transitions (`surface` climbs multiple floors) |
| `rest` | `op` (`"wait"\|"sleep"\|"drink"`), `turns?` | Waterskin / adjacent water drinking, safe wait/sleep loop |
| `altar` | `op` (`"sacrifice"\|"swear_patron"\|"convert"\|"desecrate"`), `god_id?`, `item_id?` | Walks to visible altar if needed, applies piety/altar action |
| `train` | `op` (`"stat"\|"skill"`), `target` (stat/skill id) | Spends pending level-up stat/skill points |
| `seq` | `steps: [...]` (up to 20 commands) | Runs commands in order; aborts cleanly on danger, damage, or keypress |

### 3.2 Forgiving Normalization & Structured Validation (`OrderResult`)

- **One shared entity resolver:** `resolve_entity(state, ref, kinds=..., include_remembered=...)` accepts `target`, `item_id`, `id`, `name` (case-insensitive exact/unique-substring), or `[x, y]` across **every** command.
- **Return `(order, error)` instead of `Order | None`:**
  ```python
  @dataclass(frozen=True)
  class OrderError:
      code: str      # e.g. "missing_target", "item_not_found", "unreachable", "unknown_action"
      reason: str    # short human-readable explanation
      hint: str = "" # valid candidate ids/names or next step
  ```
- **Example error surfaced to UI and/or self-repair:**
  `"item_not_found: id=42; visible items are [id=87 'Radar Pulse Beacon' at [31,14], reachable=true]"`
- **1-shot self-repair retry:** On validation failure from an LLM response, retry once with a minimal repair prompt containing the rejected JSON + the 1-line `OrderError` (cheap, ~150–300 tokens) before giving up or falling back to cloud. If still invalid, print the **specific** `reason` + `hint` in GM chat instead of a vague fallback string.

### 3.3 Compact Typed Observation Block

Improve the structured snapshot sent to the GM in `src/udom/gm/chat.py` (including `_compact_context_for_local()`):

- `floor_items`: `[{id, name, pos, dist, dir, visible, reachable, container?}]`
  - Include floor items on **remembered** tiles of the current level (`visible: false`), not just strict FOV.
  - Mark `reachable: bool` from `_paths()` so the model never promises unreachable items.
- Keep `enemies`, `merchants`, `exits`, `inventory`, `equipped`, and `alerts` (low HP/needs, active afflictions, pending level-up) concise and keyed by exact IDs.

### 3.4 Structured Execution Report

When an autopilot run finishes or stops, return a deterministic outcome dict so the UI/chat reports verified game state rather than asking the LLM to guess:

```python
{
    "status": "done" | "stopped" | "failed",
    "reason": "completed" | "hostile_spotted" | "took_damage" | "blocked" | "user_interrupt" | ...,
    "turns": int,
    "gained_items": list[str],
    "hp_delta": int,
    "spotted": list[str],
}
```

### 3.5 Zero-Token Fast-Path & Local-Model Action Router

- **Deterministic fast-path (0 ms, 0 tokens):** Parse unambiguous imperatives directly in Python before calling any LLM (extend existing direct parser in `src/udom/gm/autopilot.py`):
  - `"pick up everything [here]"`, `"loot [all|everything|here|visible|room|floor]"`, `"grab all"`, `"collect everything"` -> `Order("loot", ...)`
  - Keep existing fast-paths for directions, drink, wait, sleep, climb out, etc.
- **Action-only prompt for small local models:** When `is_local_model(active_model)` and `looks_like_order(msg)`, run a tiny strict JSON command-only call (no `new_lore`, `illustration`, `god_ops`, or storytelling prose) so `phi4-mini` achieves high first-try accuracy.

---

## 4. Recommended Phased Implementation Plan

### Phase 1 — High-Impact Fix (Do First, Minimal Blast Radius)
1. **Add `loot` / `pickup_all` order** in `src/udom/gm/autopilot.py`:
   - Supports `scope` (`here` / `visible` / `floor` defaulting to `visible`, falling back to remembered items on current floor if `floor` requested or nothing in current FOV).
   - Supports `filter` (`all`, item kind, or substring name match).
   - Loops nearest-first using `_paths()` Dijkstra; handles gold/containers by stepping onto them and **re-scanning the tile** for newly spawned loot.
   - Stops cleanly on newly spotted hostile (unless `ignore_enemies: true`), damage taken, or any keypress.
2. **Fix `pickup` field mismatch:** Use `_item_id_arg(raw)` (plus optional name & `[x, y]` lookup) in `_validate_step()` for `pickup`, matching `equip`/`unequip`/`drop`/`use`.
3. **Add deterministic fast-path** for `"pick up everything [here]"`, `"loot [here|all|visible]"`, `"grab everything"`.
4. **Replace silent `None` with `OrderError` diagnostics:** Add `parse_order_from_ai(...) -> tuple[Order | None, OrderError | None]` (keeping `order_from_ai()` wrapper for backward compatibility) and print the real error reason + hint in `src/udom/ui/views/gm_chat.py` instead of `"Autopilot could not carry out that order from here."`.
5. **Update `src/udom/ai/schemas/gm_chat.schema.json`, `AUTOPILOT_INSTRUCTION`, `src/udom/ai/prompts/gm_chat.md`, and `src/udom/ai/prompts/gm_chat_local.md`** to expose `loot` / `pickup_all` with 1–2 concrete examples (including `"pick up everything here"`).

### Phase 2 — Observation Quality & Self-Repair
1. Enrich `in_sight()` / `floor_items` in `src/udom/gm/autopilot.py` and `src/udom/gm/chat.py` with remembered floor items (`visible: bool`) and `reachable: bool`.
2. Add a 1-shot self-repair retry in `src/udom/ui/views/gm_chat.py` when `parse_order_from_ai()` returns an `OrderError`.
3. Return and render a concise structured execution report after autopilot runs complete or stop.

### Phase 3 — Compact Orthogonal API & Local-Model Split
1. Add orthogonal command aliases (`move`, `item`, `combat`, `trade`, `travel`, `rest`, `altar`, `train`, `seq`) while preserving full backward compatibility with all existing action names and tests.
2. Optionally add a compact action-only prompt/schema for local Ollama models when `looks_like_order(msg)` is true.
3. Update `UI_CONTROLS_SUMMARY` if any player-facing behavior changes.

---

## 5. Files to Read / Modify

- **Core autopilot logic:** [src/udom/gm/autopilot.py](../src/udom/gm/autopilot.py)
- **GM context & instructions:** [src/udom/gm/chat.py](../src/udom/gm/chat.py)
- **Chat loop, handover & error reporting:** [src/udom/ui/views/gm_chat.py](../src/udom/ui/views/gm_chat.py)
- **JSON schema:** [src/udom/ai/schemas/gm_chat.schema.json](../src/udom/ai/schemas/gm_chat.schema.json)
- **Prompts:** [src/udom/ai/prompts/gm_chat.md](../src/udom/ai/prompts/gm_chat.md), [src/udom/ai/prompts/gm_chat_local.md](../src/udom/ai/prompts/gm_chat_local.md)
- **Tests:** [tests/gm/test_autopilot.py](../tests/gm/test_autopilot.py), [tests/gm/test_gm_chat.py](../tests/gm/test_gm_chat.py), [tests/ai/test_schemas_prompts.py](../tests/ai/test_schemas_prompts.py)
- **Decision log:** [docs/DECISIONS.md](DECISIONS.md) (record as **D-77** or next free ID)

---

## 6. Project Rules & Acceptance Criteria

Follow [AGENTS.md](../AGENTS.md):
- Python >= 3.12 using the project venv (`.venv`); **no new runtime pip dependencies** (stdlib + existing Pillow only).
- **Determinism:** all randomness via `udom.engine.rng`; no `random` or `time` in game logic.
- **No live network / `agy` in tests:** use `ReplayBackend` / fake providers.
- **Never execute AI-generated Python** and never pass `--dangerously-skip-permissions` to `agy`.
- Run both checks cleanly before committing:
  ```bash
  .venv/bin/python tools/dev.py lint
  .venv/bin/pytest tests
  ```

### Phase 1 Acceptance Criteria
- [x] Typing `"pick up everything here"` on a floor with 1+ visible items/gold/containers (including the exact Bunker Meridian D2 scenario with a visible item in an adjacent room) collects every reachable item without calling any LLM, stops on danger/damage, and re-scans containers to pick up spilled loot.
- [x] AI emitting `{"action": "loot", "scope": "visible"}` (or legacy `{"action": "pickup", "item_id": <id>}`) succeeds and executes cleanly.
- [x] Invalid AI autopilot orders produce a specific `OrderError` (`code`, `reason`, `hint`) surfaced cleanly in GM chat—never the opaque `"Autopilot could not carry out that order from here."`.
- [x] Existing autopilot tests (`tests/gm/test_autopilot.py`) stay green alongside new tests covering `loot`, container re-looting, `item_id`/`target`/`name` aliasing, remembered items, and `OrderError` messages.
- [x] `tools/dev.py lint` reports `All checks passed!` and `pytest tests` has 0 failures.

---

## 7. Quick macOS Test Checklist (Recent Commits Included in This Push)

After `git pull` on macOS:
- [ ] **Min terminal size (`D-73`):** resize below `120x30` -> pre-launch check prints macOS-specific resize/zoom error and exits with code `2`; at `120x30`+, map + log + HUD + GM chat all fit cleanly with GM chat pinned ON by default (toggleable with `\`).
- [ ] **Ranged/Ammo (`D-59`):** `f` quick-fires equipped ranged weapon; HUD shows `Rgd:<short>[<qty>]`; era-appropriate weapons/ammo match the world.
- [ ] **GM Chat Readline & History (`D-69`/`D-71`):** `Up`/`Down` history, `Ctrl+W`, `Alt+B`/`F`, `Ctrl+A`/`E`, `Ctrl+U`/`K`/`Y`; no Vim `Ctrl+W` window chords; `Tab`/`ESC` returns focus to map.
- [ ] **Pixel Art & Glittering Cursor (`D-70`):** half-block pixel art renders by default; world-unique animated cursor glitters at the GM chat prompt.
- [ ] **Decoration Themes (`D-72`):** switch `glitter` / `tech` via `/deco [auto|glitter|tech]` or Settings `[v]`.
- [ ] **Legendary Game/Cinema Worlds (`D-74`):** Genesis lists interleaved classic games (ADOM, Civilization, DOOM, Quake, Fallout, Heroes of M&M, etc.) and famous films/TV shows (Dune, Blade Runner, Alien, Matrix, etc.).
- [ ] **Damage & Affliction Log Markings (`D-75`/`D-76`):** taking damage pulses soft-red `!`/`*`; poison (`~`), radiation (`*`/`+`), bleeding (`!`/`:`), fire (`^`/`*`), cold (`*`/`+`), shock (`/`/`\`), curse/arcane (`*`/`?`), stun (`?`/`!`), critical needs (`!`/`.`), and calm buffs (`+`) show matching colors in the log, `[M]` history, and HUD status badges.
