# Story engine, GM, gods and legacy

## 1. Chronicle

An append-only log (`chronicle.jsonl`) of typed events:

```json
{"turn": 1234, "type": "kill|spare|talk|choice|discover|enter|near_death|pray|law_change|quest|betray|gift|theft|death",
 "actors": ["e:17", "npc:mara"], "place": "lvl:crypt_2", "summary": "Spared the hollow knight Mara after she begged.",
 "weight": 0.8, "tags": ["mercy", "undead"]}
```

- Weights come from engine heuristics: uniques, near-death, choices and prayers score high, routine kills score low.
- Rules can add events through the `chronicle` op.

## 2. Story state

```text
premise, tone, world_name
threads: [{id, title, status: seeded|active|converging|resolved|abandoned, tension 0..1,
           involved: [entity/npc/god/place ids], hooks: [str], last_touched_turn}]
factions: [{id, name, stance_to_player -100..100, goals}]
npcs: {id: {name, persona, memory: [str ≤ 12], alive, location}}
places: {id: {name, kind, discovered, brief}}
gods: {id: {piety, favor_events: [...]}}
pinned_facts: [{id, text, source_event}]   # canonical; append-only; must never be contradicted
arc: {phase: awakening|rising|convergence|climax|epilogue, convergence_score 0..1, antagonist_ref?, climax_place?}
```

**Summarizer:**
- Runs every 25 weighted-events-worth (default) or on a location change.
- Sends the delta to the `summarize` role, which returns a `story_update`.
- A validator checks the update against the pinned facts and the canonical world store, which holds the ids of entities that exist or died.

## 3. Director and emergent arc

- **Inputs:** story state, player power (from the sim-calibrated level), frontier, pacing history (recent tension), and remaining budget.
- **Outputs:** a `director_brief` for each frontier slot. It says which threads the slot advances, its danger level, its mood, and whether it holds an altar, a town or a quest-giver.
- **Pacing:** keep a rest/tension rhythm. After a high-tension location, prefer a safe town or a quiet region.

**Arc phases:**
1. **Awakening:** 2–3 seeded threads from the backstory.
2. **Rising:** threads multiply up to a maximum of 6 active ones. The Director prefers to reuse existing NPCs, places and gods over inventing new ones (the reuse ratio target is ≥ 40%).
3. **Convergence:** reached when `convergence_score` ≥ 0.6. The score is computed from shared involved ids across threads, summed tension, and player danger level relative to the target. The Director then merges threads toward one antagonist, place or god, foreshadows, and generates rumors and omens.
4. **Climax:** a generated climax location with a unique encounter and an arc-specific win condition. The engine verifies it through typed quest objectives.
5. **Epilogue:** a generated epilogue, Legends entry, and run end (victory).

**Quests** use typed objectives the engine can verify: `goto(place)`, `kill(entity|template)`, `fetch(item, to)`, `talk(npc)`, `survive(turns, place)`, `choose(options)`, `deliver`, `escort`. agy proposes them, and the engine tracks them.

## 4. GM adjudication (free-text actions)

- **Command:** `&` (configurable) opens a text prompt, for example *"I pour the holy water into the cursed well"*.
- **Context packer:** visible tiles near the player, adjacent entities, inventory summary, relevant laws (the Codex mechanics text), active threads, and recent chronicle lines.
- **Outcome schema.** agy returns narration plus **outcome ops**, drawn from the effect-op set ([RULES_API.md §4](RULES_API.md)) extended with:

| Outcome op | Meaning |
|---|---|
| `check` | `{stat_or_skill, difficulty, on_success: [ops], on_failure: [ops]}`. The **engine** calls the rules' `skill_check` and rolls. agy never decides dice |
| `start_dialogue` | npc id |
| `faction` | faction id, delta |
| `quest_update` | quest id, objective, status |
| `thread_touch` | thread id, tension delta |
| `transform_terrain` | pos, terrain id (only terrain types the ruleset knows) |
| `impossible` | reason (in fiction), no turn cost |

- **Limits:** a maximum of 10 ops and a power cap. The `damage`, `heal` and `give_item` amounts are bounded by the current danger band. Item creation is only allowed from existing templates or from a generated template that passes the entity pipeline.
- Each use costs game time (default 1 turn) and `gm` budget.
- **Without budget:** fall back to a generic `check` of the best-matching stat (keyword map) with generic narration.

## 5. Gods, altars and prayer

- **Pantheon** (generated at genesis): 5–9 gods, each with a domain, an alignment, likes and dislikes (deeds the engine records, plus world-specific phrases the GM judges), a temperament, and **law affinities**, meaning the laws the god champions.
- **Altars:** the Director places them (target: about 1 per 3–5 locations, more often for gods relevant to the story). They are aligned to a god. Converting, desecrating and sacrificing are ADOM-style actions resolved by the rules.
- **Piety:** engine-tracked counters per god. Each turn the engine compares the player's new chronicle events with the gods' likes (+3) and dislikes (-4). A god reacts at most once per 20 turns. `DEEDS` in `gods/piety.py` lists the deeds it can notice. The GM judges all other likes when the player attempts a free-text action, using the `piety` op. There is a prayer timeout (from `define()["piety"]`).

**Prayer flow:**
1. **Pray at an altar:** if piety and timeout allow, the god's reaction is generated.
2. **Choice:** the god offers 2–3 boons (pre-generated during idle time, so prayer feels instant) or the player makes a free-text petition.
3. **`law_patch` request:** add, remove or replace **exactly one** JSON law, together with a cost proposal (piety, alignment shift, rival wrath, a required quest, a curse) and the god's reaction.
4. **Pipeline:** guardrails → law schema → contract tests. The law-patch balance band (BALANCE.md §4) is not run in game yet.
5. **Accepted:** a new `rules/v{N+1}`, re-validation and re-tuning of existing world entities, a Codex entry (who, when, which god, old vs. new text), chronicle and story updates, and rival gods react.
6. **Rejected:** the god **refuses** in the fiction ("The heavens will not bend so far"). There is no cost, and the timeout is halved.

**Guardrails:**
- At most 12 active laws.
- **Great laws** (flagged at genesis, 1–2 per world) can't be removed.
- Each god patches only laws it has an affinity with, or adds new ones in its domain.

## 6. Legacy

- **On death:** a Legends entry goes to `$XDG_DATA_HOME/udom/legends.jsonl` with name, race, class, world name, deeds (the top 10 chronicle events by weight), cause of death, notable gear, the gods served and the laws changed.
- **In new worlds:** the Director gets up to 3 legend summaries and may weave them in as a ghost, a grave with loot, a cult, an artifact or a folk tale. A legend never appears twice in the same world.
- **Hall of Legends** screen in the main menu.
