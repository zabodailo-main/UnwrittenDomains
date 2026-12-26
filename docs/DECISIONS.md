# Decision log

Format: `D-<nr> — <title>` · status (accepted / default-pending-confirmation / superseded) · date.

## Accepted (from the planning interview, 2026-12-26)

- **D-01 — Name.** Unwritten Domains. Directory `UnwrittenDomains` (CamelCase, no spaces). The Python package and command are `udom`, because PEP 8 package names are lowercase. Tagline: *"No map. No lore. Only what you live."*
- **D-02 — Stack.** Python with stdlib `curses`, and stdlib-only runtime dependencies where possible. Development uses pytest, hypothesis and ruff in `.venv`. SteamOS has no system pip, so `python3 -m venv` is used (checked: it works and includes pip 26.1.2).
- **D-03 — AI generates everything.** That includes raw map layouts. The engine validates, repairs and renders.
- **D-04 — Turn resolution.** The engine resolves standard turns and combat. agy acts as GM for unusual actions only, through structured outcomes. The engine rolls all dice.
- **D-05 — (superseded by D-27) Ruleset generated at genesis**, core stats included, as **Python code**. This carries a known security risk, mitigated by D-06.
- **D-06 — (superseded by D-27) Sandboxing is mandatory.** bwrap (0.12.0 installed at `/usr/bin/bwrap`) is the security boundary. The AST gate is defense in depth. Fail closed.
- **D-07 — Core and laws are separate.** `core.py` is fixed after genesis. Laws are hook modules, so "one law per prayer" can be enforced structurally.
- **D-08 — Prayer patches** are bounded: one law per prayer, with costs, through the full pipeline.
- **D-09 — Balance** comes from Monte Carlo simulation, a power budget and a numeric tuner. No rubber-banding.
- **D-10 — Races and classes** are generated per world from the World Laws.
- **D-11 — Latency.** Background frontier pre-generation, a mists screen, then fallback.
- **D-12 — Offline fallback.** The stock ruleset "The Old Law", procedural generators and templates.
- **D-13 — Permadeath.** Legends carry over into future worlds.
- **D-14 — Ending.** An emergent arc with a convergence-triggered climax and an epilogue.
- **D-15 — World structure.** ADOM-style: an overworld of chunks, plus locations generated when discovered.
- **D-16 — Input.** Keyboard first. Steam Deck controller support in M10.
- **D-17 — AI cost.** Per-run role budgets, with models per role (see AI_PIPELINE §2).
- **D-18 — Process.** agy agents implement milestone by milestone. A human review gate closes each milestone.
- **D-19 — Location.** `~/Projects/UnwrittenDomains`, a git repo with branch `main`.

## Defaults pending confirmation

These were open questions. Sensible defaults are chosen so work can proceed. Change them here.

