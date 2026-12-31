# AI pipeline

## 1. AIProvider

```python
class AIRequest:   role: str; kind: str; schema_id: str; prompt: str; context: dict; max_latency_s: float; priority: int
class AIResponse:  data: dict | None; raw: str; model: str; latency_s: float; usage: dict | None; error: str | None

class AIProvider(Protocol):
    async def generate(self, req: AIRequest) -> AIResponse: ...
```

**Backends:**

| Backend | When | Notes |
|---|---|---|
| `ReplayBackend` | tests, debugging, replays | Looks up responses by request hash. Missing → error (tests) or fallback (play) |
| `CliBackend` | default live backend | Runs `agy -p "<prompt>" --output-format json --json-schema <schema.json> --model <id> --effort <lvl> --print-timeout <s>` in an **empty scratch working dir**. These flags were checked with `agy --help`. How to disable agent tools is an open item (spike M0.5). **Never** pass `--dangerously-skip-permissions` |
| `SdkBackend` | optional, later | PyPI package `google-antigravity`, async `Agent`. Per the bundled offline reference it needs `GEMINI_API_KEY`. Not yet checked against the live docs |

Each call's `agy` session is moved to the run's `agy_sessions/` (D-30). `RoutingAIProvider` notes every finished call, local or online, in the run's `ai_calls.jsonl`, which Settings shows with `i` (D-181). Answers from the cache are not calls. Every request and response is stored in the run's `ai_cache/`. The cache key is `sha256(kind, schema_id, prompt, context, model)`.

## 2. Roles, models and default budgets

Model ids come from `agy models` on this machine (2026-12-26). Defaults go in `config.py` and are overridable in `settings.json`. Tune them after spike M0.5 measures latency.

| Role | Name in Settings | Used for | Default model | Fallback model | Per-run cap |
|---|---|---|---|---|---|
| `gm` | Chat and story | GM chat, free-text actions, dialogue | `gemini-helium-low` | `gemini-4-hydrogen-low` | none |
| `autopilot` | Autopilot | decisions while the GM plays the hero | `gemini-helium-low` | `gemini-4-hydrogen-low` | none |
| `flavor` | Narrator | narration of moments, rumors, epilogue | `gemini-4-hydrogen-low` | — | 600 calls |
| `genesis` | World building | world concept, laws, pantheon, themed content, loading scene | `gemini-4-neon-medium` | `gemini-4-carbon-medium` | 20 calls |
| `content` | World growth | new monsters, items and places while playing | `gemini-helium-low` | `gemini-4-hydrogen-low` | 100 calls |
| `sound` | Sounds | voices of creatures, new sounds of places, music (`sound/ai.py`) | `gemini-helium-low` | `gemini-4-hydrogen-low` | 60 calls |
| `law_patch` | Prayers | prayer patches | `gemini-4-neon-medium` | `gemini-4-carbon-medium` | 40 calls |
| `minor` | Small jobs | theme ideas, backstory, mists, picture checks, cursor colors | `gemini-4-hydrogen-low` | `gemini-helium-low` | 100 calls |
| `illustration` | Pictures | GM chat pictures, up to 100 per call | `gemini-4-hydrogen-low` | `gemini-4-neon-low` | 40 calls |

These are the models of the preset *Online light*. `ai/presets.py` holds what the other presets change. The loading scene always uses `gemini-4-neon-low`, because the player waits for it. Settings from before 2026-12-31 had ten roles; `config.py` maps them when it loads the file.

**Measured on 2026-12-31** (seconds per call, few samples):

| Task | Results |
|---|---|
| Autopilot | `helium-low` 5-6, `helium-medium` 5-7, `hydrogen-medium` 7-9, `neon-low` 9, `neon-medium` 11-14, local `gemma4:12b` 4-5 once loaded. The five online models gave valid orders in all 20 tries. |
| Narrator | `hydrogen-low` 7, `helium-low` 7, `hydrogen-medium` 10 with no better text |
| World concept | `helium-medium` 11, `neon-low` 16, `neon-medium` 17, `neon-high` 37 |
| Local world | `gemma4:12b` 7-8 minutes on an M3 Pro, one request after another. Two test worlds had all parts, one after a second try for the places. |
| Local prayer | `gemma4:12b` 6-8, all 9 valid. `qwen3.5:4b` 6-12, all 8 valid, but several did something else than asked. |
| Epilogue | `helium-low` 6, `hydrogen-low` 7, `neon-low` 9, `neon-medium` 14 |

