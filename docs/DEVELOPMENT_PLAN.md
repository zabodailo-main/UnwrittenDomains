# Unwritten Domains — Development Plan

> **Superseded in part by D-27** ([DECISIONS.md](DECISIONS.md)): World Laws are now declarative JSON, and the `bwrap` sandbox and AST gate were removed. Mentions of them below are historical.

> *"No map. No lore. Only what you live."*

A terminal roguelike in the spirit of **ADOM**, where **no world exists when the game starts**.
At startup an AI (Antigravity / `agy`) writes the **World Laws**: the full ruleset as sandboxed Python, the pantheon, the races and the classes.
From then on it writes the landscape, the maps, the inhabitants and the plot from **what the character has actually lived so far**.
The laws change only when the player **prays at altars**.
Generated content is balanced by **headless simulation**.

Companion documents:

| Document | Content |
|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | Package layout, module responsibilities, data flow, save format |
| [RULES_API.md](RULES_API.md) | The contract that generated rulesets must implement, plus the sandbox |
| [AI_PIPELINE.md](AI_PIPELINE.md) | AIProvider, roles and models, schemas, validation, pre-generation, budget, fallback |
| [BALANCE.md](BALANCE.md) | Simulation-based power budget, bots, metrics, auto-tuning |
| [STORY_AND_GODS.md](STORY_AND_GODS.md) | Chronicle, story state, Director, emergent arc, GM adjudication, gods, prayer, legacy |
| [DECISIONS.md](DECISIONS.md) | Decision log, including defaults for previously open questions |
| [PROGRESS.md](PROGRESS.md) | Live milestone and task status, kept up to date by the implementing agent |

---

## 1. Product pillars

1. **Unwritten world.** Nothing is pre-authored except the engine and a fallback. Every region, NPC, god and law is born during play, shaped by the chronicle.
2. **Law is sacred.** Rules are fixed at genesis. Only prayer changes them, one law per prayer, at a cost. The in-game **Codex** records every law and its history.
3. **ADOM feel.** Overworld plus dungeons and towns, tough tactical turn-based combat, permadeath, corruption-style long-term pressure if the generated laws call for it, and deep emergent interactions.
4. **Fair.** Every generated thing passes a **power budget** that is measured by simulation, not hand-waved. There is no rubber-banding.
5. **Always playable.** No network, no quota, or a rejected generation all degrade smoothly to built-in generators. The game never hard-blocks on AI.
6. **Your legend persists.** Dead heroes become legends, ghosts and graves in future worlds.

## 2. Confirmed decisions (summary)

The full rationale is in [DECISIONS.md](DECISIONS.md).

| Topic | Decision |
|---|---|
| Name and paths | **Unwritten Domains**. Directory `UnwrittenDomains`. Python package and command `udom` |
| Stack | Python 3.12+ (the machine has 3.14.6), stdlib `curses`, stdlib-only runtime where possible |
| AI scope | agy generates everything: ruleset code, races and classes, pantheon, raw maps, entities, plot, dialogue |
| Turn resolution | The engine runs turns, combat and dice. agy adjudicates unusual free-text actions as **Game Master**, and the engine still rolls |
| Rules | Generated **Python code** (core plus law plug-ins) loaded at runtime through an AST gate, a **bwrap sandbox**, contract tests and simulation |
| Prayer | Bounded: one typed **law patch** per prayer (add, remove or replace one law module), with piety, alignment and wrath costs |
| Balance | Power budget measured by **Monte Carlo simulation**. Out-of-band content is auto-scaled numerically |
| Latency | Background **frontier pre-generation**, with a "mists of the unwritten" wait and fallback |
| Offline | Stock ruleset ("The Old Law"), procedural generators, template text |
| Death | Permadeath. Saving happens on quit only. Legends carry over |
| Ending | Emergent arc that leads to a generated climax and epilogue |
| World | ADOM-style overworld of chunks, plus locations (dungeons and towns) generated when they are discovered |
| Input | Keyboard first. Steam Deck controller in M10 |
| AI cost | Per-run budget per role, cheap models for frequent calls, strong models for laws and the arc |
| Process | agy agents build it milestone by milestone, with a **human review gate** at the end of each milestone |

## 3. Milestone roadmap

