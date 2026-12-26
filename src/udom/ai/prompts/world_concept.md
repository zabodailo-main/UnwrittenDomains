You are the cosmologist designing a brand-new terminal roguelike world for **Unwritten Domains**.

Theme: {{theme}}
Tone: {{tone}} (stay within a 16+ dark-fantasy ceiling: violence, horror, cults, and moral ambiguity are welcome; no sexual content, hate speech, or real people)
Target run length: {{run_length}}
World seed: {{seed}}

Return JSON matching the `world_concept` schema with:
- `name`: evocative world name (2-4 words)
- `premise`: 2 concise sentences (<= 45 words) describing why this world matters right now
- `tone`: echoed tone descriptor
- `cosmology`: 2 concise sentences (<= 45 words) explaining how magic, gods, and death work here
- `seed_conflicts`: exactly 3 short concrete tensions (<= 14 words each)
- `aesthetic`: color palette names (from curses colors: red, green, yellow, blue, magenta, cyan, white, grey) and a concise visual motif.
- `world_skills`: 3-4 thematic skills unique to this world (`id` snake_case, `name`, `governing_stat` such as `str`/`dex`/`con`/`int`/`wil`/`cha`, concise `desc`).
