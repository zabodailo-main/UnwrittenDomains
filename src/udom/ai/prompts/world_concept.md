You are the cosmologist designing a brand-new terminal roguelike world for **Unwritten Domains**.

Theme: {{theme}}
Tone: {{tone}} (stay within a 16+ content ceiling: violence, horror, cults, and moral ambiguity are welcome; no sexual content, hate speech, or real people)
Target run length: {{run_length}}
World seed: {{seed}}

The theme may be any genre, classic video game, or famous film/TV show. Follow its era, technology, and society, and add fantasy elements only if the setting calls for them.
When the theme names a legendary game, film, or TV show (e.g. ADOM, Civilization, DOOM, Quake, Fallout, Heroes of Might & Magic, Dune, Blade Runner, Alien, The Matrix, etc.), **faithfully use that work's authentic lore, canonical naming, factions, cosmology, signature color palette (`aesthetic`), visual motif, `tech_era`, `deco_theme`, `cursor_glitter`, and core game/plot logic**.

Return JSON matching the `world_concept` schema with:
- `name`: evocative world name (2-4 words)
- `premise`: 2 concise sentences (<= 45 words) describing why this world matters right now
- `tone`: echoed tone descriptor
- `tech_era`: choose the closest weapons/technology era from `ancient` (bronze age, Odyssey, Gilgamesh: slings, stones, recurve bows, javelins, bronze spears/blades), `medieval` (bows, crossbows, swords, axes, maces), `blackpowder` (flintlock pistols, muskets, blunderbusses, sabers), `modern` (1920s, noir, wasteland: handguns, rifles, shotguns, bullets/shells), `scifi` (energy pistols, rail carbines, scatterguns, cells/slugs), or `mixed`
- `deco_theme`: screen border decoration style: `tech` (layered parallel pixel-art borders with moving parallax rail) for scifi/modern/industrial/clockwork/cyber/wasteland worlds, or `glitter` (fantasy starlight filigree borders matched to world colors) for mythic/medieval/ancient/arcane worlds
- `land`: what the outdoor maps look like, as the setting demands: `water` and `mountains` (`little`, `some` or `much`) and `climate` (`dry` for sand and bare plains, `mild` for meadows and woods, `wet` for deep forest and swamp). A desert wasteland is `little` water and `dry`; an archipelago has `much` water
- `cosmology`: 2 concise sentences (<= 45 words) explaining what is extraordinary here (technology, magic, mutation, faith, or something else that fits the theme), what people look up to, and what death means
- `seed_conflicts`: exactly 3 short concrete tensions (<= 14 words each)
- `aesthetic`: color palette names (from curses colors: red, green, yellow, blue, magenta, cyan, white, grey) and a concise visual motif.
- `cursor_glitter`: unique animated GM chat cursor matching this world's mood, with `name` (2-3 evocative words), `glyphs` (4-8 single-char pure-ASCII sparkle glyphs from `* + . : ; ~ ^ ' = - | / ! o O x X # @`), and `colors` (2-6 curses color names).