```mermaid
flowchart LR
    M0["M0 Skeleton and spikes"] --> M1["M1 Offline roguelike"]
    M1 --> M2["M2 Rules Kernel and sandbox"]
    M2 --> M3["M3 Balance simulator"]
    M3 --> M4["M4 Genesis"]
    M4 --> M5["M5 AI maps and content"]
    M5 --> M6["M6 Story engine"]
    M6 --> M7["M7 GM adjudication"]
    M6 --> M8["M8 Gods and prayer"]
    M7 --> M9["M9 Legacy"]
    M8 --> M9
    M9 --> M10["M10 Polish and Steam Deck"]
```

M0–M3 use **no AI at runtime**. The core engine, sandbox and simulator are proven before any content is generated.

Every milestone ends with:
- all tests green (`make test`)
- lint clean (`make lint`)
- `docs/PROGRESS.md` updated
- a short **demo script** in `docs/demos/Mx.md`, listing what the reviewer should try
- a git tag `mX-done`

**The implementing agent stops and asks for human review before starting the next milestone.**

---

## M0 — Skeleton and spikes

**Goal:** a repo you can work in, a toolchain, and answers to the technical unknowns.

| ID | Task | Acceptance |
|---|---|---|
| M0.1 | `pyproject.toml` (package `udom`, src layout, `requires-python >=3.12`, entry point `udom = udom.cli:main`), venv at `.venv`, dev deps `pytest`, `hypothesis` and `ruff` | `make setup` creates `.venv` and installs everything. `udom --version` works |
| M0.2 | `Makefile`: `setup`, `play`, `test`, `lint`, `fmt`, `sim`, `spike-agy`, `spike-sandbox` | Each target runs |
| M0.3 | Package skeleton as in [ARCHITECTURE.md §2](ARCHITECTURE.md), with empty modules and docstrings | Imports work. `pytest` collects 0 tests without errors |
| M0.4 | `AIProvider` protocol plus `ReplayBackend` (reads recorded responses from JSON) | Unit test: replay returns recorded data for a matching request hash |
| M0.5 | **Spike: agy print mode.** `tools/spike_agy.py` calls `agy -p --output-format json --json-schema <file> --model <m> --print-timeout <t>` from an empty scratch dir | Report in `docs/spikes/agy.md`: latency per model (p50/p95 over 5 calls), whether JSON schema output is reliable, the output envelope format, whether token usage is reported, how to run with **no tools / no file access** (verify flags such as `--sandbox` and `--mode`, and settings), and the exit codes on quota, auth and network errors |
| M0.6 | **Spike: bwrap.** `tools/spike_sandbox.py` starts `python3 -I` under bwrap with `--unshare-all --die-with-parent --new-session --clearenv`, a read-only bind of the Python runtime, a `--tmpfs /tmp` and a read-only rules dir, and talks NDJSON over stdin/stdout | Report in `docs/spikes/sandbox.md`: works on SteamOS as an unprivileged user (yes/no), round-trip latency per call (p50/p99), that network and file writes fail, and the rlimits that apply |
| M0.7 | `AGENTS.md`, `docs/*` committed. `docs/PROGRESS.md` initialised | — |

**Gate:** you read both spike reports. If bwrap doesn't work, stop and decide on an alternative boundary (see the risks table in §5).

---

## M1 — Offline roguelike (stock ruleset, procedural maps, no AI)

**Goal:** a fun, small but complete ADOM-like loop with hand-written "Old Law" rules. The stock ruleset is written against the Rules API, but runs in-process for now.

| ID | Task | Acceptance |
|---|---|---|
| M1.1 | Engine core: entity store, components as plain dataclasses, `GameState`, energy scheduler (speed-based), seeded `Rng` with named sub-streams | Property tests: the scheduler is fair for equal speed, and the same seed gives the same results |
| M1.2 | Map model: `Level` (w×h tiles, terrain ids, features, items, actors), terrain definitions come from the ruleset. Symmetric shadowcasting FOV, memory of seen tiles | FOV unit tests on fixtures. No light leaks through diagonal walls |
| M1.3 | Ops applier: the closed set of effect ops ([RULES_API.md §4](RULES_API.md)) applied to state with validation | Every op is tested. Invalid ops are rejected with an error, not a crash |
| M1.4 | Actions: move/attack (bump), wait, pickup, drop, equip, unequip, use, throw, descend/ascend, enter/leave location, look, abilities | Integration tests drive scripted action sequences |
| M1.5 | Stock ruleset "The Old Law" in `udom/rules/stock/`: 6 stats, HP/PP, 4 races, 4 classes, ~25 monster templates, ~40 item templates, 8 statuses, 6 starting laws | Passes the Rules API contract tests (written in M1 and reused in M2) |
| M1.6 | Fallback generators: BSP rooms, cellular caves, drunkard tunnels, town template, overworld chunk generator (noise-based biomes, roads, location markers), name generator | Every generated map passes the M5 map validators (validators are written now): connectivity, stairs reachable, size limits |
| M1.7 | Overworld: chunked world grid. Moving off an edge reveals or generates the next chunk. Location glyphs lead into multi-level dungeons or towns | You can walk between 3+ chunks and enter and exit a dungeon |
| M1.8 | Monster AI: chase, flee at low HP, ranged-keep-distance, pack, wander. Driven by template tags | Scenario tests |
| M1.9 | UI: `Screen` abstraction (in-memory buffer for tests, curses implementation), map viewport with scrolling, status line rendered **from ruleset stat display definitions**, message log with `--more--`, inventory/equipment, look mode, help, ADOM-like keymap in `keymap.toml`-style data (see note) | Snapshot tests on the in-memory screen. Playable at 80×25 and larger |
| M1.10 | Save on quit, load on start, delete on death. Death screen with cause, turn count and a short chronicle | Round-trip test: save → load gives an identical state hash |
| M1.11 | Chronicle v0: events appended (kills, level-ups, discoveries, near-deaths) | Shown on the death screen |

