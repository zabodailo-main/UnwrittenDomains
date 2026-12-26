# Unwritten Domains

> *No map. No lore. Only what you live.*

A terminal roguelike in the spirit of ADOM. There is no pre-made world. At startup an AI writes the **laws of reality**, the gods, the races and the classes. As you play, it writes the land, its people and the plot from what your character has actually lived. Laws change only when you pray at altars, and every creation runs inside a `bwrap` sandbox and is balanced by simulation.

## Install & Run

Requires **Python ≥ 3.12** (Linux / SteamOS / macOS). `bwrap` (Linux) is required for AI-authored Python rulesets and altar law patches; on macOS (or Linux without `bwrap`), live `agy` runs in **AI World + Stock Rules** mode (AI worldbuilding, story, maps, dialogue, and GM chat stay live while trusted stock rules run in-process).

```sh
python3 tools/dev.py setup   # create .venv and install editable package + dev tools
.venv/bin/udom --offline     # play offline with The Old Law stock ruleset
.venv/bin/udom --deck        # launch with the Steam Deck keymap preset
.venv/bin/udom               # live AI Genesis (when agy + bwrap are available)
```

> On systems with GNU `make`, `make setup`, `make test`, `make lint`, and `make play` mirror `tools/dev.py`.

## CLI Flags

| Flag | Purpose |
|---|---|
| `--offline` | Play offline using **The Old Law** stock ruleset |
| `--deck` | Use the Steam Deck controller-friendly keymap preset |
| `--god-mode` | Start with God Mode enabled (omniscient map & GM chat editing) |
| `--seed N` | Specify a deterministic world seed for a new run |
| `--new` | Start a new run even if a save exists |
| `--continue` | Continue the most recent saved run |
| `--sim` | Run the headless balance simulator and print summary metrics |
| `--legends` | Print the Hall of Legends (`legends.jsonl`) and exit |
| `--version` | Print package version and exit |

## Controls

| Key | Action |
|---|---|
| `hjkl` / arrows / numpad | Move / bump-attack / open door (`yubn` / `7913` diagonal) |
| `.` / `5` | Wait one turn |
| `,` / `g` / `d` | Pick up / drop item |
| `i` / `e` / `q` / `t` | Inventory / equip / use / throw |
| `z` / `a` | Class ability |
| `>` / `<` | Descend / ascend stairs or enter/leave location |
| `;` / `x` | Look mode |
| `@` | Character & skills sheet (spend level-up stat/skill points) |
| `/` | Docked Game Master AI chat & God Mode (`/model`, `/think`, `/god`) |
| `&` | Free-text GM action (engine-rolled skill checks) |
| `T` | Talk to adjacent NPC (memory-persistent dialogue) |
| `P` | Pray at an altar (staged single-law patch via AST gate + `bwrap`) |
| `C` / `K` / `L` / `M` | Chronicle / Codex / Hall of Legends / Message Log history |
| `m` / `Tab` | Categorized Quick Action Menu |
| `=` | Settings (themes, ASCII/Unicode glyphs, mists timeout) & AI Budget dashboard |
| `?` / `S` / `Q` | Help / Save & Quit / Quit without saving |

See [docs/STEAM_DECK.md](docs/STEAM_DECK.md) for Steam Input template mappings and small-screen tips.

## Offline vs Live AI
- **Offline mode (`--offline`)** runs completely deterministically with zero network calls using The Old Law stock ruleset, curated offline prayer boons, keyword-based GM skill checks, and fallback map/dialogue generators.
- **Live AI mode** uses `agy -p` with explicit deny permissions (`--settings`) and enforces AST static gating, SHA-256 manifests, and `bwrap` namespace isolation (fail-closed) on every generated Python ruleset and prayer law patch. When `bwrap` is unavailable (e.g., on macOS) and `agy` is installed, a new run automatically uses **AI World + Stock Rules** mode so all AI narrative, world concept, pantheon, map, dialogue, and GM chat features work natively alongside the trusted stock ruleset.

## Verification
```sh
python3 tools/dev.py lint
python3 tools/dev.py test
```

See [docs/PROGRESS.md](docs/PROGRESS.md) and `docs/demos/M0.md`–`M10.md` for milestone summaries and measurements.
