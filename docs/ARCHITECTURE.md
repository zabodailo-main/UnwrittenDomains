# Architecture

## 1. Overview

```mermaid
flowchart TD
    UI["ui: curses Screen, views, keymap"] --> GAME["engine.game: turn loop"]
    GAME --> STATE["engine.state: entities, levels, overworld"]
    GAME --> OPS["engine.ops: apply effect ops"]
    GAME --> RC["rules.client: RulesClient"]
    RC --> CORE["rules.stock.core (trusted)"]
    RC --> LAWS["rules.laws: rules/vN/laws/*.json"]
    GAME --> CHR["story.chronicle"]
    CHR --> SST["story.state"]
    SST --> DIR["story.director"] --> Q["gen.queue (background)"]
    Q --> AI["ai.provider: cli / sdk / replay"]
    AI --> PIPE["gen.pipeline: validate, repair, tune"]
    PIPE --> BAL["balance.headless (batch)"]
    PIPE -->|accepted| STATE
    PIPE -->|rejected| FB["gen.fallback"] --> STATE
    GAME --> GM["gm.adjudicator"] --> AI
    GAME --> PR["gods.prayer"] --> AI
    PR --> PIPE
```

**Threading model.**
- The UI and game loop run on the main thread and are synchronous and deterministic.
- AI calls and simulations run in a background `asyncio` loop on a worker thread, which owns the subprocesses.
- Results come back through a thread-safe queue that the game drains between turns.
- Game state is mutated **only** on the main thread.

**Determinism.**
- Given the same seed, the same AI response cache and the same inputs, a run replays identically.
- All randomness comes from `engine.rng`, through named sub-streams: `combat`, `ai_level`, `loot`, `gen_fallback`, and so on.
- Rules receive a per-call seed derived from the engine's stream.

## 2. Package layout

```text
UnwrittenDomains/
├── AGENTS.md                 # instructions for coding agents (always read first)
├── README.md
├── pyproject.toml            # package "udom", entry point udom = udom.cli:main
├── Makefile
├── docs/                     # this plan; spikes/; demos/
├── tools/                    # dev.py, spike_agy.py, trial_genesis.py
├── tests/                    # mirrors src/udom; fixtures/ (maps, rulesets, ai_responses)
└── src/udom/
    ├── __init__.py           # __version__
    ├── __main__.py
    ├── cli.py                # argument parsing, new/continue, --offline, --seed, --sim
    ├── config.py             # settings (XDG paths, models per role, budgets, timeouts)
    ├── engine/
    │   ├── rng.py            # seeded PCG/xoshiro-style RNG with named substreams (pure Python)
    │   ├── entities.py       # Entity dataclass, EntityStore
    │   ├── level.py          # Level: tiles, features, memory; Overworld: chunk grid
    │   ├── fov.py            # symmetric shadowcasting
    │   ├── scheduler.py      # energy-based turn order
    │   ├── actions.py        # player and monster actions → rule calls → ops
    │   ├── ops.py            # closed op set + applier/validator
    │   ├── cues.py           # reports moments of play to one listener, e.g. the sound
    │   ├── monster_ai.py     # tag-driven behaviors
    │   ├── game.py           # main loop, event bus, background-result draining
    │   └── save.py           # save/load (JSON + rules dirs), state hash
    ├── sound/
    │   ├── synth.py          # recipe -> samples (FM, noise, echo) -> WAV; cleans AI recipes
    │   ├── library.py        # events.json, creatures.json, places.json; the scene around the hero and what suits it
    │   ├── board.py          # listens to engine/cues.py, plays in background threads (D-189)
    │   ├── ai.py             # the only way to the AI for sounds: one request at a time, own token count
    │   ├── voices.py         # asks for the voices of the creatures of a world
    │   ├── scenery.py        # asks now and then for new sounds of a place (D-194)
    │   ├── materials.py      # materials.json; what an item is made of, by its name and tags
    │   ├── struck.py         # recipe of a material -> samples: scrape, knocks, rustling, never the same
    │   ├── body.py           # body.json; yawns, stomach, dry throat, by the needs of the hero (D-196)
    │   ├── folk.py           # folk.json; cattle and talk in the towns of old worlds (D-197)
    │   ├── vocal.py          # throats and mouths: formant voice for body.py and folk.py
    │   ├── music.py          # music.json; styles, moods, AI pieces -> notes of one part of a tune (D-198)
    │   ├── orchestra.py      # notes -> stereo samples: strings, guitar, choir, drums
    │   ├── band.py           # a thread of its own: which tune when, pauses, fights that cut in
    │   ├── composer.py       # asks the AI once per world for its style and seven pieces
    │   ├── shelf.py          # the library of sounds from all games, one pack per game (D-195)
    │   └── sync.py           # merges it with the `sounds` branch
    ├── ui/
    │   ├── screen.py         # Screen protocol + BufferScreen (tests)
    │   ├── curses_screen.py
    │   ├── keymap.py         # data-driven keymap (JSON), ADOM-like defaults
    │   └── views/            # map, status, log, surroundings, inventory, look, dialogue, quest_log, codex, chronicle, genesis, mists, death, legends
    ├── rules/
    │   ├── api.py            # ops constructors, Rng and helpers used by core.py and laws
    │   ├── laws.py           # JSON World Law validator and interpreter
    │   ├── manifest.py       # versioned ruleset manifests and hashes
    │   ├── client.py         # InProcessRules: trusted core + JSON laws (RulesClient is an alias)
    │   ├── contract.py       # contract test suite
    │   └── stock/            # "The Old Law": core.py, laws/*.json
    ├── ai/
    │   ├── provider.py       # AIProvider protocol, Request/Response, roles
    │   ├── cli_backend.py    # agy print mode
    │   ├── sessions.py       # files finished agy sessions with the run
    │   ├── call_log.py       # every call with request and answer, for Settings
    │   ├── sdk_backend.py    # google-antigravity SDK (optional, later)
    │   ├── replay_backend.py
    │   ├── cache.py          # request-hash → response, stored in the save
    │   ├── budget.py
    │   ├── schemas/          # JSON Schemas per request type
    │   └── prompts/          # prompt templates (markdown with placeholders)
    ├── gen/
    │   ├── pipeline.py       # validate → repair → power check → tune → accept/fallback
    │   ├── queue.py          # frontier generation queue
    │   ├── validators/       # map.py, entity.py, ruleset.py, patch.py
    │   ├── repair.py
    │   └── fallback/         # bsp.py, caves.py, tunnels.py, town.py, overworld.py, names.py, text.py
    ├── story/
    │   ├── chronicle.py
    │   ├── state.py
    │   ├── epilogue.py
    │   ├── director.py
    │   └── arc.py
    ├── gm/
    │   ├── context.py
    │   ├── adjudicator.py
    │   ├── need_remarks.py   # what the GM says about hunger, thirst and sleep (D-199)
    │   ├── picture_checks.py # asks once whether a borrowed picture fits
    │   ├── quests.py         # delivery quests: offer, directions, hand-over, reward
    │   └── dialogue.py
    ├── gods/
    │   ├── pantheon.py
    │   ├── piety.py
    │   ├── prayer.py
    │   └── codex.py
    ├── balance/
    │   ├── headless.py       # UI-less engine runner
    │   ├── bots/             # brute.py, caster.py, skirmisher.py, survivor.py, explorer.py
    │   ├── metrics.py
    │   ├── bands.json
    │   ├── tuner.py
    │   └── jobs.py           # background job runner with CPU budget
    └── legacy/
        ├── legends.py
        └── bones.py
```