> Note: the stdlib can read TOML (`tomllib`) but not write it. Store keymaps as JSON if they need to be written at runtime.

**Gate:** you play 20–30 minutes on the Steam Deck terminal. It should already feel like a small ADOM.

---

## M2 — Rules Kernel and sandbox

**Goal:** rules are untrusted code that runs only inside the sandbox. The stock ruleset now runs there too.

| ID | Task | Acceptance |
|---|---|---|
| M2.1 | Freeze **Rules API v1** ([RULES_API.md](RULES_API.md)): `udom/rules/api.py` is the only module rules may import | API doc and code agree. Version constant `API_VERSION = 1` |
| M2.2 | AST gate (`udom/rules/gate.py`): node, name and import whitelist, no dunders, no `global`/`nonlocal`, size and complexity limits, no recursion depth tricks | Test corpus of 40+ known-bad snippets (escape attempts) is all rejected. The stock ruleset passes |
| M2.3 | Sandbox worker (`udom/sandbox/worker.py`): loads `core.py` plus `laws/*.py` from the read-only `/rules`, serves NDJSON calls, is stateless per call except the loaded module cache | Protocol tests |
| M2.4 | Launcher (`udom/sandbox/bwrap.py`): builds the bwrap command line, applies rlimits (CPU, address space, nproc, fsize=0), handles timeouts (kill + restart), crash isolation | Escape tests **inside the real sandbox**: socket, open-for-write, reading `$HOME`, `fork` bombs and infinite loops all fail or time out without hurting the game |
| M2.5 | `RulesClient`: same interface as the in-process rules. Batches calls where possible. Caches `define()` | The M1 game runs entirely through the sandbox. Median turn latency < 20 ms on the Deck (measure, and record in PROGRESS) |
| M2.6 | Contract test suite (`udom/rules/contract.py`), runnable against any ruleset dir, inside the sandbox | Stock ruleset passes. A deliberately broken ruleset fails with readable reasons |
| M2.7 | Rule versioning: `rules/v{N}/` with a manifest (hashes, law list, parent version). The loader refuses unknown or modified hashes | Tamper test |
| M2.8 | **Fail-closed policy:** if bwrap is unavailable or broken, only the stock ruleset runs in-process, and generated rules are disabled with a visible warning | Test with bwrap mocked as missing |

**Gate:** you review the sandbox report and the escape-test list.

---

## M3 — Balance simulator

**Goal:** an objective power measurement for any ruleset and any entity. See [BALANCE.md](BALANCE.md).

| ID | Task | Acceptance |
|---|---|---|
| M3.1 | Headless engine mode: no UI, deterministic, runs entirely **inside one sandboxed process** together with the rules (no per-call IPC) | 1,000 duel simulations finish in < 60 s on the Deck (measure, then adjust targets) |
| M3.2 | Bots: Brute (melee), Caster (abilities), Skirmisher (kiting/ranged), Survivor (items, retreat), Explorer (for full-run sims) | Each bot beats the stock early game at its intended rate |
| M3.3 | Metrics: duel win rate, time-to-kill matrix, damage per turn, survival curve over danger levels, stat sensitivity | JSON report plus `make sim` text summary |
| M3.4 | Budget curve: target bands per danger level 1–50 (see BALANCE.md), stored in `udom/balance/bands.json` | — |
| M3.5 | Tuner: binary search on the power scale factor for entities. Reports "unfixable" when scaling can't reach the band | Out-of-band stock monsters get tuned automatically into the band |
| M3.6 | Ruleset validation: early-game full-run sims for every race/class pair, plus sensitivity analysis to detect a dominant stat or a useless class | Stock ruleset passes. A deliberately overpowered law is flagged |
| M3.7 | Caching by `(rules_version, entity_hash)`. Background job runner with a CPU budget | — |

