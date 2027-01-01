# Unwritten Domains

> *No map. No lore. Only what you live.*

A terminal roguelike in the spirit of ADOM. There is no pre-made world. At startup an AI writes the world concept, its **declarative World Laws**, the pantheon, and your origins. As you play, it writes the land, its people and the plot from what your character has actually lived. Laws change only when you pray at altars, and every law is validated against a closed declarative JSON schema and a contract test suite — with **zero OS sandbox dependency** across Linux, SteamOS, and macOS.

## Install & Run

Requires **Python ≥ 3.12** (Linux / SteamOS / macOS). The only runtime dependency is Pillow, used for illustrations. After pulling an update, run setup again to install new dependencies. macOS ships Python 3.9, so install a newer one first (`brew install python@3.12`) and run setup with `python3.12`.

```sh
python3 tools/dev.py setup     # create .venv, install deps, and best-effort local Ollama setup
python3 tools/dev.py update    # git pull --ff-only + rerun setup (updates deps + local LLM)
python3 tools/dev.py local-ai  # install/check Ollama (~/.local) and pull qwen3.5:4b
.venv/bin/udom --offline       # play offline with The Old Law stock ruleset
.venv/bin/udom --local-gm      # force local Ollama for GM chat + narrator
.venv/bin/udom --deck          # launch with the Steam Deck keymap preset
.venv/bin/udom                 # live AI Genesis (hybrid: local GM/narrator + agy when available)
```

Set `UDOM_SKIP_LOCAL_AI=1` (or pass `--no-local-ai` to `tools/dev.py setup` / `update`) to skip local Ollama installation.

> On systems with GNU `make`, `make setup`, `make update`, `make local-ai`, `make bench-local`, `make test`, `make lint`, and `make play` mirror `tools/dev.py`.

### Local LLM (Ollama) Resource Requirements

`qwen3.5:4b` (default) and the smaller `phi4-mini` run at Q4 quantization via Ollama (`~/.local/bin/ollama` on Linux/SteamOS — no `sudo` needed, safe on read-only rootfs):

- **Disk:** ~2.5 GB (`phi4-mini`) to ~4 GB (`qwen3.5:4b`); keep ~5 GB free for downloads/updates.
- **RAM / VRAM:** ~2.5–4 GB weights + ~1–1.5 GB KV cache at `num_ctx=8192` (~3.5–5.5 GB total while loaded; unloads automatically after 5 min idle, when no task in the Settings uses the model any more, and when you leave the game; the Ollama server itself keeps running and needs about 20 MB).
- **Stronger choice:** `gemma4:12b` follows orders a little better and invents less, but answers take about twice as long. It is also the only local model that builds worlds and answers prayers in *Local only*. It needs a 7.7 GB download and about 12 GB of memory while loaded, so use it on machines with 18 GB or more. Install it with `python3 tools/dev.py local-ai --model gemma4:12b`, then pick it in Settings with `L`.
- **In-game runtime setup:** on startup (when not `--offline` and local AI is enabled), `udom` checks Ollama, the configured model, and Linux/SteamOS Vulkan iGPU offload (`OLLAMA_IGPU_ENABLE=1`), consults `agy` (with a built-in fallback) to document exact steps and disk/RAM/CPU impact, shows a single in-place progress bar during install/pull, runs a live inference smoke test, and on any failure consults `agy` to diagnose, offer safe whitelisted fixes, and save Markdown code change proposals under `~/.local/share/udom/proposals/` if a code flaw is found.
- **AI model presets:** in Settings (`=`), `o` or the left and right arrows pick which models do the AI's work, and `d` returns to the default. `s` saves the choice.
- **New content:** in Settings, `e` turns off everything that the game makes for your world while you play: monsters and items at new levels, pictures, sounds, music, voices, tricks of luck and new laws. What the world already has stays in use, and prayers are answered with ready-made boons. The map still grows, because the game builds it without AI. The GM, conversations and the narrator go on, and so does the creation of a new world or hero, which you start yourself. Levels you gain while it is off bring nothing new later either. `s` keeps the choice for the next start. A world with 500 things is full and stops by itself. Kinds of creatures and items, laws, tricks of luck, sounds, voices and tunes count, pictures don't. In a full world `e` lets only the current game go on, and the save remembers it. `content_limit` in `settings.json` changes the number, and 0 means no limit.
- **Russian texts:** in Settings, `w` makes the AI write in Russian: worlds, creatures, items, dialogue, the GM and the narrator. `s` keeps the choice for the next start. The interface, built-in texts and everything you type stay English, except for names: a thing with a Russian name is called by it (`take the топор`). What a world already has stays as it is, so for a fully Russian world, switch first and then create it.
- **AI log:** in Settings, `i` lists the jobs of the selected task, `a` those of all tasks: when, what for, which model, how long, how many tokens. `ENTER` shows the full request and answer. The log is `ai_calls.jsonl` in the run's folder and is never shared.
- **Local model:** in Settings, `L` changes to the next model that Ollama has, such as `phi4-mini`. Every task that uses a local model changes with it, and the presets use it from then on. `l` switches local models on or off.
  - **Local only:** no online AI. With `gemma4:12b`, new worlds and prayers work as they do online, only slower: a world takes about 7 minutes (`s` skips the wait), a prayer about 10 seconds. The smaller models can't do this, so with them new worlds use The Old Law and prayers get stock boons. No new pictures are drawn. Pictures you already have still show. If Ollama isn't running, there is no AI at all. Sharing pictures and universes has its own settings.
  - **Mostly local:** online AI only builds worlds and answers prayers. No new pictures are drawn.
  - **Balanced (default):** chat, autopilot and narrator are local. World building, world growth, prayers, small jobs and pictures are online: they come rarely, and their results stay in the world.
  - **Online light:** everything online, with quick models for all that comes often.
  - **Online strong:** stronger models for chat, narrator, world building and world growth. The autopilot keeps the quick model, because it decides often.
  - **Full throttle:** the strongest model that still pays off in each task. The slowest, and it uses the most quota.
  - A model you pick for one task makes it **Custom**. `Off` in the model list switches the AI off for that task.
- **Per-aspect switching:** inside GM chat (`/`), run `/model roles` to view routing, `/model <aspect|all> <local|agy|id>` to switch any task (`gm`, `autopilot`, `flavor`, `genesis`, `content`, `sound`, `law_patch`, `minor`, `illustration`) between local Ollama and `agy`. Run `python3 tools/dev.py bench-local` to measure cold vs warm latency on your machine.

## CLI Flags

| Flag | Purpose |
|---|---|
| `--offline` | Play offline using **The Old Law** stock ruleset |
| `--local-gm [MODEL]` | Route GM chat and narrator to a local Ollama model (default: `qwen3.5:4b`) |
| `--ollama-host URL` | Override the Ollama server URL (default: `http://localhost:11434`) |
| `--no-local-ai` | Disable local Ollama probing/routing for this run |
| `--deck` | Use the Steam Deck controller-friendly keymap preset |
| `--god-mode` | Start with God Mode enabled (omniscient map & GM chat editing) |
| `--seed N` | Specify a deterministic world seed for a new run |
| `--new` | Start a new run even if a save exists |
| `--continue` | Continue the most recently saved run |
| `--load` | Choose which saved run to continue: the list shows when it was saved, the world, the hero's level and the place |
| `--sim` | Run the headless balance simulator and print summary metrics |
| `--legends` | Print the Hall of Legends (`legends.jsonl`) and exit |
| `--version` | Print package version and exit |

## Controls

