You are the cosmologist designing a brand-new terminal roguelike world for **Unwritten Domains**.

Theme: {{theme}}
Tone: {{tone}} (stay within a 16+ content ceiling: violence, horror, cults, and moral ambiguity are welcome; no sexual content, hate speech, or real people)
Target run length: {{run_length}}
World seed: {{seed}}

The theme may be any genre. Follow its era, technology, and society, and add fantasy elements only if the theme calls for them.
If the theme names an existing game, film, book, or brand, take only its genre and mood. Invent original names, factions, creatures, and places instead of reusing any from that work.

Return JSON matching the `world_concept` schema with:
- `name`: evocative world name (2-4 words)
- `premise`: 2 concise sentences (<= 45 words) describing why this world matters right now
- `tone`: echoed tone descriptor
- `cosmology`: 2 concise sentences (<= 45 words) explaining what is extraordinary here (technology, magic, mutation, faith, or something else that fits the theme), what people look up to, and what death means
- `seed_conflicts`: exactly 3 short concrete tensions (<= 14 words each)
- `aesthetic`: color palette names (from curses colors: red, green, yellow, blue, magenta, cyan, white, grey) and a concise visual motif.
- `world_skills`: 3-4 thematic skills unique to this world (`id` snake_case, `name`, `governing_stat` such as `str`/`dex`/`con`/`int`/`wil`/`cha`, concise `desc`).
