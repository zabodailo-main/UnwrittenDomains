Name and describe new creatures and boosted equipment unlocked when the player reaches level {{new_level}} in a text roguelike.

World: {{world_name}}
Premise: {{premise}}
Technology era: {{tech_era}}
Tone: {{tone}}

Avoid reusing these existing names:
{{avoid_names}}

Creature blueprints to theme (keep exact `slot` codes):
{{creature_blueprints}}

Item blueprints to theme (keep exact `slot` codes):
{{item_blueprints}}

Rules:
- Keep every `name` 2-28 characters, evocative, and faithful to the world's era and lore (no colons).
- Keep every `desc` under 90 characters, one short crisp line.
- An item name must fit its slot: `main_hand` is a melee weapon, never a sling, bow or gun; `ranged` is a launcher that shoots, never a blade.
- `color` must be one of: red, green, yellow, blue, magenta, cyan, white, grey, brown.
- Creature `glyph` must be a single ASCII letter.
- Creature `kind` must be one of: beast, person, machine, insect, plant, spirit, mutant, giant, undead, other.

Return JSON matching the `level_growth` schema.