**Gate:** you review the sim reports for the stock ruleset.

---

## M4 — Genesis (first AI integration)

**Goal:** a new game produces AI-written World Laws, races, classes and pantheon through the full pipeline.

| ID | Task | Acceptance |
|---|---|---|
| M4.1 | `CliBackend` for AIProvider (agy print mode, using the flags found in M0.5), with error mapping, retries and backoff, and the response cache | Works against the replay backend in CI and with live agy manually |
| M4.2 | Budget manager (per role and per run caps) and a "divine attention" meter | Unit tests. Shown in UI |
| M4.3 | Genesis wizard UI: theme (menu of 8 seed themes, free text, or "surprise me"), tone slider (see DECISIONS: content limits), world seed | — |
| M4.4 | Genesis prompts and schemas: the World Concept call, then the Ruleset Code call (core plus 5–8 initial laws, races and classes), then the Pantheon call (5–9 gods tied to laws) | Schemas in `udom/ai/schemas/`. Prompts in `udom/ai/prompts/` with few-shot excerpts from the stock ruleset |
| M4.5 | Pipeline run: AST gate → sandbox load → contract tests → ruleset sims. Validator errors go back to the model in a repair prompt (max 2 repairs). If all attempts are rejected, fall back to the stock ruleset reskinned with the generated names and flavor | ≥ 70% of live geneses accepted within 2 repairs, on 10 manual trials (record in PROGRESS) |
| M4.6 | Character creation from the generated races and classes. AI backstory and starting situation seed the first 2–3 story threads | — |
| M4.7 | Codex UI: lists laws (in-world text plus mechanical summary), gods, races and classes | — |

**Gate:** you play 3 geneses with different themes.

---

## M5 — AI maps and content

**Goal:** the landscape and its inhabitants are written by agy, ahead of the player.

| ID | Task | Acceptance |
|---|---|---|
| M5.1 | Map schemas (overworld chunk, dungeon level, town) and prompts. Neighbor-edge context is passed in for chunks | — |
| M5.2 | Map validators: glyph legend matches known terrain, size, connectivity, stairs and exits reachable, entities on passable tiles, chunk edges continuous with neighbors | Fuzz tests with malformed maps |
| M5.3 | Repair pass: carve minimal corridors, move entities, blend edges. Re-request only if the repair touches more than 15% of tiles | — |
| M5.4 | Entity generation: monster, item, NPC and artifact templates conforming to `define()` schemas → power check (M3) → tuner | All generated content lies within its danger band |
| M5.5 | Generation queue and frontier: priority by distance and likelihood, 1–2 steps ahead, cancellation, persisted across save/load | When the player walks at normal pace, mists appear on < 10% of transitions (manual test, record result) |
| M5.6 | Mists: wait screen with flavor, then fallback after a timeout (default 20 s, configurable) | — |
| M5.7 | Fallback blending: fallback maps receive AI flavor text later, when the budget allows | — |

---

## M6 — Story engine

See [STORY_AND_GODS.md §1–3](STORY_AND_GODS.md).

| ID | Task | Acceptance |
|---|---|---|
| M6.1 | Chronicle v1: typed events with weights, places and actors | — |
| M6.2 | Story state: threads (tension, status, involved entities), factions, NPC memory, pinned facts (canonical, never contradicted), arc phase | Schema plus migration tests |
| M6.3 | Summarizer: every K events or on location change, the chronicle delta becomes a story-state update (cheap model). Pinned facts are append-only | — |
| M6.4 | Director: chooses frontier content from threads, pacing and danger. Writes generation requests with a story brief | Generated regions visibly refer to past events (manual review of 3 runs) |
| M6.5 | Quests: generated from threads. Typed objectives the engine can verify (go to, kill, fetch, talk, survive, choose) | — |
| M6.6 | Arc and climax: the convergence score triggers foreshadowing, then the climax location, the final encounter and a generated epilogue | A full run reaches the climax in the target play time (see DECISIONS) in sim-assisted tests |

## M7 — GM adjudication and dialogue

