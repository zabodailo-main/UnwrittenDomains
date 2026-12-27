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
| `i` / `e` / `q` / `t` | Inventory (pick an item for its page) / equip / use / throw |
| `D` / `Z` | Drink / sleep |
| `z` / `a` | Class ability |
| `>` / `<` | Descend / ascend stairs or enter/leave location |
| `;` / `x` | Look mode |
| `@` | Character & skills sheet (spend level-up stat/skill points) |
| `/` | Docked Game Master AI chat, autopilot & God Mode (`/draw`, `/model`, `/think`, `/god`) |
| `&` | Free-text GM action (engine-rolled skill checks) |
| walk into a merchant | Trade |
| `T` | Talk to adjacent NPC (memory-persistent dialogue) |
| `P` | Pray at an altar (single-law declarative JSON patch + contract check) |
| `C` / `K` / `L` / `M` | Chronicle / Codex / Hall of Legends / Message Log history |
| `m` / `Tab` | Categorized Quick Action Menu |
| `=` | Settings (themes, ASCII/Unicode glyphs, mists timeout) & AI Budget dashboard |
| `?` / `S` / `Q` | Help / Save & Quit / Quit without saving |

See [docs/STEAM_DECK.md](docs/STEAM_DECK.md) for Steam Input template mappings and small-screen tips.

### World themes

Any theme works, not only fantasy: press `t` ("Type your own theme") and enter, for example, `1920s gangster city`. The AI then names and describes the peoples, classes, skills, items, creatures, places and gods to match. The mechanics stay the same in every world. If a part can't be written, the game keeps its stock names and says so in the log.

### Generation log

While a world is generated, the newest steps and problems are listed on the screen. Press `l` for the whole log.

### Autopilot

In the GM chat (`/`), tell the GM where to go and it walks your hero there while you watch: `lets pick that axe north-west`, `explore the dark areas`, `go to the stairs`, `walk east 5`.

- Every step is a normal turn, so monsters move too. A walk to a known place takes about three seconds. Exploring lasts until something turns up.
- The GM stops and asks what to do when an enemy appears or reaches you, you are hurt, or an item, a person, stairs, an altar or an entrance comes into view. Any key stops the walk. `continue` resumes it.
- It uses only tiles you have seen and avoids hazards. It never attacks, uses items or takes stairs.
- Plain orders like these cost no AI call and work offline. Other wordings go to the GM model, which can start the same walk.

### Fight math

Under each blow, the log shows the math in cyan:

```
> Wanderer hits Hungry Ghoul for 9.
  d20 17+11.6=28.6 vs 12.8 | 10 dmg (3-7 +2..5) -1 armor (0-2) =9 | HP 12->3/18
```

- **To hit:** the d20 roll plus the attacker's bonus, against the target's defense. A 1 always misses and a 20 always hits.
- **Damage:** the rolled amount, then its range: the weapon's own dice plus the bonus from strength and skill. A critical hit adds `x1.5+1 crit`.
- **Blocked:** what armor takes off, then its range: the dice plus a sure bonus, such as `(0-4 +2)`. Better armor raises both. A hit always does at least 1 damage, and class abilities ignore armor.
- **Health:** before, after, and maximum.

Some monsters poison you or make you bleed when they hit: a 30% chance per hit, for 8 turns of poison or 5 of bleeding, at 1 damage per turn (2 from monsters of level 6 and up). The status row shows it in red after the place name. An antidote ends both. A world with its own theme has its own names for them.

Damage from poison, lava and other effects shows the health left too. Press `[M]` to scroll back through old fights.

### Food, water and sleep

The status area starts with a row of bars: HP, PP, food, water and sleep. A bar turns yellow, then red, as it runs low. A full one lasts about 1200 turns for food, 900 for water and 1800 for sleep.

- **Food:** eat with `q`. Every new dungeon floor and town has some.
- **Water:** `q` lists your waterskin first, above the items in your pack. It holds three drinks. `D` drinks from it at once.
- **Refilling:** stand next to water and press `q` or `D`, or just walk into the water. You drink your fill and the skin is full again. Every new dungeon floor has a spring in a wall, and new towns have a well. With an empty skin, `D` points to the nearest water you have seen.
- **Drinks:** flasks of water and cider drop from creatures, lie in containers and are sold by merchants. Potions quench only a little thirst.
- **Sleep:** `Z` sleeps until you are rested and slowly heals you. An enemy, a wound, hunger, thirst or any key wakes you. You can't fall asleep with an enemy in view.

