Design a unique animated glittering cursor style for the terminal roguelike world below.

World name: {{world_name}}
Premise: {{premise}}
Tone: {{tone}}
Tech era: {{tech_era}}
Visual motif: {{motif}}
Palette: {{palette}}

Return JSON matching `cursor_glitter`:
- `name`: evocative 2-3 word label describing the sparkle motif (e.g. "Radium Ember", "Bronze Sunmote")
- `glyphs`: 4 to 8 single-character pure-ASCII sparkle glyphs chosen from `* + . : ; ~ ^ ' = - | / ! o O x X # @` (no `_`, no brackets, no quotes, no spaces)
- `colors`: 2 to 6 curses color names chosen from `red`, `green`, `yellow`, `blue`, `magenta`, `cyan`, `white`, `grey` matching the world's mood and palette