| ID | Task | Acceptance |
|---|---|---|
| M7.1 | Free-text action command (`&`): context packer (nearby tiles, entities, inventory, relevant laws, threads) | — |
| M7.2 | Outcome schema: a closed set of outcome ops ([STORY_AND_GODS.md §4](STORY_AND_GODS.md)). **The engine rolls** via the rules' `skill_check` | Invalid ops are rejected. agy never sets dice results |
| M7.3 | NPC dialogue: persona plus memory from the story state, topic menu plus free text. Outcomes can change faction standing, quests or trades | — |
| M7.4 | Rate limits and caching. A deterministic fallback ("nothing happens", or a generic skill check) when the budget is exhausted | — |

## M8 — Gods, altars and prayer

| ID | Task | Acceptance |
|---|---|---|
| M8.1 | Altars placed by the Director (more often near gods relevant to the story). Altar alignment, desecration and conversion | — |
| M8.2 | Piety system (rules-defined, with engine-tracked counters), prayer timeout, sacrifice | — |
| M8.3 | Prayer flow: the god offers 2–3 boons, or the player petitions in free text. Result is a **LawPatch** (add, remove or replace one law module), plus a cost proposal | Patches go through the full pipeline. If rejected, the god refuses in the fiction |
| M8.4 | Applying a patch: a new rules version, re-validation of the existing world entities (re-tuning if needed), a Codex history entry, consequences for rival gods | Save/load across rule versions works |
| M8.5 | Guardrails: one law per prayer, cooldowns, a max laws cap, irreversible "great laws" flagged at genesis | — |

## M9 — Legacy

| ID | Task | Acceptance |
|---|---|---|
| M9.1 | Legends file `~/.local/share/udom/legends.jsonl` (XDG): name, race/class, deeds, cause of death, notable gear, gods | — |
| M9.2 | The Director may weave legends into new worlds: ghosts, graves, cults, artifacts, tales | Appears in ≥ 1 of 3 new runs after a death (manual) |
| M9.3 | Hall of Legends screen | — |

## M10 — Polish and Steam Deck

| ID | Task | Acceptance |
|---|---|---|
| M10.1 | Controller support: research how the Deck maps controls in a terminal (Steam Input keyboard templates vs. reading a gamepad directly). Pick one and document it | Playable without a keyboard |
| M10.2 | Radial/menu UI for actions, a virtual keyboard flow for free-text actions | — |
| M10.3 | Accessibility: color themes, ASCII/Unicode glyph sets, message log replay, configurable font-size guidance | — |
| M10.4 | Performance pass (startup, turn latency, sim CPU), AI budget dashboard, settings screen | — |
| M10.5 | Packaging: `pipx`-installable wheel or a zipapp. README for players | — |

---

## 4. Definition of Done (every task)

- The code has type hints and passes `ruff`.
- There are tests for new behavior. `make test` is green and needs **no network**: AI goes through the replay backend.
- Generated code is **never** executed outside the sandbox, except the trusted stock ruleset.
- Docs are updated if behavior or interfaces changed. Deviations from the plan are recorded in `DECISIONS.md`.
- `PROGRESS.md` is updated. There is one focused commit per task (`M2.4: bwrap launcher with rlimits`).

## 5. Risk register

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| bwrap unusable for unprivileged users on SteamOS | Low–Med | High | M0.6 spike first. Alternatives: a `seccomp` profile plus a separate user, or a Flatpak-style runtime. Last resort: disable generated rules and generate only data (fail closed) |
| Generated code escapes | Low | Critical | bwrap is the boundary. AST gate, rlimits, `fsize=0`, `--unshare-all`, `--clearenv` as defense in depth. Escape-test corpus |
| Generated rulesets are incoherent or unfun | High | High | Rules API scaffolding, few-shot stock examples, contract tests, sims, repair loop, stock fallback |
| AI maps are malformed or dull | Med | Med | Validators, repair, Director layout hints, procedural fallback |
| Latency breaks the flow | Med | Med | Frontier pre-generation, cheap models for frequent calls, mists, fallback |
| Story drifts or contradicts itself | Med | Med | Pinned facts, a canonical world store, compact story state, summarizer |
| Quota exhausted mid-run | Med | Med | Budget meter, role caps, smooth fallback, full response cache |
| Simulation too slow on the Deck | Med | Med | In-sandbox batch sims, caching, adaptive sample sizes, background jobs |
| Scope creep | High | Med | Milestone gates, a strict DoD, deferring polish to M10 |