## 3. Core data model (engine-owned)

```text
Entity
  id: int                 kind: "actor" | "item" | "feature"
  name: str               glyph: str (1 char)        color: str (named palette)
  pos: (level_id, x, y) | None (in inventory)
  template_id: str        tags: set[str]
  stats: dict[str, float]      # keys defined by ruleset define()["stats"]
  statuses: dict[str, {turns_left, data}]
  state: dict[str, JSON]       # free-form, ruleset-owned, JSON-serializable
  inventory: list[id]     equipment: dict[slot_id, id]
  faction: str | None     ai: str | None (behavior id)
  energy: int

Level
  id, kind ("overworld_chunk" | "dungeon" | "town" | "special"), name, danger: int
  width, height, terrain: list[str] (terrain ids per tile, row-major), memory: bitset
  features, exits: list[{pos, to_level, to_pos, kind}]
  origin: "ai" | "fallback" | "repaired", gen_request_id

Overworld
  chunk_size (80×32; 64×32 in older worlds), chunks: dict[(cx, cy), level_id], frontier: set[(cx, cy)]
```

## 4. Save format (`~/.local/share/udom/saves/<run_id>/`)

| File | Content |
|---|---|
| `run.json` | run id, seed, created, engine version, API version, current rules version, budget state |
| `state.json` | entities, levels, overworld, scheduler, RNG states |
| `chronicle.jsonl` | append-only events |
| `story_state.json` | threads, factions, NPC memory, pinned facts, arc |
| `rules/v{N}/` | `manifest.json`, optional `content.json`, `laws/law_*.json`. Versions created by prayer are stored in `~/.local/share/udom/runs/<run_id>/rules/` |
| `ai_cache/` | `<request_hash>.json` with request, response, model, latency, accepted flag |
| `agy_sessions/` | transcripts of the run's `agy` calls, plus `index.json` (D-30) |
| `ai_calls.jsonl` | every AI call of the run with request and answer, at most 8 MB (D-181) |
| `queue.json` | pending generation requests |

- Permadeath: the run directory moves to `graveyard/` (kept for the Legends export and debugging), and play from it is refused.
- Pictures of all runs stay in `gallery/` in the data folder, also after death (D-34).
- `gallery/library/<folder>/<name>-<color>-<traits>_<n>.webp` holds one picture per file, with its description in the EXIF data. `run_<seed>.json` only lists which pictures a run uses, by an ID made from the pixels, so files can be renamed (D-43).
- `gm/picture_sync.py` merges that folder with the `pictures` branch in a background thread. It only adds files, and uploads only if `share_pictures` is on (D-44).
- `sounds/packs/<run_id>.json` holds the sounds the AI made in one game. `sound/sync.py` merges the folder with the `sounds` branch the way universes are shared, and joins two packs of the same game. It uploads if `share_universes` is on (D-195). `gone` in a pack marks deleted music, and `sounds/deleted_tunes.json` counts deletions on this machine only (D-215).
- XDG paths: `$XDG_DATA_HOME` (default `~/.local/share/udom`) and `$XDG_CONFIG_HOME` (default `~/.config/udom/settings.json`).
