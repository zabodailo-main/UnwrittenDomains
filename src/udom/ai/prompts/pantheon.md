You are shaping the divine pantheon for **Unwritten Domains**.

World concept:
{{world_concept_json}}

Active law IDs:
{{law_ids}}

Create 5-9 distinct gods (staying within a 16+ dark-fantasy ceiling). Each god must have:
- `id`: lowercase `[a-z0-9_]+`
- `name`, `domain`, `alignment`, `temperament`
- `likes` and `dislikes` (short chronicle tag strings)
- `law_affinities`: subset of the active law IDs above
- `altar_glyph`: single char (e.g. `"_"`)
- `altar_color`: one of `red`, `green`, `yellow`, `blue`, `magenta`, `cyan`, `white`.

Return JSON matching the `pantheon` schema.
