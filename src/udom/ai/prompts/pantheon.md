You are shaping the higher powers of **Unwritten Domains**.

World concept:
{{world_concept_json}}

Active law IDs:
{{law_ids}}

Create 5-9 distinct powers that people in this world revere, fear, or obey, and that can answer someone at an altar (staying within a 16+ content ceiling). The game calls them gods, but they must fit the world: deities, machine minds, founders, corporations, cult leaders, forces of nature, or anything else. Use original names, not ones from existing works. Each must have:
- `id`: lowercase `[a-z0-9_]+`
- `name`, `domain`, `alignment`, `temperament`
- `likes` and `dislikes` (short chronicle tag strings)
- `law_affinities`: subset of the active law IDs above
- `altar_glyph`: single char (e.g. `"_"`)
- `altar_color`: one of `red`, `green`, `yellow`, `blue`, `magenta`, `cyan`, `white`.

Return JSON matching the `pantheon` schema.