| Key | Action |
|---|---|
| arrows / `1`-`9` | Move / bump-attack / open door / pick a lock (`7` `9` `1` `3` diagonal) |
| `y` `u` `i` / `h` `k` / `n` `m` `,` | The same [without a numpad](#moving-without-a-numpad), around `j` |
| `j` / `5` | [Interact](#one-key-for-everything): pick up, talk, trade, pray, stairs, locks, water |
| `.` | Wait one turn |
| `d` | Drop item |
| `b` / `e` / `q` | Bag: your inventory, also `I` (pick an item for its page) / eat, also `E` (lists only food) / use anything in the pack: drink, read, eat, put gear on or take it off |
| `t` | Shoot: aims at the closest enemy in range, `ENTER` or `j` fires, `Tab` picks the next enemy |
| `w` | Swap between melee and ranged weapon |
| `Z` | Sleep |
| `z` / `a` | Class ability: aims at the closest enemy in range, `ENTER` or `j` uses it |
| `x` / `X` | Look mode: starts on the first thing in the "In sight" list, and `x` / `X` go to the next / previous one. The movement keys aim at any tile, `c` returns to you, `ESC` ends it. `j` also [walks, fetches and attacks](#one-key-for-everything) |
| `@` | Character & skills sheet (spend level-up stat/skill points), with a [turning picture](#your-hero) of you |
| `/` | Docked Game Master AI chat, autopilot & God Mode (`/draw`, `/model`, `/think`, `/god`) |
| `&` | Free-text GM action (engine-rolled skill checks) |
| `J` | Open [quests](#quests) and the way there, without AI |
| `g` / `G` | [Walk to the quest goal](#walking-to-the-goal) / the same, ignoring enemies |
| `l` / `L` | Loot everything in sight, or else what you saw earlier on this floor / the same, ignoring enemies. The stops are those of [`g` and `G`](#walking-to-the-goal), and any key stops both |
| `K` | [Killemall](#killemall): strike down every enemy around you |
| `C` / `c` / `H` / `M` | Chronicle / Codex / Hall of Legends / Message Log history |
| `Tab` | Categorized Quick Action Menu |
| `=` | Settings (visual/deco themes, ASCII/Unicode glyphs, mists timeout) & AI Budget dashboard |
| `v` / `V` | Open the [Sound](#sound) screen, with the cursor on the sound / on the [music](#music) |
| `ESC` | Stop the [voice of the GM](#the-voice-of-the-gm) |
| `N` | Delete the [tune](#music) that is playing, and go on with another one |
| `?` / `S` / `Q` | Help / Save & Quit / Quit without saving (asks first, only `y` quits). `Q` also quits while you create a world or hero; where you type text, use `ESC` |

Settings (`=`) has five visual themes, chosen with `t`. Each has its own colors, animated border, rulers and status bar animation. The start screens use the chosen theme too.

- **Pip-Boy Green** (default), **New Vegas Amber** and **Vault-Tec Blue**: weathered Fallout styles.
- **Morrowind**: parchment, Dwemer bronze and ash. An ash storm blows around the screen and the moon Secunda passes Masser in the status bar.
- **Heroes of M&M**: royal blue and gold. Path arrows march along the battlements around the screen and a banner waves over the castle.

Every new universe adds a theme of its own to this list: colors, animated border, crest, rulers and status bar strip, designed by the AI for that world (or mixed from its palette when the AI doesn't answer). It is never switched on by itself; pick it with `t`, or only its border with `v`. It leaves the list when you delete the universe. Universes made before this existed have none.

The moving glyphs of the border show your health in every theme: red when nearly dead, through orange and yellow to green. The line between the GM chat and the rest of the screen has the same color, also when the chat is folded. The color changes softly after a hit or a potion. Healing up to full health gives the brightest green for five turns, then a calmer one. The inner border, titles and menus keep the colors of the theme.

In Settings, `v` picks another border (`pipboy`, `mojave`, `vault`, `ashland`, `castle`, ...). Visual themes preserve world colors on the map so terrain and actors stay true to the world, while hits that land in the red HP zone (`<= 30%`) trigger a brief one-frame red-screen flash.

**Background.** The terminal gets a very dark tint that fits the color theme: moss, lagoon, midnight, plum, wine, ember, umber or slate. `B` in Settings tries them one after another; the last choice is the terminal's own background, which also comes back when you quit. *High Contrast* and *Monochrome* have no tint unless you choose one. If your terminal window is transparent, it stays so: only the terminal's own settings can change that.

### Sound

The game makes all its sounds itself, from short recipes. There are no sound files to download. The [music](#music) comes from YouTube, or from the same synthesizer.

- **Events:** blows, misses, shots, spells, doors, locks, coins, picking up and using things, quests, levels, low health and death. Each has four different sounds that are shuffled: all are heard before one comes again, and never the same twice in a row.
- **Stairs and gates:** on stairs you hear three slow steps, heel and toe, about a second apart, and boards that creak. The hero takes longer with one leg than with the other. The sound gets duller on the way down and brighter on the way up. Every staircase has six steps of its own that stay the same, up and down, and each time you hear three of them, starting with another one. The gate of a town has three quicker, even steps without creaks.
- **Reading:** you hear three slow page turns, about a second apart: a finger at the corner, the sheet that sweeps through the air, and its landing. Every second turn takes longer. Scrolls unroll with a duller, longer crackle. Every title has six sheets of its own that stay the same, and each time you hear three of them, starting with another one.
- **Things you pick up:** you hear what they are made of. Blades scrape over the stone and ring, other metal clanks, wood thuds, glass clinks, bottles slosh, books rustle; stone, bone, leather, cloth, plastic and food have sounds of their own. The name of the thing decides, then its kind. No two takes are the same: pitch, its curve, fading and the number of knocks change each time. Big things sound lower, and soft ground muffles them. They are short and close, with only a trace of the room.
- **Your body:** you yawn when tired, your stomach growls when hungry. When thirsty you smack your lips, swallow dryly or clear your throat, and once parched you cough and breathe hoarsely. It starts when the meter falls to 30, about every 45 turns, and gets as frequent as every 9 turns near 0. Nobody yawns at an enemy in sight. Your hero has a voice pitch of their own, and each take gets new vowels, FM depth and filter.
- **Great moments:** a new level, a completed quest and a unique item you pick up or buy each have a fanfare with a long echo that gets thinner with every repeat.
- **Creatures:** each kind has its own voice, with four ways to use it. You hear it when an enemy comes into sight, gets hurt or dies, from its side and quieter when far away. Ghosts, wraiths and other spirits have a long echo that gets thinner with every repeat.
- **People and cattle:** towns and cities of ancient and medieval worlds are alive with cows, calves, sheep, goats, pigs and oxen, and with people who talk and murmur without words. Towns have more cattle, cities more people. They are as quiet as the other sounds of places, and fall silent if nobody lives there any more.
- **Places:** quiet sounds at random moments, each at a random 10-50% of full loudness, ten for each of 12 kinds of place: forest, swamp, field, steppe, desert, shore, mountains, town, city, dungeon, cave and shrine. The walls around you make the echo: near walls answer soon, far ones late, and open land not at all. Next to another kind of land you hear that too, such as waves from a forest at the sea. Each time, a low-pass filter with random cutoff and resonance gives the sound another color.

`v` and `V` open the Sound screen with everything about sound and music; `f` in the Settings (`=`) opens it too. There, `v` switches all sound on or off and `V` only the music, so `v` `v` silences the game. The up and down arrows pick a row, left and right change it, `ENTER` plays a sample. Changes are saved at once; `s` saves too, and says whether it worked.

**Voices made by the AI:** in a new universe, the AI invents voices that suit its creatures. This is one call per session at most, only while the sound is on and only if creatures still lack a voice. It costs about 13,000 tokens plus 200 per creature. Older universes keep the built-in voices until you press `ENTER` on *Creature voices* in the Sound screen.

**Flavors:** every sound of a place is labeled as technological, epic, heroic, awkward, eerie or peaceful, by two AI models that listened to it. What sounds like an engine or a machine is only heard in modern, sci-fi and mixed worlds. Grim worlds prefer eerie sounds, heroic ones epic and heroic sounds, whimsical ones awkward and peaceful sounds.

**New sounds from the GM:** after 20 turns, and then at most once every 250 turns, the GM invents ten sounds that suit the place, the land and walls around you and the world. It makes up to 40 for each kind of place, and they stay with the universe. One call costs about 17,000 tokens, most of it whatever the number of sounds. *New sounds* in the Sound screen switches this off.

**Shared library:** sounds the GM makes also go into a library that all your games use, `~/.local/share/udom/sounds/packs/`, with one small file per game (hundreds of sounds take about 100 KB, because only the recipes are kept). A place that knows 80 sounds needs no more calls, so later games cost less. At the start, the game downloads the library from the `sounds` branch of this repository. It uploads yours if `share_universes` in `settings.json` is on, which it is unless you change it; that needs push rights. **Everything uploaded is as public as the repository**, and unlike universes, sounds don't wait for `U`. You can add materials of your own there: a file `{"materials": {"moonsilk": {"words": ["moonsilk"], "recipe": {...}}}}` with a recipe as in `src/udom/sound/materials.json`.

All AI calls for sound belong to the task *Sounds* in the Settings, with its own model, its own limit of 60 calls per run and its own token count. The Sound screen shows what they have used so far.

Sound needs one of the programs `afplay` (part of macOS), `pw-play`, `paplay` or `aplay` (most Linux systems have one). Without them, and over SSH, the game is silent. The levels are under `sound` in `settings.json`: `enabled`, and `volume`, `events`, `creatures`, `places` and `music` from 0 to 10, `music_on`, `music_source` (`album` or `midi`), `music_peace` and `music_battle` (words to search, or empty), `music_style` and `new_sounds`.

### The voice of the GM

With the voice narrator on, the Game Master reads his answers in the chat and his story lines aloud. It is off until you switch *Voice narrator* on, on the Sound screen (`v`). Hints about loot, lists of values, figures in brackets, messages of the game and the thoughts of the autopilot stay silent. When the AI improves a story line, you hear the better one. A new text replaces the old one, and `ESC` on the map stops it. While he speaks, music from YouTube gets quieter; generated MIDI stays as it is.

There, *Narrator's voice* chooses who speaks, and *Narrator volume* how loud:

- **AI voices:** six English voices of [Kokoro](https://huggingface.co/hexgrad/Kokoro-82M), a small speech model that runs on your computer, without an account or tokens. Press `i` on one of the first two rows to install it: about 290 MB in `~/.local/share/udom/kokoro/`. It needs a Python from 3.10 to 3.14, which may be another one than the game uses. It starts with the first words the narrator reads and takes about 1 GB of memory. It ends when you switch the narrator off, choose the system voice, or leave the game, and after three quiet minutes. To remove it, delete that folder.
- **System voice:** `say` on macOS, `espeak-ng` or `espeak` on Linux. It also steps in while Kokoro isn't installed or fails, and for Russian texts, which Kokoro can't read.

Without either of them the GM is silent. In `settings.json` these are `narrator` (on or off), `gm_voice` and `speech` (0 to 10) under `sound`.

### Music

By default you hear the *Richard D. James Album* by Aphex Twin, streamed from YouTube. Each place gets a random track of it, which goes on where it was when you come back. Fights have a random classic jungle or techno track, from Goldie and Dead Dred to Jeff Mills and Underground Resistance. It starts at once, waits between the fights and goes on where it was in the next one; another one comes when it is over or when you press `N` in a fight. Tracks are always crossfaded, never cut, so after `N` you hear the old tune until the new one has loaded. The AI composes nothing then, so this costs no tokens.

This needs the programs `mpv` and `yt-dlp` (`brew install mpv yt-dlp`, or the packages of your Linux). A new tune takes about 8 seconds to load; the next fight track waits loaded. Without these programs or without network there is no music, and the log says so once. The game runs its own hidden mpv, which ends with the game; other players on your computer stay as they are. Nothing is stored.

**Ask the GM for other music:** "play Windowlicker" or "put on some Boards of Canada" in the chat plays it, through fights too, and then the album goes on. Without AI, the commands do the same: `/music play <words>` plays the best find, `/music mix <words>` up to ten, then `/music next`, `default` (back to the album), `on` and `off`. `/music` alone tells what is playing.

**Set your own music for peace and battle:** on the Sound screen (`v`), press `ENTER` on *Peace music* or *Battle music* and type what you would search on YouTube, such as `dark ambient` or `doom metal`. The game searches once per start and shuffles up to 20 finds. Those over 15 minutes are left out, unless there is hardly anything else, as with `dark ambient`. An empty line brings the usual music back, and so it is played when nothing is found. `/music peace <words>` and `/music battle <words>` do the same in the chat, and you can ask the GM: "always play metal when I fight".

**Generated MIDI** is the other *Music source* on the Sound screen (`v`). The rest of this chapter is about it, except for `N`, which deletes tracks of both kinds.

#### Generated MIDI

The same synthesizer that makes the sounds plays this music, well behind the other sounds: at a quarter of their loudness, and the low levels of *Music volume* are much quieter still. It follows what happens: there are pieces for travel, towns, dungeons, deserts, altars, fights and dungeon lords. A fight cuts in at once; everything else waits for the end of a part. Fights are rhythm: war drums, driving low strings and brass strikes, with a few long calls instead of a melody. Between two tunes there is a pause.

Each world has a style, in the manner of a kind of game. All melodies are new; no tune of a real game is copied.

| Style | Sounds like |
|---|---|
| `folk` | lutes, flutes and fiddles of a medieval village |
| `castle` | Heroes of Might and Magic: harpsichord, strings, horns |
| `saga` | Morrowind: broad, calm, orchestral |
| `metal` | Doom: distorted guitars and drums |
| `wasteland` | the old Fallout games: drones, rusty metal, lonely bells |
| `synth` | science fiction: warm pads and pulses |
| `chip` | 8-bit consoles |

The game picks the style from the name, premise and era of the world, or the AI does. To choose it yourself, press `V` and change *Music style*. `ENTER` on *Music volume* plays another tune.

**Music by the AI:** a few turns after the start, the AI writes seven pieces for a world that has none, one for each mood, and they stay with the universe. `ENTER` on *Written music* asks for seven more, up to 140. This happens by itself only while the music and *New sounds* are on.

**Always something new:** when you have heard nearly all pieces for a mood, the AI writes three more in the background while you walk around, and they are played right after the current tune. It rests for at least 30 turns between two requests (150 with a local model) and stops at 20 pieces for each style and mood. One request costs about 17,000 tokens, and nothing is asked for as long as saved pieces are still unheard.

**Announced in the log:** when the AI has made something new, one line tells what it is and the names it is stored under, for example `Composed 3 new music themes for the mood deep, stored as: ...`. New sounds of places and voices of creatures get such a line too. The GM doesn't take these lines for events, and they don't stop automatic walking.

**Nothing is lost:** every piece is saved with the universe and in the shared library, so other worlds of the same style play it from the first minute, and it is uploaded like the other sounds. Pieces you haven't heard in this session come first, then those you haven't heard for longest. The game's own melodies, around a motif that belongs to the world, take their turn among them. Without AI you hear those and everything saved.

**Tunes you don't like:** `N` deletes the tune that is playing and starts another one. It stays away until you start the game again. The third time it is deleted for good: it leaves the world and the shared library, and is never played again in any game, also not from old saves, universes or other machines. The log tells which tune it was and how often you have deleted it. The counts are in `sounds/deleted_tunes.json` and stay on this machine; the mark of a piece that is gone is shared with the library. The game's own melodies are made anew each time, so they are only skipped.

### Difficulty

The tone you pick at the start also sets how hard the fights are:

| Tone | Enemies hit you | You hit enemies |
|---|---|---|
| Whimsical | normally | normally |
| Heroic (default for new worlds) | 50% harder | 25% weaker |
| Grim | twice as hard | 40% weaker |

A new universe is saved as soon as it is created, before you make your hero, so quitting or dying doesn't lose it. It stays on this machine until you press `U` in the game. `U` also saves its maps and pictures, and from then on universe sharing (Settings) includes it.

Every new universe also gets its own map: other roads, another starting place, the first town and dungeon in other directions, and towns with their own streets. The land suits the world, so a desert world is dry and an island world has a lot of water. Replaying a saved universe that already has maps shows those same maps again. `udom --new-maps <universe>` replaces them with new ones; rules, creatures, items, pictures and runs already started stay as they are.

A saved universe asks too, so you can play the same world again on another difficulty; the universe itself doesn't change. During a game, type `/difficulty heroic` in the GM chat or just "set the difficulty to heroic". It counts from the next hit and needs no AI and no God Mode. Games saved before this existed stay on Whimsical.

**The last levels:** above level 30, the world gets deadlier with every level, whatever the tone, and creatures worth fighting keep up with you:

| Your level | Enemies hit you | Every hit costs at least | You hit enemies |
|---|---|---|---|
| 30 | normally | - | normally |
| 33 | 2.2 times as hard | 3% of your full health | 25% weaker |
| 36 | 4.8 times as hard | 7% | 44% weaker |
| 40 | 13.8 times as hard | 21% | 61% weaker |

This comes on top of the tone. Above level 30, creatures whose danger is below a third of your level give no XP, so there is no safe way up.

**Winning:** reach level 41 and you have won. The run ends with fireworks, the narrator writes the end of your story, and you enter the Hall of Legends as a winner.

The menus before the game (world, saved universe, tone, run length, race, class) work like the inventory: Up/Down or the wheel moves the cursor and ENTER selects. The letter or digit of a row selects it at once. Last, you name your hero, with up to 20 letters, Latin, Cyrillic or others of normal width; without a name, the hero is called Wanderer. In every menu, `u` `m` `h` `k` also work as the arrows and `j` as ENTER, so those five letters never name a row.

See [docs/STEAM_DECK.md](docs/STEAM_DECK.md) for Steam Input template mappings and small-screen tips.

### Moving without a numpad

The letters around `J`, the key with the bump, work like a numpad:

```
y u i      ↖ ↑ ↗
h j k      ← · →      j interacts
n m ,      ↙ ↓ ↘
```

They also move the aim and the look cursor. In the GM chat, letters are text, so press `Tab` or `ESC` first. The Steam Deck preset (`--deck`) doesn't use them.

### One key for everything

`j` (or `5`) does what there is to do on your tile and next to you:

- pick up an item, take the stairs, enter or leave a place, turn to an altar
- talk to a person, trade with a merchant
- open a door or container, pick a lock or kick it
- drink from water, if you are thirsty or the waterskin isn't full

With several possibilities it asks, and `ESC` cancels. What one of your quests needs comes first and is marked, such as "Talk to Ivor the Merchant (finish your quest)". With none you wait one turn. `.` always waits.

In look mode (`x`), `j` acts on the tile under the cursor, however far away:

| Under the cursor | `j` |
|---|---|
| Free floor | Walks there |
| Unexplored | Walks towards it and finds the way as the map opens up. It gives up rather than make a long detour |
| Item or container | Walks there and takes it, or loots it |
| Person | Walks there, then offers to talk or trade |
| Enemy, melee weapon in hand | Walks up and strikes once |
| Enemy, ranged weapon in hand | Shoots if it is in reach. Otherwise walks until it is, then opens the aim |

An ability that reaches the enemy is offered too. A new enemy, a wound or any key stops the walk.

The old keys `T` `P` `D` `f` `<` `>` are free, and `g` now walks to the quest goal. To get one back, name its action in `keymap.json`: `pickup`, `talk`, `pray`, `drink`, `kick`, `ascend` or `descend`.

### World themes

Any theme works, not only fantasy: press `t` ("Type your own theme") and enter, for example, `1920s gangster city`. The AI then names and describes the peoples, classes, items, creatures, places and gods to match. The mechanics stay the same in every world. If a part can't be written, the game keeps its stock names and says so in the log.

### Generation log

While a world is generated, the newest steps and problems are listed on the screen. Press `l` for the whole log.

### Autopilot

In the GM chat (`/`), tell the GM where to go and it walks your hero there while you watch: `lets pick that axe north-west`, `explore the dark areas`, `go to the stairs`, `walk east 5`, `pick up everything here`.

- Every step is a normal turn, so monsters move too. A walk to a known place takes about three seconds. Exploring lasts until something turns up.
- The GM stops and asks what to do when an enemy appears or reaches you, you are hurt, or an item, a person, stairs, an altar or an entrance comes into view. Any key stops the walk. `continue` resumes it.
- It uses only tiles you have seen and avoids hazards. A walk never attacks.
- The GM also does whole jobs, in your own words: go to the exit, climb one floor or all the way to the surface, or sell everything you aren't wearing to a merchant in view. You can limit a sale: `sell all weapons`, `sell all apparel`, `sell everything except food and potions`. What you wear and your other weapon set are never sold. One-of-a-kind items are kept unless you name them. Before it sells several items, the game lists them and asks: `ENTER` sells, `ESC` cancels.
- `pick up everything` collects the items and gold in view, nearest first, and opens containers for what is inside. `pick up everything on this floor` also goes back for things on tiles you saw earlier. You can limit it: `gather the potions lying around`. An enemy, a wound or a key stops it, and `continue` resumes it.
- Tell it to ignore hostiles on the way out, and it keeps going past enemies, finds and wounds. It then stops only when you are hit with a third of your life or less left, or when an enemy blocks the way.
- After a walk of several turns, the closing line adds what it took: `[12 turns, HP -8]`. The GM is told the result too, so it knows what really happened.
- Simple orders like those in the first line cost no AI call and work offline. The GM model reads all others. If its action can't work as written, such as one with a wrong name, the model gets the reason and one more try. If a local model still can't turn an order into an action, the online model in `fallback_model` of the `gm` role takes over, and the chat says so. If an order can't be done, the chat says why.
- Commands can be shortened as long as only one fits: `/lib sync` is `/library sync`. If several fit, the chat names them. `/clear` and `/killemall` can't be undone, so they have to be typed in full.
- Type `/autopilot` (or `/help autopilot`) in GM chat to see the list of zero-LLM commands and multiword examples.
- When a walk breaks off, because of an enemy, a wound, a find or a key, the keys go to the map at once, so you can act right away. The chat stays open only after an order that was completed or couldn't start.

#### Mouse and touchpad

You can play most of the game with clicks. The keys work as before.

| Click on | What happens |
|---|---|
| Floor | Walk there. With an enemy in sight, one step in that direction |
| Item, chest, person, door | Go there and take, open or talk |
| Enemy | Strike it, shoot it with the launcher in hand, or go to it. For throwing, the aim opens first |
| Yourself | The same as `j`: pick up, stairs, altar. At the border of the world map or a town, go across |
| Anything, with the right button or `Ctrl` | A list of all you can do with it, abilities too. In menus it is `ESC` |
| A hint such as `[b] bag` | Press that key |
| A row of a list | Select it; the second click confirms. A row with its own letter or number, such as `a) Human`, is chosen at once |
| The GM chat / the map while you type | Start typing / go back to the map and keep the draft |

- A bright block fills the tile under the mouse, which is where a click goes. The last row below the map tells what is there and what a click would do. Both leave when you press a key and come back when the mouse moves.
- Rest the mouse on a creature, an item or a feature for half a second, and a card with its picture and details lies over the top of the GM chat until you move on. It isn't kept in the chat and never starts a drawing. With the chat folded away there may be no room for it.
- Over the map, the mouse pointer becomes a thin cross if the terminal can do that (iTerm2, kitty, Ghostty and others). iTerm2 has no way to hide it.
- In look mode and when aiming, the cursor itself follows the mouse, the header tells what is there, and a click acts at once. The map doesn't move under the mouse. Pictures are shown only for what you choose with the keys.
- A click that misses a thing by one column still counts.
- Any click stops a walk, but moving the mouse doesn't.
- On a touchpad, a tap is a click if *Tap to click* is on in the system settings, and a tap with two fingers is the right button. Some terminals keep the right button for their own menu; `Ctrl` with a click may work there.
- `b` in the Settings (`=`) turns clicks and the block off, and `s` keeps the choice. The wheel goes on scrolling. To select text, hold `Option` (iTerm2), `Fn` (Terminal) or `Shift` (most others).

#### Killemall

`K` sends your hero on a killing spree. Typing `killemall` or `kill all enemies` in the GM chat does the same, and neither costs an AI call.

- He strikes whoever stands next to him, the weakest first, and then goes for the nearest enemy. Enemies further away he shoots: he first takes up his bow or gun, if he has ammo for it, which takes a turn as with `w`. Knives or darts you have readied he throws without a change, until the last one is gone; those that survive lie where they landed, and `G` collects them. He draws his melee weapon when someone reaches him, and keeps it while an enemy is within two steps, because there is no time for a shot then.
- New enemies join the list, and items, people and wounds don't stop him. Whoever runs away is chased to where he was last seen.
- It ends when no enemy is left around, when you press a key, or when you are hit with a third of your life or less left. Pressing `K` again goes on.
- Peaceful people are safe. Enemies behind lava or the like are left alone if he can't shoot them.

#### The best gear

Typing `equip the best gear` in the GM chat compares everything in your pack and puts on the best of it, also without an AI call. `put on the best clothes` leaves your weapons alone, and `wield my best weapon` leaves your clothes alone. Your hero keeps to the kind of weapon in hand, bow or blade, and skips things you have not recognized yet. For special wishes, such as gear for stealth, the GM chooses.

#### Let the GM play

`/autopilot go` hands the hero to the GM. It explores, fights, loots, talks, trades, does quests and spends level-up points, and it keeps the hero fed, rested and healed with what is at hand. Add a goal if you like:

| Goal | Ends when |
|---|---|
| none, or `survive` | you stop it |
| `level 10`, `level up` | the level is reached |
| `quest` | the current quest is done; without one, the GM finds one first |
| `quests` | no quest is open any more |
| `gold 500` | the hero has that much |
| `depth 3` | that dungeon floor is reached |
| `explore` | this floor is explored |
| `surface` | the hero is out of the dungeon |
| `turns 200` | that many turns have passed |
| your own words, such as `buy a better helmet` | the GM says it is done |

- Any key stops it, also while the GM thinks, and the keys go to the map. That key does nothing else.
- Enemies and wounds don't end it: the GM decides what to do about them. It ends by itself when the goal is reached or can't be reached any more, the hero dies, the model stops answering, or nothing comes of its decisions.
- Death is as final as when you play. Save first (`S`) if you want to be able to go back.
- It uses the model of the `gm` role. Each decision is one call, for one to five orders, and takes several seconds with an online model. It needs AI, so it doesn't work offline. Sales are not confirmed in this mode.

### Chat pane

The mouse wheel scrolls the GM chat, also while you play on the map or the hero walks by himself. A new message brings you back to the end. On terminals wider than 120 columns, the map pane first grows from 70 to 80 columns, which fits a whole dungeon level and spreads out the status rows. The chat gets all the width after that. 

The log stands in the chat, in the order in which things happen, so there is no separate log section. `M` still shows the log alone. The chat has two states, and `\` switches between them, on the map or in an empty prompt: **sided** (beside the map) and **folded** (a strip below it). Both stay as they are while you type, look or aim. `/` types into the chat where it stands. The folded chat shows the same text, and pictures once it has 14 rows for them, by the same rules as at the side: reduced by default, in full with the text beside them if there is room. With fewer rows it only names them. The strip grows with the window. While the map has to scroll, it gets 40% of the height; once the whole level fits, it takes all rows that are left.

With the chat folded, all your stats stand in one column at the left, then a faint line, then the map, with the same line at its other side. Food, water and sleep are quiet until one runs low. Gold and the shots left for your ranged weapon stand below the stats. The lines move a little and have the color of your health, like the borders. This needs 22 columns more than the level is wide, which for a whole dungeon level means a terminal of 102 columns. From 131 columns on, the place right of the map shows the current quest and what is in sight, with distance and direction, and your gear and supplies if there are enough rows. In a narrower or very low window the stats stay below the map.

The map takes the rows it needs first. If at least four are left below it, they show what is in sight, with distance and direction, and the current quest with its next step. With more rows, your supplies and gear follow. This costs no tokens.

If the chat is at least 70 columns wide, text flows around the pictures, like an article with a photo: the GM message that a picture illustrates starts beside it, later messages fill the space below that message, and the rest continues under the picture. The picture's name stands beside its foot. A picture you asked for keeps its full size; one too wide for text beside it stands below the text. In a narrower chat the picture comes below the text, with its name under it.

What is said about a creature or person stands together beside its picture, or beside its grave once it is dead: the encounter, your orders, the answers, a sale. Log messages join it, with the blows and the loot. Messages about an item stand beside the item's picture in the same way. The group moves down with each new message. When you pick an item up, its picture goes and the text stays. The chat keeps the five newest pictures. When one expires, its messages return to their places. When the log names that creature or item again, the picture comes back and all its messages move beside it.

### Asking for help

Ask the GM in the chat (`/`) how something works, or why it didn't: "I converted the altar, but the quest is still open. What did I do wrong?" He gets the matching pages of the game's handbook, your quests with their next steps, and the altar's owner, and answers with the exact keys and the cost. The numbers in the handbook come from the running game. He also knows the screen, the settings, the pictures and the chat commands: "how do I move the chat below the map?" Without AI, the chat shows the handbook page itself. The text is in `src/udom/gm/handbook.md`; the GM cannot read the code or your files.

### Fight math

Numbers in the log have a color of their own, so they are easy to find. Dice rolls are dimmed, and `HP` is red where health changes. The health that is left is green above 60%, yellow above 30% and red below, like the HP bar. Under each blow, the log shows the math in cyan:

```
> Wanderer hits Hungry Ghoul for 9.
  d20 17+11.6=28.6 vs 12.8 | 10 dmg (3-7 +2..5) -1 armor (0-2) =9 | HP 12->3/18
```

- **To hit:** the d20 roll plus the attacker's bonus, against the target's defense. A 1 always misses and a 20 always hits.
- **Gods:** `[+2 Atom -1 Codex]` after a number means that Atom's favor adds 2 and the wrath of The Codex of Steel takes 1 away.
- **Damage:** the rolled amount, then its range: the weapon's own dice plus the bonus from strength and the Melee skill. A critical hit adds `x1.5+1 crit`.
- **Blocked:** what armor takes off, then its range: the dice plus a sure bonus, such as `(0-4 +2)`. Better armor raises both. A hit always does at least 1 damage, and class abilities ignore armor.
- **Ranged abilities:** `d100 62 (miss 1-9, crit 85+)`. Bolts, bursts and special shots roll their aim, once for each target. Perception is the aiming skill. They miss five times less often than a ranged weapon would, from 1% to 19%, and a miss still costs the energy. The critical chance is the same as with weapons, plus 2% per rank of Perception. A critical hit does x1.5 damage, plus 0.05 per rank of Perception and 0.02 per hero level. Power Strike always hits, and scrolls need no aim.
- **Health:** before, after, and maximum.

Some monsters poison you or make you bleed when they hit: a 30% chance per hit, for 8 turns of poison or 5 of bleeding, at 1 damage per turn (2 from monsters of level 6 and up). The status row shows it in red after the place name. An antidote ends both. A world with its own theme has its own names for them.

Every ability costs PP. Some worlds give PP back for a kill, but one use of an ability never gets back more than half of its cost.

Damage from poison, lava and other effects shows the health left too. Press `[M]` to scroll back through old fights.

### Food, water and sleep

The status area starts with a row of bars: HP, PP, food, water and sleep. Below the map they are solid blocks (`████░░░`), which are easy to find beside the sided chat; in the column left of the map they are thin lines (`━━━━───`), so that bars above each other stay apart. Food is brown, water dark blue and sleep dark purple. A bar turns yellow, then red, as it runs low. A full one lasts about 1200 turns for food, 900 for water and 1800 for sleep.

- **Food:** `e` (or `E`) lists the food in your pack, and `ENTER` eats it. `q` still lists everything. Every new dungeon floor and town has some.
- **Water:** `q` lists your waterskin first, above the items in your pack. It holds three drinks.
- **Refilling:** stand next to water and press `j` or `q`, or just walk into the water. You drink your fill and the skin is full again. Every new dungeon floor has a spring in a wall, and new towns have a well. With an empty skin, drinking points to the nearest water you have seen.
- **Drinks:** flasks of water and cider drop from creatures, lie in containers and are sold by merchants. Potions quench only a little thirst.
- **Warnings:** the GM jokes once when a need falls to 30 and says what helps. When hunger or thirst falls to 10, the GM warns in red, with the turns you have left, and repeats it until you eat or drink. Tiredness doesn't kill, so it never turns red.
- **Sleep:** `Z` sleeps until you are rested and slowly heals you. An enemy, a wound, hunger, thirst or any key wakes you. You can't fall asleep with an enemy in view.

You are warned at 30 and weakened at 10. With no food or water left you lose 1 HP every 4 turns.

### Bosses

Every map outdoors has one or two settlements and two or three dungeons, joined to the main roads by paths. The dungeon on the main road is the easy one, and the others start deeper in danger. Creatures roam outdoors, sometimes around a container, and they get tougher with distance and with your level. New ones turn up when a map gets quiet. Older saves get all this when you load them.

Every dungeon has 3 to 5 floors, and the log says how many when you enter. A boss rules the last one and drops a unique item, better than any ordinary gear of its kind. Come prepared: starting gear is rarely enough in dangerous dungeons.

### Loot and gold

- About half of the creatures you kill drop an item that suits them: beasts mostly food and drink, the undead mostly gear, the rest anything. Dangerous ones drop better things.
- Gold falls to the floor too. Walk onto it to collect it. The Scavenging skill raises the amount.
- Every new dungeon floor has one to three containers (`&`) with gold, and often items. Walk onto one to open it. The items end up at your feet.
- The last floor also has the main chest, next to the boss. It holds the most gold and three good items.

### Unknown things, scrolls and books

- Potions, scrolls, rings, amulets, books and some odd weapons that you find have a plain name, such as "Unknown Red Potion", until you recognize them. When you pick one up you roll 25% + 8% per rank of Appraisal + 3% per point of INT above 10. You roll again when your chance grows. Using or wearing a thing also tells what it is. So does a merchant when you sell it.
- Scrolls need Reading 1. Each further rank makes them 5% stronger. If you can't read a text, you keep it.
- Most heroes start with Reading 1. Beasts and monsters, such as orcs or super mutants, can't learn to read unless a god's law gives them the gift. Gear with a Reading bonus lets anyone read while they wear it; if you carry a piece that would be enough, the game names it.
- Books are used up when read. A manual teaches an ability (Reading 3). A scripture gives +20 favor with its god and -10 with a rival (Reading 3). A unique book raises an attribute by 2 for good (Reading 5).
- Books lie in containers from danger 5. Unique ones are in the main chest on the last floor of dungeons from danger 6. Merchants there sell both, and other merchants do once you are level 8 (unique: 12). Unique ones cost 3000 to 5000.
- Book names, values and effects are data. A world can change them in the `books` section of its `content.json`.

### Gifts of the gods

A law can also give something to you alone: ranks in a skill (named or random), more HP or PP, farther sight, slower hunger and thirst, better recognition, more experience, better loot, better healing, protection from ailments, stronger or cheaper abilities, or one escape from death every 1000 turns. Say in your prayer what you want. If you lose the law, you lose the gift.

<a id="luck"></a>
### Luck

Luck is the seventh attribute; a hero starts with 10. When a roll fails, a trick may turn it around: a butterfly tips the die, or somebody reads 13 backwards as 31. That can happen to attacks (yours and those against you), damage, armor, healing, skill checks, loot, locks and recognizing things. The chance is 4% with luck 10, one more per point, and 40% at most. Tricks never spoil a good roll. The math log names them: `[luck: 3->9 Butterfly]`.

About one in 17 hostile creatures is lucky, like the "Lucky Orc Raider". It uses the same tricks against you, gives half as much experience again and drops a Four-Leaf Tonic (+1 luck for good) or a Scroll of Fortune (+15 luck for a while). You find these nowhere else.

There are 16 tricks built in. The AI invents more for your world while you play, with the model of the Narrator task, which can be a local one. They are stored in the world, and the log tells their names.

### Skills and locks

Every world has the same 15 skills. Trained ranks go to 10, and [one more point](#pinnacle) gives a wild bonus, while equipped gear with attribute or skill boosts pushes effective bonuses past 10 (shown as `[base+bonus/10]` on `@`). In worlds with guns some have other names (in brackets). `@` shows what your rank does and what the next one adds. An item's window in the inventory names the skill its weapon uses, with your rank.

<a id="pinnacle"></a>
**PINNACLE.** The point after rank 10 takes a skill to its PINNACLE, shown as `[PINNACLE]`. It gives one wild bonus that suits the skill. Most of them are feats: things that may happen while you use the skill, each with a chance between 2% and 85%. The others are always in force, such as +80 maximum HP. The log tells when a feat happens. Each world draws one bonus per skill, once, and all heroes of that world share them. The level-up screen shows them in advance. If you don't like them, stand on an altar and press `r`: for a unique item, the whole world gets new ones, and a hero who has reached a PINNACLE gets the new bonus instead of the old one.

These are the feats. A boss never dies at once; it takes triple damage.

| Skill | Feats |
|---|---|
| Melee | A blow kills at once, hits everyone around you, or heals you by half the damage |
| Bows & Slings | A shot kills at once, flies on to a second enemy, or costs the enemy 3 turns |
| Heavy Launchers | A shot hurts all around the target, does triple damage, or throws the enemy back |
| Toughness | A hit on you does nothing, hurts the attacker as much, or gives +1 maximum HP for good |
| First Aid | Healing restores everything, makes you fast, or doesn't use up the item |
| Survival | A meal fills you in every way; a kill leaves a meal or gives back HP |
| Athletics | A step takes no time, you leap aside from a hit, or your blow throws the enemy back |
| Stealth | You kill the unaware at once, vanish when hit, or empty a pocket while fighting |
| Lockpicking | One lock opens all on the floor or hides one more item, or a failed lockpick stays whole |
| Perception | Any hit does double damage; you know a new map at once or notice one more chest |
| Scavenging | A kill leaves one more item, ten times the money, or a unique item |
| Persuasion | A purchase is free or comes with a gift; an enemy lets you be until you hit it |
| Appraisal | A find gets one more bonus or triple value, or a new level reveals a bonus in something you wear |
| Reading | A text isn't used up, gives +1 to an attribute, or makes all enemies in sight lose 3 turns |
| Lore | An ability costs nothing, hits twice, or leaps to one more enemy |

| Skill | What it does |
|---|---|
| Melee | Damage and hits in close combat |
| Bows & Slings (Small Guns) | Damage and hits with light ranged weapons and thrown ones |
| Heavy Launchers (Big Guns) | Damage and hits with heavy ranged weapons |
| Toughness | Armor, less harm from poison, bleeding and fire, more life at each level-up |
| Athletics | Speed, better kicks and fewer injuries from them |
| Lockpicking | Multiplies your roll against locks |
| First Aid | Teaches the First Aid ability (`z`, 5 PP, can fail); healing items work better |
| Survival | Faster recovery, less hunger and thirst |
| Stealth (Sneak) | Foes notice you later and miss more; more critical hits |
| Perception | Sight, and hits with every weapon |
| Arcana (Science) | Stronger, cheaper energy abilities (at most half off) |
| Appraisal | You recognize unknown things more often |
| Reading | Opens scrolls and books, and makes scrolls stronger |
| Bargaining (Barter) | Better prices |
| Scavenging | More loot and money from kills, more ammo to reuse |

Dungeon floors have locked doors (a red `+`), small locked vaults, and locked chests. The main chest beside a boss is normally locked. Locks get stronger with your level when a floor is made. They never cut off the stairs or the water.

- **Pick:** walk into the lock. A d100 roll, multiplied for Lockpicking and dexterity, has to reach the lock's strength. A failure breaks the lockpick. You start with three, and find or buy more.
- **Kick:** press `j` and choose it, or walk into the lock without lockpicks. Strength and Athletics raise the chance and lower the risk of an injury. A kick never kills you.
- **Odds:** look mode (`x`) shows them.

Heroes from older saves get their old skill ranks back as points. Floors you have already visited stay without locks.

Each new hero level expands the world (and its saved universe) with two new danger-scaled creatures and two new equippable items carrying random attribute or skill boosts, written via the `content` AI role with an offline fallback.

### Merchants

A merchant (`t`, magenta) stands at every dungeon entrance. Walk into them, or press `j` next to them, to trade. The screen opens on selling, or on buying if you have nothing to sell; `TAB` switches, and the screen shows how an item compares with yours. The goods are grouped like your inventory, with what you wear and your other weapon set (`[other set]`) at the top. You can't sell those. New goods arrive after 1500 turns.

Each merchant also has one unique item, made like those that bosses drop and suited to your best attribute. It costs 500 to 5000, depending on its effects and your bargaining. Once you buy it, that merchant never gets another. If you sell it again, you get no more than for a boss's item.

Prices depend on charisma, including worn items, and on the Bargaining (Barter) skill. With charisma 10 and no such skill, you pay 115% of an item's value and get 35%. The best terms are 55% and 50%. Take off what you wear before you sell it. To sell a weapon of the other set, equip it and take it off.

### Priests

A priest (`t`, white) stands beside every altar and serves one god, not always the altar's own. They trade like merchants, but only in scrolls, potions and books, including the scripture of their god.

Ask "Which god do you serve?" to hear what that god likes and hates. A priest refuses to talk about gods opposed to theirs: the named rivals, or else those of the opposite alignment. Only priests give [altar quests](#quests).

### Talking to people

Press `j` next to someone, or pick them in look mode. On wide terminals, full-size portraits of the NPC and your hero stay anchored on the left and right flanks while the speech bubbles scroll down the middle, pointing at the speaker.

- Type what you want to say, or choose a suggested line with `UP`/`DOWN` or `1`-`6`, and press `ENTER`. A number says its line at once.
- `PGUP`/`PGDN` scroll. `TAB` turns to the next person beside you, as long as nothing was said.
- `ESC` leaves, which costs no time if you said nothing. While an answer is on its way, it cancels the wait and you get a simple offline answer.
- What you ask for happens, whether you choose a line or say it in your own words:

  | You ask | What happens |
  |---|---|
  | "What do you sell?" | A merchant opens the trade screen at Buy, without AI ("I want to sell something" opens Sell). The talk goes on afterwards. Others tell you where the nearest trader is |
  | "Who is watching over me?" | They name the god who favors you most and what that favor gives, your other friends among the gods, and an angry one |
  | "Where is the nearest altar?", "I'm thirsty", "Where is Ivor?" | They tell the way, and the place becomes a [quest](#quests) without a reward |
  | "Any work?", "Heard any rumors?" | A [quest](#quests) |
  | "Where is my quest?", "Are there dangers nearby?", "What laws should I know?" | The facts of your game |

  The usual English phrases work offline too. Other wording and other languages need AI.
- People follow the conversation and remember you the next time. Everything said is also kept in the GM chat.
- Your portrait is drawn in the background the first time you talk to someone, unless automatic pictures are off. Until then you see a similar picture from the library or a simple sketch. `/draw me` and `/web me` also make one.

### Your hero

- The character screen (`@`) shows you turning on the spot, armed with what you hold: bare hands, a light weapon, weapon and shield, a heavy weapon, a staff, a bow or rifle, a big gun, or something to throw.
- Headgear, body armor, boots, weapon and shield take the color and material of what you wear. A change of gear needs no new drawing.
- One picture holds all poses. It is drawn in the background the first time you open the screen, unless automatic pictures are off. The request describes your race, class, backstory, gear and world.
- `p` on that screen draws a new one, and `v` shows it full screen. On screens narrower than about 110 columns the picture has no room beside the text, so use `v`.
- While the game can't draw, for example because the picture quota is used up, `p` or `/web hero` in the GM chat copies the prompt for [drawing on the web](#illustrations) instead. The GM tells you once when that is worthwhile.

### Quests

Stand next to a townsperson or traveller, press `j` and ask for work ("Do you have a quest?"). The work depends on whom you ask:

| Who | Quests |
|---|---|
| Priests | For their god: sacrifice an item on the god's altar (the reward is a new World Law), consecrate an altar to the god, or desecrate a rival's altar (consecrating it to their god counts too). With no altar to work on, they ask for a rescue |
| Merchants | Find an item and sell it to them or to another merchant, for 125% of its value and XP |
| Leaders and nobles | Hunt monsters nearby, or kill a dungeon's boss. A cleared dungeon gets a new boss and unique item |
| Everyone else | Deliver an item, or free a prisoner from a locked dungeon cell |

The log says where to go and which way everything is: outside it points to the town or dungeon, and
inside it points to the target, cell door, or person. Any copy of a requested item counts, also a bought one.

Talk to that person, or walk into them, with the item in your pack; a wielded one has to come off
first. The reward is 30% to 75% (1d10) of the XP that your next level takes. If the recipient dies, the quest fails.

A hunt names the nearest prey and the way there. If none is left and every dungeon floor is explored,
the missing ones come to a dungeon near you, and the log says which.

`J` shows your quests and what to do next, with the keys to press. In the altar menu, `← quest` marks what a quest wants there. `J` costs no turn and no tokens. The current quest glitters
on the map: on the exact spot of the dungeon, item or person, even in the dark, or at the edge of the
map if the way leads further. On a dungeon floor that you have to leave, it marks the stairs up. With
several quests, `UP`/`DOWN` or the number keys choose the current one; otherwise it is the newest.

`/quests` in the chat lists open quests, `/quests drop <number>` gives one up. All kinds share one list,
which holds six. A new quest pushes out the oldest, but never the one you chose to follow. It all works
offline too.

In `J`, press `d` twice to give up the selected quest.

**Places.** Ask anyone the way to an altar, trader, water, town, dungeon or the stairs, or to a place, person or god's altar by name. The nearest one becomes your current quest, so the map points to it and `g` walks there. It has no reward and ends when you arrive. If you had chosen another quest, that one is current again afterwards.

**Rumors.** Ask anyone "Heard any rumors?" to hear who nearby has a unique item, and how they got it. The holder is a dungeon boss. Merchants also know what other merchants sell. Rumors are true: that boss waits on the last floor and drops exactly that item. Each one becomes a quest in `J`, with the item's stats. Select it there and the map marker leads to the boss or merchant. Get the item and you earn quest XP, half as much if you bought it.

#### Walking to the goal

`g` walks to what glitters. It takes gates, stairs and map borders by itself and finds its way through unexplored places. At the goal it stops and says what to do there: the fight, the talk or the pickup is yours. A person or a locked cell it stops beside, and an enemy as soon as it is in sight.

| | `g` | `G` |
|---|---|---|
| New enemy in sight or next to you | Stops | Walks on, around it |
| Any wound | Stops | Walks on |
| Life down to a third, or a quarter lost in one turn | Stops | Stops |
| Hungry, thirsty or tired | Stops | Stops |
| Poison, bleeding or another harmful effect | Stops | Stops |
| An enemy blocks the only way | Stops | Stops |
| Items on the way | Walks on | Walks on |

Any key stops both, and pressing `g` or `G` again goes on. They also work in the quest list (`J`).

### Item pages

On an item's page, `j` or `ENTER` does the obvious thing: it eats, drinks or reads what can be used up, and puts on or takes off what can be worn. For anything else it goes back to the list.

The inventory lists what you wear first, then your pack in colored sections: weapons, ammo and throwables, apparel, food and drink, potions and scrolls, and the rest. Identical items share a row with their number (`x2`), and an action takes one of them. Move with the arrows or the mouse wheel and press `ENTER`. If the list is longer than the screen, a scrollbar shows how long it is and where you are. From about 100 columns, a pane beside the list shows the selected item's picture, stats and what changes if you put it on; moving through the list never starts a drawing. The pane waits until the cursor has rested on an item for half a second, so you can run through a long list without delay. The cursor also follows the mouse, and a click opens the item under it. The page shows the item's picture, its stats and what changes if you put it on. From there you can equip, use, throw or drop it. An item without a picture gets one drawn in the background, unless automatic pictures are off.

Press `/` on an item's page to talk to the GM about it. The GM knows which item is open, so "is it better than mine?" or "sell it" is enough, and it can suggest what to do. It is the same conversation as beside the map, only without pictures. `ESC` goes back to the item's keys. "Equip it", "take it off", "use it" and "drop it" work without AI. These happen on the page. For orders that walk, fight or trade, and when a new enemy appears or the item is gone, the game goes back to the map with the chat open.

### Weapons and ammo

You hold one weapon at a time, melee or ranged, and `w` changes to the other kind in one turn, with the shield you used then. Walking into an enemy with a ranged weapon in hand does the same change for you, also for one turn, and the next step strikes. Without a melee weapon in the pack, you strike with the ranged one. Every weapon takes one hand (`1H`) or two (`2H`), and only a one-handed one leaves room for a shield. The model decides that for the weapons of a world when it makes the world. For older worlds it is asked once in the background, and the answer is saved.

`t` shoots. The aim is already on the closest enemy you can hit, so `ENTER` (or `j`, or `t` again) fires. With a melee weapon in hand, `t` first takes up the ranged weapon. That takes a turn, so enemies move before you aim. Knives, darts and spears you have readied with `q` are thrown the same way, without a swap, and `w` reminds you of them if you carry no other ranged weapon. Without a ranged weapon, `t` lists what you can throw. `t` on an item's page throws that item, and in look mode it shoots at the chosen tile.

Abilities (`z`) aim the same way: pick one, and the aim is already on the closest enemy it can reach, so `ENTER` uses it. If a weapon or ability reaches no enemy in sight, the aim doesn't open, no ammo or energy is spent, and the log says why: "Out of range: Cave Rat is 9 steps away, Arcane Bolt reaches 7." While you aim, `Tab` only visits enemies you can hit, and the cross turns red on a tile that is out of range or behind a wall.

A ranged weapon takes its ammo from your pack, and the right end of the status line shows the shots left. Ammo can't be equipped or thrown by hand, unlike throwing knives, darts and spears. Shooting at an adjacent enemy costs 4 to hit. Hitting it with the ranged weapon costs 2 to hit and does little more damage than your fists.

### Illustrations

In the GM chat (`/`), ask to see something ("show me the cave rat") or type `/draw <subject>`. `agy` draws it with its image tool and the game turns the picture into colored ASCII art. This takes about 30-60 seconds and you can keep playing meanwhile.

- One drawing call returns a sheet of up to 100 pictures. A new world draws its first sheet in the background while you create your character: its monsters, items, gods, peoples and common places. They are saved per run, so asking for one of them shows it at once and uses no quota.
- `/draw` alone draws the current scene, and `/draw me` your hero. `/draw new <subject>` always draws a new version.
- One picture costs as much as a full sheet, so no cell is left empty. Your subject gets four designs, and the other cells go to creatures and items of your world. Ask for the same subject again to see its next design.
- Designs can have animation frames, which move in the chat, in `/view` and on item pages. Pictures drawn by older versions stay still.
- Pictures from all your games form a library that is used before anything new is drawn. A creature or item reuses a picture with the same name, or of the same type and color, and the caption says so: `Cave Rat (library: Pendulum Ram)`. An item whose name says what it is only takes a picture of the same thing, so a sling never shows a bow. Its page stays without a picture until one is drawn. People only borrow pictures of people, so Caleb the Town Warden is never shown as a town. If the library covers most of a new world, its first sheet isn't drawn either.
- Borrowed pictures suit the era and technology of your world. Each picture has a setting: fantasy, clockwork, modern, nuclear, scifi, or any (animals, food, crates). It comes from the picture's own words, then from the world it was drawn for. A clashing setting is never borrowed, so a miner's hard hat is no fur helm. Modern goes with nuclear, and nuclear with scifi. If nothing suits, there is no picture until one is drawn.
- A picture borrowed under another name is bent a little: a slight change of shape, and its main color becomes that of the thing. This takes a few milliseconds, uses no AI, and leaves the file in the library as it is.
- Graves of slain monsters come from the whole library, whatever place they were drawn for. A grave leaves the chat after 2 turns. None repeats until all were shown. The game draws a sheet of 16 only while the library has no graves.
- Offline, or while drawing is paused, you get the best match in the library, even if that is only something of the same sort. While drawing is paused, `/draw` says so and names the `/web` command that gets you a real one. `/library` counts the pictures by type, color and setting.
- A shared word is not enough for a match: a spring never shows a bottle of spring water, and a townsperson shows a monster only if the library has no other person. A map tile without a fitting picture shows none until one is drawn.
- Each picture is a small WebP file in `~/.local/share/udom/gallery/library/<folder>/`, about 7 KB, and more if it moves. Folder and file name say what it shows: `elves/dark_elf-grey-hooded-archer_0.webp`. `/draw dark elf` finds it by those words without drawing.
- A name holds up to 10 pictures, `_0` to `_9`. After that nothing new is drawn for it, not even with `/draw new`, and you see the existing ones in turn.
- Ask the GM which pictures are missing or waiting, or type `/library`. Both tell how many creatures and items of your world have their own picture, which items don't, and whether a `/web` prompt still waits for its download.
- You can rename or move the files, or add your own `.webp` files.
- The game downloads shared pictures from the `pictures` branch of this repository when it starts. `/library sync` does it at once. `/library share on` also uploads yours, which needs push rights to the repository. **Everything uploaded is as public as the repository**, including the names you typed after `/draw`.
- All amounts of your world's money share one set of designs, shown in turn. Pictures that older versions drew for single amounts are among them. They are shown when you look at money or ask for a picture of it, not each time some turns up.
- You can also draw on the web. If a drawing fails, or `/draw` is refused because the picture quota is used up, the game copies a prompt for a full sheet to your clipboard. `/web <subject>` does the same at any time and uses no tokens; `/web` alone fills the sheet with what your world still lacks, also the books you found. If up to 50 things are missing, they all move, on one or two sheets; with more, each first gets a still picture. While the game can't draw, the GM tells you when pictures are missing and asks you to type `/web`. Paste the prompt into an image tool such as gemini.google.com and download the picture. If Gemini answers with text instead of a picture, for example that a sheet has too many cells, paste the prompt into a new thread. The game watches `~/Downloads` for an hour and adds the picture by itself, also after a restart. Then it deletes the downloaded file.
- Within that hour you can add more pictures made from the same prompt: each one is added as further designs. Only a second sheet of the hero (`/web hero`) needs `/import`, as it replaces the first. A copy of a sheet that was already added and deleted is deleted too. After the hour `/import` still adds pictures, and `/import <file>` takes one from another folder, where the file stays. A picture always belongs to the last prompt of the same world. A failed automatic drawing never replaces a prompt that still waits for its picture; `/web` and `/draw` do. `/web` and `/import` also work offline.
- Where text flows beside a picture (chats of 70 columns or more), one that appears by itself is shown at full size, or nearly, if that leaves a column for the text. The largest pictures (80 columns, 40 rows) need a terminal of 192 columns and 45 rows for that, or 172 columns to be a little smaller. Without that room it takes at most half the height and 20 rows. One you asked for (`/draw`, "show me", `d` in look mode) keeps its full size, as far as it fits. In narrower chats every picture does. `/view` shows the latest one full screen. On small terminals, pictures open full screen by themselves.
- The animated scene on the world-creation screen is drawn for your theme and appears after about 20 seconds. The scene is saved, so the same theme shows it at once next time.
- Each run allows 40 drawing calls (`illustration` role in `settings.json`). Drawing new ones needs live AI.
- Pictures have their own Google quota, and AI credits don't cover it. When it runs out, drawing pauses until it resets and the GM chat tells you when that is.
- If Google's picture server is busy, automatic pictures stop for 30 minutes. `/draw` still tries at once. A failed try also uses tokens, because `agy` plans the picture first.
- The token counts in Settings are new tokens. Cached ones are shown separately. A drawing takes about 11k, mostly because the model has to pass the long description on to the image tool. Versions of `agy` without custom agents need 40k to 50k.
- With a local GM model, the chat header shows the local tokens of this run. If there is room, a line below shows what the run used online and what is left of the Gemini quota, because pictures and world building still use Gemini. The setup check at startup is not counted.
- Colors look best on a 256-color terminal.

When a picture is borrowed under another name, the model for small jobs checks once in the background
whether it can stand for the thing. A picture that doesn't fit is replaced, and the answer is kept
for all worlds in `gallery/.checks.json`. This is a short text request, so it also works while
drawing is paused. It is skipped offline, and local models leave it to the `agy` fallback model.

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
python3 tools/dev.py test-changed   # after a local change: only the tests for the changed code and its direct callers
python3 tools/dev.py push           # lint, all tests, then git push to main if everything passes
python3 tools/dev.py test           # all tests, without a push
```

`test-changed` looks at uncommitted changes. Add `--since <commit>` to include commits, or `--list` to only see the tests. It finds tests by name in the source and tells you about changed code that no test reaches.

It also always plays copies of your five latest saves with the changed code (`tests/test_latest_saves.py`), and so does `push`. Your saves are only read, and never leave your computer. Without saves, this check is skipped.

After pulling, follow [docs/TESTING.md](docs/TESTING.md), which includes the manual Steam Deck checks.

See [docs/PROGRESS.md](docs/PROGRESS.md) and `docs/demos/M0.md`–`M10.md` for milestone summaries and measurements.