- **D-20 — Content limits.** Any genre the theme asks for (originally dark fantasy only, see D-29), roughly a "Teen/16+" ceiling: violence, death, horror, cults and moral ambiguity are allowed. No sexual content, no real-world hate or extremist content, no real people. The tone slider at genesis ranges from *whimsical* through *heroic* to *grim*, and every setting stays within this ceiling. Enforced through prompt instructions plus a text post-filter for flagged terms.
- **D-21 — Target run length.** A victorious run takes **6–10 hours**. That's shorter than ADOM, which keeps AI cost and story coherence manageable. Configurable as short (3–5 h) or long (12+ h), which mainly scales the number of threads and the danger-level progression.
- **D-22 — Genesis theme input.** Both options: a menu of 8 seed themes (e.g. *Drowned Kingdom*, *Clockwork Theocracy*, *Ashen Steppe*, *Fungal Underdark*, *Frozen Necropolis*, *Sky-Archipelago*, *Dying Sun*, *Feral Gods*), free text, and *Surprise me*.
- **D-23 — Display.** Minimum 80×25. Overworld chunk size 64×32, dungeon level 80×21 (ADOM-like). Colors use 8/16-color curses, with 256 colors used if available.
- **D-24 — Task runner on SteamOS.** Accepted · 2026-12-26. SteamOS does not ship GNU `make` (nor `gmake`/`ninja`/`just`/`uv`), and system package installs are disallowed. `Makefile` is kept for portability, and `tools/dev.py` mirrors the exact same targets (`setup`, `play`, `test`, `lint`, `fmt`, `sim`, `spike-agy`, `spike-sandbox`) using stdlib Python.
- **D-25 — Autonomous self-review at milestone gates.** Accepted · 2026-12-26. The user asked the agent to self-review milestone gates and proceed through remaining milestones, pausing to ask the user only for genuinely important decisions or blockers. Demo scripts (`docs/demos/Mx.md`), `PROGRESS.md` updates, and `mX-done` tags are still produced at every gate.
- **D-26 — Live monolithic `ruleset_code` timeout.** Accepted · 2026-12-26. In live M4.5 trials via `agy -p`, `world_concept` succeeded cleanly (`gemini-4-neon-high`, 23.4 s, 15,578 tokens), whereas monolithic `ruleset_code` (full `core.py` + 5 laws in one JSON string) timed out on `neon-high` (92.2 s), `neon-medium` (152.3 s), and `helium-medium` (62.1 s). Genesis safely falls back to the trusted reskinned stock ruleset (`created_by="stock_fallback"`). Follow-up optimization: split `ruleset_code` into smaller sequential calls (`define` data, compact `core` functions, individual law modules).
- **D-27 — Declarative JSON World Laws supersede D-05/D-06.** Accepted · 2026-12-26. Replaced AI-generated Python rulesets and the Linux-only `bwrap` sandbox with validated declarative JSON World Laws (`src/udom/rules/laws.py`) interpreted safely in-process over the trusted bundled `stock/core.py`. Completely removes `bwrap`, `src/udom/sandbox/`, and `src/udom/rules/gate.py` so full live AI Genesis, altar law patching, and balance simulation work identically on Linux, SteamOS, and macOS with lower latency, memory, and AI token cost.
- **D-28 — Illustrations and the Pillow dependency.** Accepted · 2026-12-26. The user asked for `agy`-made pictures shown as ASCII art in the GM chat. The stdlib cannot decode JPEG, so Pillow becomes the only runtime dependency. It is imported lazily: without it the game runs and only `/draw` is refused with a setup hint. Each call requests one 10×10 sprite sheet, which is sliced into up to 100 pictures cached in `gallery/<run_id>.json`. The first sheet starts after world generation, before character creation, and never blocks play. Image calls add a single `generate_image(*)` allow rule to the usual deny list, and the image is read only from the folder of the returned `conversation_id`, never from a path the model reports.
- **D-29 — Themed content packs.** Accepted · 2026-12-26. The user's "fallout4-based" world still had elves, swords and temples, because only the concept, laws and gods followed the theme. Genesis now also writes `content.json`: names, descriptions, colors and some glyphs for peoples, classes, skills, abilities, items, monsters and places. It is keyed by stock id and cannot change ids, stats or balance, so the balance simulator stays valid. The AI sees neutral slot numbers instead of the stock names, so fantasy names don't leak in. Invalid or missing slots keep the stock name, and the game lists those parts in the log. A theme naming an existing franchise gets original content in the same genre. Runs without a pack load unchanged. Not covered: genre-specific mechanics such as crafting stations, and AI-made maps.
- **D-30 — The game files its own `agy` sessions.** Accepted · 2026-12-26. Every `agy -p` call leaves a saved session, which filled the user's `/resume` list. After each call the transcript and pictures are copied to `agy_sessions/` in the run's folder, then the session is deleted with `agy conversations clean --yes <id>` and its leftover `brain/<id>` folder is removed. Only ids from the game's own calls are touched, and nothing is deleted before its transcript is copied. The GM chat session stays in `agy` while the saved game continues it. `index.json` tracks running calls and failed deletes, so they are finished when the run is next played. At death the folder moves to the graveyard with the run.
