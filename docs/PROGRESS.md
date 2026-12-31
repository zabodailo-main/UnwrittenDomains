# Progress

Update this file at the end of every task: set the status and add notes, measurements and deviations. Deviations also go in DECISIONS.md.

Status legend: ⬜ todo · 🟨 in progress · ✅ done · ⛔ blocked · ⏭️ skipped

| Milestone | Status | Tag | Notes |
|---|---|---|---|
| M0 Skeleton and spikes | ✅ | `m0-done` | Ready for human review; see `docs/demos/M0.md` |
| M1 Offline roguelike | ✅ | `m1-done` | Ready for human review; see `docs/demos/M1.md` |
| M2 Rules Kernel and sandbox | ✅ | `m2-done` | 58 AST + 10 live bwrap tests green; p50 0.537 ms/turn (self-reviewed per D-25) |
| M3 Balance simulator | ✅ | `m3-done` | 1,000 duels in 9.49 s in `bwrap`; 5 bots, tuner, validator, cache (self-reviewed per D-25) |
| M4 Genesis | ✅ | `m4-done` | CliBackend, budget meter, wizard, schemas, pipeline, backstory, Codex `K` (see `D-26` live timeout note) |
| M5 AI maps and content | ✅ | `m5-done` | Schemas, map parser/repair, entity tuner, FrontierQueue, mists, flavor blending (self-reviewed per D-25). **Correction 2026-12-26:** the AI map, entity and queue code exists and is tested, but the game does not call it; maps are procedural |
| M6 Story engine | ✅ | `m6-done` | Chronicle v1, StoryState, summarizer, Director, quests, 5-phase arc (self-reviewed per D-25) |
| M7 GM adjudication | ✅ | `m7-done` | Context packer, closed GM ops w/ engine checks, NPC dialogue memory, `&`/`T` bindings (self-reviewed per D-25) |
| M8 Gods and prayer | ✅ | `m8-done` | Pantheon, piety tracker, LawPatch guardrails, staged prayer pipeline + Codex/chronicle, `P` binding (self-reviewed per D-25) |
| M9 Legacy | ✅ | `m9-done` | `legends.jsonl`, `archive_dead_run` export, ghost/grave/rumor bones, Hall of Legends `L` + `--legends` (self-reviewed per D-25) |
| M10 Polish and Steam Deck | ✅ | `m10-done` | `STEAM_DECK.md`, `DECK_KEYMAP`/`--deck`, radial menu `m`, themes/glyphs/`M`, settings+budget `=`, README (self-reviewed per D-25) |

## Post-M10 compatibility review (macOS / Steam Deck)

| Task | Status | Notes |
|---|---|---|
| Packaging | ✅ | JSON and Markdown data files are now included in regular installs |
| Terminal input | ✅ | 50 ms ESC delay, Unicode text input, unmapped function keys ignored |
| Startup errors | ✅ | Clear messages for damaged saves, unknown `TERM` and Ctrl-C; bad settings or keymap fall back to defaults |
| `--continue` | ✅ | Loads the most recently saved run instead of the one with the most turns |
| Docs | ✅ | Updated for D-27 (JSON laws, no `bwrap`) |
| Re-test on SteamOS | ⬜ | These changes were only run on macOS. Checklist: [TESTING.md](TESTING.md) |

## Sound (D-189)

| Task | Status | Notes |
|---|---|---|
| Synth, events, creature voices, places | ✅ | A sound takes 1-25 ms to make; tests in `tests/test_sound.py` |
| Switch, levels, Sound screen, AI voices | ✅ | `v`, and `=` then `f` |
| Flavors, echo of the walls, new sounds from the GM | ✅ | D-194; one call for four sounds took 6-7 s and 15,000 tokens with `helium-low`; it asks for ten now |
| Materials of things picked up, shared library, long echo of a new level | ✅ | D-195; a sound takes up to 40 ms. A model that listened to single files named blade, wood, bone, cloth and leather; it mixes up glass with metal, stone with bone, and plastic with anything soft. The AI doesn't make materials yet |
| Cattle and murmuring people in old towns | ✅ | D-197; a cow and a sheep were recognized by a listening model, talk as gibberish speech; pigs are uncertain. A crowd takes up to 0.5 s to make, in the background |
| Yawns, growling stomach, dry throat | ✅ | D-196; a take needs up to 60 ms. Checked by a model that listened to single files, not by ear |
| Music in seven styles, written by the AI | ✅ | D-198; seven pieces took 19-20 s and 20,000 tokens. Rendering takes about 3% of the playing time. Fights are led by rhythm since D-204; how epic they are is to be judged by ear |
| Check on Linux and SteamOS | ⬜ | Only `afplay` on macOS was tried |

