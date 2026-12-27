# Unwritten Domains

> *No map. No lore. Only what you live.*

A terminal roguelike in the spirit of ADOM. There is no pre-made world. At startup an AI writes the world concept, its **declarative World Laws**, the pantheon, and your origins. As you play, it writes the land, its people and the plot from what your character has actually lived. Laws change only when you pray at altars, and every law is validated against a closed declarative JSON schema and a contract test suite — with **zero OS sandbox dependency** across Linux, SteamOS, and macOS.

## Install & Run

Requires **Python ≥ 3.12** (Linux / SteamOS / macOS). The only runtime dependency is Pillow, used for illustrations. After pulling an update, run setup again to install new dependencies. macOS ships Python 3.9, so install a newer one first (`brew install python@3.12`) and run setup with `python3.12`.

```sh
python3 tools/dev.py setup   # create .venv and install editable package + dev tools
.venv/bin/udom --offline     # play offline with The Old Law stock ruleset
.venv/bin/udom --deck        # launch with the Steam Deck keymap preset
.venv/bin/udom               # live AI Genesis (when agy is available)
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
| `--continue` | Continue the most recently saved run |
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
| `/` | Docked Game Master AI chat & God Mode (`/draw`, `/model`, `/think`, `/god`) |
| `&` | Free-text GM action (engine-rolled skill checks) |
| `T` | Talk to adjacent NPC (memory-persistent dialogue) |
| `P` | Pray at an altar (single-law declarative JSON patch + contract check) |
| `C` / `K` / `L` / `M` | Chronicle / Codex / Hall of Legends / Message Log history |
| `m` / `Tab` | Categorized Quick Action Menu |
| `=` | Settings (themes, ASCII/Unicode glyphs, mists timeout) & AI Budget dashboard |
| `?` / `S` / `Q` | Help / Save & Quit / Quit without saving |

See [docs/STEAM_DECK.md](docs/STEAM_DECK.md) for Steam Input template mappings and small-screen tips.

### World themes

Any theme works, not only fantasy: press `t` ("Type your own theme") and enter, for example, `1920s gangster city`. The AI then names and describes the peoples, classes, skills, items, creatures, places and gods to match. The mechanics stay the same in every world. If a part can't be written, the game keeps its stock names and says so in the log.

### Illustrations

In the GM chat (`/`), ask to see something ("show me the cave rat") or type `/draw <subject>`. `agy` draws it with its image tool and the game turns the picture into colored ASCII art. This takes about 30-60 seconds and you can keep playing meanwhile.

- One drawing call returns a sheet of up to 100 pictures. A new world draws its first sheet in the background while you create your character: its monsters, items, gods, peoples and common places. They are saved per run, so asking for one of them shows it at once and uses no quota.
- `/draw` alone draws the current scene. `/draw new <subject>` always draws a new version.
- Pictures from all your games form a library that is used before anything new is drawn. A creature or item reuses a picture with the same name, or of the same type and color, and the caption says so: `Cave Rat (library: Pendulum Ram)`. If the library covers most of a new world, its first sheet isn't drawn either.
- Offline, or while drawing is paused, the same type in another color will do. `/library` counts the pictures by type and color.
- No picture is ever deleted or overwritten. They are in `~/.local/share/udom/gallery/`, about 24 KB each. To share them between computers, copy the `run_*.json` files.
- `/view` shows the latest picture full screen. On small terminals, pictures open full screen by themselves.
- The animated scene on the world-creation screen is drawn for your theme and appears after about 20 seconds. For richer art that takes about 50 seconds, set the `loading_art` model to `gemini-4-neon-medium` in `settings.json`. The scene is saved, so the same theme shows it at once next time.
- Each run allows 40 drawing calls (`illustration` role in `settings.json`). Drawing new ones needs live AI.
- Pictures have their own Google quota, and AI credits don't cover it. When it runs out, drawing pauses until it resets and the GM chat tells you when that is.
- Colors look best on a 256-color terminal.

### AI credits

When your plan quota runs out, `agy` can continue on your Google AI credits. Turn it on with **Use AI Credits** in `/settings` inside `agy`, on each computer you play on. The GM chat shows the balance next to the quota bar, or `credits off`.

## Offline vs Live AI
- **Offline mode (`--offline`)** runs completely deterministically with zero network calls using The Old Law stock ruleset, curated offline prayer boons, keyword-based GM skill checks, and fallback map/dialogue generators.
- **Live AI mode** uses `agy -p` with explicit deny permissions (`--settings`). World Laws and altar prayer patches are **declarative JSON** evaluated safely in-process over the trusted bundled `core.py` (with schema checks, SHA-256 manifests, and zero AI-generated Python execution), so full online gameplay works identically on Linux, SteamOS, and macOS.

## Files
- Saves and legends: `$XDG_DATA_HOME/udom` (default `~/.local/share/udom`), also on macOS
- `agy` sessions: each run's `agy_sessions/` folder. The game moves its sessions there so they don't fill your `agy` `/resume` list. Only the current GM chat stays in `agy`, until the run ends or a new chat replaces it
- Settings and optional `keymap.json`: `$XDG_CONFIG_HOME/udom` (default `~/.config/udom`)

## Verification
```sh
python3 tools/dev.py lint
python3 tools/dev.py test
```

After pulling, follow [docs/TESTING.md](docs/TESTING.md), which includes the manual Steam Deck checks.

See [docs/PROGRESS.md](docs/PROGRESS.md) and `docs/demos/M0.md`–`M10.md` for milestone summaries and measurements.