- Neon and Carbon availability depends on the user's plan, according to the bundled Antigravity guide. If a model call fails with an availability error, the backend switches to that role's fallback model for the rest of the session.
- When a role's cap is reached, that role uses the offline fallback generators and templates. The UI shows the **"divine attention"** meter: the remaining budget across roles.

## 3. Request kinds and schemas (`udom/ai/schemas/`)

| Kind | Output (abridged) |
|---|---|
| `world_concept` | name, premise, tone, cosmology, 3 seed conflicts, aesthetic (glyph and color hints) |
| `ruleset_code` | `{"laws": [<JSON law>], "design_notes": str}` (law format: RULES_API.md §5) |
| `pantheon` | gods: id, name, domain, alignment, temperament, likes, dislikes, law affinities, altar glyph and color |
| `genesis_content` | themed names and descriptions for numbered slots, in four parallel calls: people, items, monsters, places (D-29) |
| `creature_voices` | per creature: id, pitch curve, length, repeats and tone of its voice (D-189) |
| `place_sounds` | ten sounds of the place around the hero: name, flavors, pitch and color curves, noise, repeats (D-194) |
| `world_music` | the music style of a world and a piece for each of seven moods: chords, melodies, figure, drums, instruments (D-198) |
| `character_backstory` | backstory, starting situation, 2–3 initial thread seeds, starting location concept |
| `overworld_chunk` | width, height, rows[], legend{glyph: terrain_id}, locations[{pos, kind, name, brief}], edge notes, description |
| `level` | rows[], legend, features[], exits[], entity placements[{pos, template_ref or inline template}], description, level feeling |
| `entity_batch` | monster, item and NPC templates that conform to the ruleset's `define()` schema |
| `director_brief` | what the next frontier location should be: theme, purpose, threads advanced, danger |
| `gm_outcome` | outcome ops (see STORY_AND_GODS §4) plus narration |
| `dialogue_turn` | NPC line, options, outcome ops |
| `law_patch` | `{"action": "add|remove|replace", "law_id", "py"?, "codex_text", "cost": {...}, "god_reaction"}` |
| `epilogue` | title and text for the death screen |

Each prompt template contains:
1. A role preamble.
2. The **World Laws summary** (compact).
3. The relevant story-state slice.
4. The request-specific brief.
5. A schema reminder.
6. For code requests, few-shot excerpts from the stock ruleset.

## 4. Generation pipeline

```mermaid
flowchart LR
    REQ["Request (from Director, Genesis, Prayer, GM)"] --> CALL["AIProvider.generate"]
    CALL --> SCHEMA{"JSON schema valid?"}
    SCHEMA -- no --> REPAIR["Repair prompt with errors (max 2)"] --> CALL
    SCHEMA -- yes --> VAL{"Domain validators"}
    VAL -- "fixable" --> FIX["Deterministic repair"] --> VAL
    VAL -- "unfixable" --> REPAIR
    VAL -- ok --> POW{"Power check (sim)"}
    POW -- "out of band" --> TUNE["Tuner: numeric scale"] --> POW
    POW -- "unfixable" --> REPAIR
    POW -- ok --> ACCEPT["Accept: store and cache"]
    REPAIR -- "attempts exhausted" --> FB["Fallback generator / refusal"]
```

| Kind | Domain validators |
|---|---|
| Laws (ruleset, law patch) | law schema → contract tests. Balance sims are available but skipped in game (RULES_API.md §6) |
| Maps | legend, size, connectivity, reachability, placements, chunk-edge continuity. The repair pass carves corridors and moves entities. Re-request if more than 15% of tiles change |
| Entities | schema against `define()`, references resolve, power band per danger level |
| Story updates | must not contradict pinned facts (checked against the canonical world store by id). Pinned facts are append-only |

## 5. Frontier pre-generation

- The **frontier** is every unvisited overworld chunk adjacent to a visited one, every unentered location on a known chunk, and the next level below or above the current dungeon level.
- **Priority:**
  1. Distance from the player in turns.
  2. Whether it lies in the direction of the player's current quest.
  3. Whether the Director marked it as story-relevant.
- The queue stays 1–2 steps ahead. Requests that become irrelevant are cancelled.
- **Mists:** if the player enters something not yet generated, show a "mists of the unwritten" screen with flavor and a progress line. After a timeout (default 20 s), the fallback generator produces it. When budget allows, AI flavor text for fallback content is requested afterwards.

## 6. Offline mode

- `udom --offline`, no agy binary, or failed auth means: stock ruleset, fallback generators, template text, and no GM free-text (the generic skill-check fallback applies).
- The game shows an "Old Law" banner.
