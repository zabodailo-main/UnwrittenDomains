Design an overworld chunk for **Unwritten Domains** ({{width}}x{{height}}, chunk `{{cx}},{{cy}}`, danger `{{danger}}`).

World summary: {{world_summary}}
Story brief: {{story_brief}}
Neighbor border hints: {{neighbor_edges}}
Allowed terrain IDs: {{terrain_ids}}

Return JSON matching `overworld_chunk`. Ensure roads/paths meet the border hints, every `rows` string has length `width`, and `locations` sit on passable tiles.