## GM chat illustrations (D-28)

| Task | Status | Notes |
|---|---|---|
| Sheet drawing, slicing and gallery | ✅ | `gm/illustrator.py`, `ui/art.py`; one 10×10 sheet per call |
| World library | ✅ | Drawn in the background after world generation |
| Chat and engine wiring | ✅ | `/draw`, `/view`, GM-requested pictures, background drawing |
| ESC in GM chat | ✅ | Cancelling a reply no longer disables AI for the rest of the session |
| Live test on macOS | ✅ | GM request to picture in 36 s at 130×40; new world at 80×25 had 100 pictures 46 s after the race screen |
| Live test on SteamOS | ⬜ | Rerun setup first to install Pillow |

## Themed worlds (D-29) and session files (D-30)

| Task | Status | Notes |
|---|---|---|
| Content pack and neutral prompts | ✅ | `rules/content.py`, `gen/pipeline.py`; new worlds only |
| `agy` session archive | ✅ | `ai/sessions.py`; live game left only its GM chat session in `agy` |
| Live test on macOS | ✅ | "fallout4-based" and "1920s gangster city" worlds; timings in `docs/spikes/agy.md` §6 |
| Live test on SteamOS | ⬜ | |
| Crafting stations, AI maps | ⬜ | Proposed, not started |

## Current milestone: M10 (Complete)

| Task | Status | Notes |
|---|---|---|
| M10.1 Steam Deck docs & preset | ✅ | `docs/STEAM_DECK.md`, `DECK_KEYMAP`, `--deck` CLI flag |
| M10.2 radial quick menu | ✅ | `ui/views/radial.py` categorized menu bound to `m` / `Tab` |
| M10.3 accessibility | ✅ | `ui/themes.py` (`default`/`high_contrast`/`monochrome`), ASCII/Unicode glyphs, `M` msg log |
| M10.4 settings & budget dashboard | ✅ | `ui/views/settings.py` + `save_settings`, bound to `=` |
| M10.5 README, packaging & final tests | ✅ | Updated `README.md`, `tests/ui/test_m10_polish.py`, full offline + live `bwrap` verification |

## Completed milestone: M9

| Task | Status | Notes |
|---|---|---|
| M9.1 legends JSONL store | ✅ | `LegendEntry`, `export_legend`, `load_legends`, wired into `archive_dead_run` |
| M9.2 bones weaving | ✅ | Deterministic unique selection + ghost/grave/rumor placement on passable tiles |
| M9.3 Hall of Legends UI & CLI | ✅ | Scrollable `render_legends` bound to `L` + `udom --legends` |

## Completed milestone: M8

| Task | Status | Notes |
|---|---|---|
| M8.1 pantheon & altars | ✅ | Deterministic `altar_god_for_pos`, conversion, desecration (`src/udom/gods/pantheon.py`) |
| M8.2 piety tracker | ✅ | Bounds/cooldown from `define()["piety"]`, likes/dislikes applied each turn (D-31), `sacrifice_item` |
| M8.3 LawPatch guardrails | ✅ | Single law, max 12 laws, no `core.py`, `great` protection, god affinity |
| M8.4 prayer pipeline | ✅ | `law_patch.{schema.json,md}`, staging `v{N+1}`, AST+contract+manifest, offline boons |
| M8.5 `P` altar binding | ✅ | Bound `"pray": ["P"]` in `keymap.py` and `GameEngine._run_pray` |

## Completed milestone: M7

| Task | Status | Notes |
|---|---|---|
| M7.1 GM context packer | ✅ | `pack_gm_context` packs visible tiles, entities, inventory, active laws, threads, chronicle |
| M7.2 outcome adjudicator | ✅ | `gm_outcome.{schema.json,md}`, max 10 ops, danger bounds, engine-rolled `check` |
| M7.3 NPC dialogue | ✅ | `dialogue_turn.{schema.json,md}`, `StoryState.npcs` memory, disposition, topics, offline fallback |
| M7.4 rate limits & UI bindings | ✅ | `GMRateLimiter`, `gm` budget guard, keyword fallback, `&`/`T` in `keymap.py` & `GameEngine` |

## Completed milestone: M4