You are warned at 30 and weakened at 10. With no food or water left you lose 1 HP every 4 turns.

### Bosses

Every dungeon has 3 to 5 floors, and the log says how many when you enter. A boss rules the last one and drops a unique item, better than any ordinary gear of its kind. Come prepared: starting gear is rarely enough in dangerous dungeons.

### Loot and gold

- About half of the creatures you kill drop an item that suits them: beasts mostly food and drink, the undead mostly gear, the rest anything. Dangerous ones drop better things.
- Gold falls to the floor too. Walk onto it to collect it. Haggling and finesse skills raise the amount.
- Every new dungeon floor has one to three containers (`&`) with gold, and often items. Walk onto one to open it. The items end up at your feet.
- The last floor also has the main chest, next to the boss. It holds the most gold and three good items.

### Merchants

A merchant (`t`, magenta) stands at every dungeon entrance. Walk into them to trade: `TAB` switches between buying and selling, and the screen shows how an item compares with yours. New goods arrive after 1500 turns.

Prices depend on charisma, including worn items, and on trade skills such as persuasion or haggling. With charisma 10 and no such skill, you pay 115% of an item's value and get 35%. The best terms are 55% and 50%. Take off what you wear before you sell it.

### Item pages

The inventory lists what you wear first, then your pack in colored sections: weapons, apparel, food and drink, potions and scrolls, and the rest. Identical items share a row with their number (`x2`), and an action takes one of them. Move with the arrows and press `ENTER`, or press the item's letter. The page shows the item's picture, its stats and what changes if you put it on. From there you can equip, use, throw or drop it. An item without a picture gets one drawn in the background, unless automatic pictures are off.

### Illustrations

In the GM chat (`/`), ask to see something ("show me the cave rat") or type `/draw <subject>`. `agy` draws it with its image tool and the game turns the picture into colored ASCII art. This takes about 30-60 seconds and you can keep playing meanwhile.

- One drawing call returns a sheet of up to 100 pictures. A new world draws its first sheet in the background while you create your character: its monsters, items, gods, peoples and common places. They are saved per run, so asking for one of them shows it at once and uses no quota.
- `/draw` alone draws the current scene. `/draw new <subject>` always draws a new version.
- One picture costs as much as a full sheet, so no cell is left empty. Your subject gets four designs, and the other cells go to creatures and items of your world. Ask for the same subject again to see its next design.
- Designs can have animation frames, which move in the chat, in `/view` and on item pages. Pictures drawn by older versions stay still.
- Pictures from all your games form a library that is used before anything new is drawn. A creature or item reuses a picture with the same name, or of the same type and color, and the caption says so: `Cave Rat (library: Pendulum Ram)`. If the library covers most of a new world, its first sheet isn't drawn either.
- Offline, or while drawing is paused, you get the best match in the library, even if that is only something of the same sort. `/library` counts the pictures by type and color.
- Each picture is a small WebP file in `~/.local/share/udom/gallery/library/<folder>/`, about 7 KB, and more if it moves. Folder and file name say what it shows: `elves/dark_elf-grey-hooded-archer_0.webp`. `/draw dark elf` finds it by those words without drawing.
- A name holds up to 10 pictures, `_0` to `_9`. After that nothing new is drawn for it, not even with `/draw new`, and you see the existing ones in turn.
- You can rename or move the files, or add your own `.webp` files.
- The game downloads shared pictures from the `pictures` branch of this repository when it starts. `/library sync` does it at once. `/library share on` also uploads yours, which needs push rights to the repository. **Everything uploaded is as public as the repository**, including the names you typed after `/draw`.
- All amounts of your world's money share one set of designs, shown in turn. Pictures that older versions drew for single amounts are among them.
- You can also draw on the web, for example while the picture quota is used up. `/web <subject>` makes the prompt for a full sheet and copies it. Paste it into an image tool such as gemini.google.com, download the picture and type `/import`. That adds the newest fitting picture from `~/Downloads`; `/import <file>` takes another one. `/web` alone fills the sheet with what your world still lacks. `/import` always belongs to the last `/web` prompt of the same world, and one prompt can be used for several pictures. Both work offline.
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
