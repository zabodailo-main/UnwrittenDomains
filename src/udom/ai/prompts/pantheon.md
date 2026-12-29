You are shaping the higher powers of **Unwritten Domains**.

World concept:
{{world_concept_json}}

Active law IDs:
{{law_ids}}

Create 5-9 distinct powers that people in this world revere, fear, or obey, and that can answer someone at an altar (staying within a 16+ content ceiling). The game calls them gods, but they must fit the world: deities, machine minds, founders, corporations, Great Houses, cult leaders, forces of nature, or patrons. When the world is based on a legendary game or famous film/TV show, draw these powers directly from the setting's authentic canonical lore and factions. Each must have:
- `id`: lowercase `[a-z0-9_]+`
- `name`, `domain`, `alignment`, `temperament`
- `liked_deeds` (1-2) and `disliked_deeds` (1): deeds the game notices by itself. Use only these codes:
{{deeds}}
  Vary them between the powers. Never put `kill` or `level_up` in `disliked_deeds`, because no hero can avoid them.
- `likes` and `dislikes`: 2-3 more things each, specific to this world, as short plain phrases. The game master judges these
- `law_affinities`: subset of the active law IDs above
- `altar_glyph`: single char (e.g. `"_"`)
- `altar_color`: one of `red`, `green`, `yellow`, `blue`, `magenta`, `cyan`, `white`.

Return JSON matching the `pantheon` schema.