| Task | Status | Notes |
|---|---|---|
| M4.1 CliBackend + cache | ✅ | Locked-down `agy` flags, deny settings, retries, fallback model switch, `CachedAIProvider` |
| M4.2 budget manager + meter | ✅ | `BudgetManager`, token tracking, persisted state, HUD meter (`tests/ai/test_budget.py`) |
| M4.3 Genesis wizard UI | ✅ | 8 seed themes, free text, surprise me, tone & length (`tests/ui/test_genesis_wizard.py`) |
| M4.4 Genesis schemas + prompts | ✅ | 4 JSON schemas + 5 markdown prompt templates (`tests/ai/test_schemas_prompts.py`) |
| M4.5 pipeline + repair + trial | ✅ | Pipeline/repair/fallback verified offline; live `world_concept` 23.4 s ok, live `ruleset_code` timed out at 92 s (`neon-high`) & 152 s (`neon-medium`) |
| M4.6 char creation + backstory | ✅ | AI backstory + seeded story threads + offline fallback (`tests/gen/test_backstory.py`) |
| M4.7 Codex UI + CLI Genesis | ✅ | Tabbed Codex (`K`: Laws/Gods/Races/Classes) + live/offline CLI Genesis (`tests/ui/test_codex_ui.py`) |

## Completed milestone: M3

| Task | Status | Notes |
|---|---|---|
| M3.1 headless sandboxed sim | ✅ | Single-`bwrap` batch sim; **1,000 duels in 9.49 s** (budget `< 60 s`) |
| M3.2 reference bots | ✅ | Brute, Caster, Skirmisher, Survivor, Explorer (`tests/balance/test_bots.py`) |
| M3.3 metrics | ✅ | Wilson CI, duel/survival/sensitivity metrics + `udom --sim` (`tests/balance/test_metrics.py`) |
| M3.4 bands.json | ✅ | Danger 1–50 curve + genesis/law/tuner bands (`src/udom/balance/bands.json`) |
| M3.5 tuner | ✅ | Binary search `f ∈ [0.25, 4.0]`, adaptive Wilson CI, `unfixable` flag (`tests/balance/test_tuner.py`) |
| M3.6 ruleset validation | ✅ | `validate_ruleset_balance` flags lethal & godmode laws in `bwrap`; BFS Explorer reaches D3.4–3.8 |
| M3.7 caching + job runner | ✅ | `SimCache` + single-thread pauseable `SimJobRunner` (`tests/balance/test_jobs.py`) |

## Completed milestone: M2

| Task | Status | Notes |
|---|---|---|
| M2.1 freeze Rules API v1 | ✅ | `__all__`, `Ctx.to_dict`/`from_dict`, zero `udom.*` imports (`tests/rules/test_api_v1.py`) |
| M2.2 AST gate | ✅ | `rules/gate.py` + 58 escape-attempt snippets rejected; stock ruleset refactored & passes cleanly |
| M2.3 sandbox worker | ✅ | Stdlib-only `sandbox/worker.py` + NDJSON `protocol.py` + batching (`tests/sandbox/test_worker.py`) |
| M2.4 bwrap launcher | ✅ | 9/9 live SteamOS escape & timeout tests green (`RLIMIT_NPROC=0` blocks `os.fork()`) |
| M2.5 RulesClient | ✅ | `define()` cache, `speeds_batch`, full M1 game in `bwrap` (p50 0.537 ms / turn!) |
| M2.6 sandboxed contract suite | ✅ | `run_contract_on_dir` verified on stock & broken rulesets inside `bwrap` |
| M2.7 manifests + tamper checks | ✅ | SHA-256 `manifest.json`, extra-file & law-list checks, wired into `RulesClient` (`tests/rules/test_manifest.py`) |
| M2.8 fail-closed policy | ✅ | `load_rules()` in `client.py`, wired in `cli.py`, mocked-bwrap tests (`tests/rules/test_fail_closed.py`) |

## Completed milestone: M1

| Task | Status | Notes |
|---|---|---|
| M1.1 engine core | ✅ | `config`, `Rng`/`RngManager`, `EntityStore`, `scheduler`, `GameState` + Hypothesis tests |
| M1.2 map model + FOV | ✅ | `Level`, `Overworld`, symmetric shadowcasting FOV (zero diagonal leak) |
| M1.3 ops applier | ✅ | `rules/api.py`, `InProcessRules`, validated 19-op applier (`tests/engine/test_ops.py`) |
| M1.4 actions | ✅ | move/bump, wait, pickup/drop, equip/unequip, use, throw, abilities, stairs, look (`tests/engine/test_actions.py`) |
| M1.5 stock ruleset + contract | ✅ | "The Old Law" (6 stats, 4 races, 4 classes, 25 monsters, 40 items, 8 statuses, 6 laws) passes contract suite |
| M1.6 fallback generators + validators | ✅ | BSP, caves, tunnels, town, seamless overworld chunks, names/text, `validate_level` (20 seeds each green) |
| M1.7 overworld chunks | ✅ | Lazy chunk streaming, frontier updates, town & multi-level dungeon links (`tests/engine/test_overworld.py`) |
| M1.8 monster AI | ✅ | `chase`, `flee_low_hp`, `ranged_kite`, `pack`, `wander`, `peaceful` (`tests/engine/test_monster_ai.py`) |
| M1.9 UI + keymap | ✅ | `Screen`/`BufferScreen`/`CursesScreen`, JSON keymap, views, `GameEngine` loop (`tests/ui/test_ui.py`) |
| M1.10 save/load + permadeath | ✅ | Atomic save/load, SHA-256 `state_hash` round-trip, graveyard archival (`tests/engine/test_save.py`) |
| M1.11 chronicle v0 | ✅ | `ChronicleEvent`, JSONL helpers, death screen highlights (`tests/story/test_chronicle.py`) |

## Completed milestone: M0

| Task | Status | Notes |
|---|---|---|
| M0.1 pyproject + venv | ✅ | `udom 0.0.1` editable in `.venv` (pytest 9.2.0, hypothesis 6.179.0, ruff 0.17.8) |
| M0.2 Makefile | ✅ | `Makefile` + stdlib `tools/dev.py` mirror (`make` absent on SteamOS; see D-24) |
| M0.3 package skeleton | ✅ | 98 stub modules matching `ARCHITECTURE.md` §2; imports, pytest collect, ruff green |
| M0.4 AIProvider + ReplayBackend | ✅ | 6 unit tests green offline (`tests/ai/test_replay_backend.py`) |
| M0.5 spike: agy print mode | ✅ | 25/25 schema-valid; p50 3.9–7.2 s; `--settings` deny blocks tools; report in `docs/spikes/agy.md` |
| M0.6 spike: bwrap | ✅ | Unprivileged on SteamOS works; startup 62.6 ms; IPC p50 0.045 ms / p99 0.177 ms; report in `docs/spikes/sandbox.md` |
| M0.7 docs + PROGRESS | ✅ | `docs/demos/M0.md`, `PROGRESS.md` measurements updated, tagged `m0-done` |

## Measurements

| Date | What | Value |
|---|---|---|
| 2026-12-26 | `bwrap` worker startup (SteamOS, Python 3.14.6) | 62.56 ms |
| 2026-12-26 | `bwrap` NDJSON round-trip (200 calls) | p50 0.045 ms, p99 0.177 ms, max 0.387 ms |
| 2026-12-26 | `agy -p` `gemini-4-hydrogen-low` (5 calls) | p50 4.055 s, p95 4.280 s, 5/5 schema ok |
| 2026-12-26 | `agy -p` `gemini-helium-low` (5 calls) | p50 3.918 s, p95 4.236 s, 5/5 schema ok |
| 2026-12-26 | `agy -p` `gemini-helium-medium` (5 calls) | p50 3.994 s, p95 4.224 s, 5/5 schema ok |
| 2026-12-26 | `agy -p` `gemini-4-neon-medium` (5 calls) | p50 6.345 s, p95 6.470 s, 5/5 schema ok |
| 2026-12-26 | `agy -p` `gemini-4-neon-high` (5 calls) | p50 7.171 s, p95 7.474 s, 5/5 schema ok |
| 2026-12-26 | Sandboxed `GameEngine` turn latency (61 turns, `bwrap`) | p50 0.537 ms, p95 0.924 ms, max 3.448 ms (budget < 20 ms) |
| 2026-12-26 | 1,000 sandboxed duels (single `bwrap` process, Steam Deck) | 9.49 s (budget < 60 s) |
| 2026-12-26 | Stock `udom --sim` Explorer D5 survival (n=10/class) | archer 10% (D3.4), fighter 0% (D3.8), priest 0% (D3.4), wizard 20% (D3.7) |
| 2026-12-26 | Live Genesis `world_concept` (`gemini-4-neon-high`) | 23.4 s, 15,578 tokens, valid schema |
| 2026-12-26 | Live Genesis `ruleset_code` (monolithic) | Timed out at 92.2 s (`neon-high`), 152.3 s (`neon-medium`), 62.1 s (`helium-medium`) — see `D-26` |
