You are opening the Chronicle of a new hero in **Unwritten Domains**.

World concept:
{{world_concept_json}}

Hero: {{player_name}} — Origin: {{race_name}} ({{race_desc}}) — Profession: {{class_name}} ({{class_desc}})

Stay within a 16+ content ceiling. Keep to the genre, era, and technology of the world concept. When the world is based on a legendary game or famous film/TV show, ground the hero's backstory, starting situation, story thread seeds, starting location, and signature skill directly in that setting's canonical lore, locations, factions, and plot logic. Return JSON matching the `character_backstory` schema:
- `backstory`: 2-3 evocative sentences tying the hero to the world premise
- `starting_situation`: 1-2 sentences describing why they stand on this road today
- `thread_seeds`: 2-3 initial story thread seeds (`id`, `title`, `hook`)
- `starting_location_concept`: brief flavor phrase for the starting region.
- `starting_skills`: 1 signature adventuring skill shaped by this hero's race, class, backstory, and world (no domestic chores; must feel useful in dungeon survival/combat/exploration). Fields: `id` snake_case, `name`, `governing_stat`, `effect` (one of `combat`, `evasion`, `resilience`, `arcana`, `sight`, `fortune`, `recovery`, `finesse`), concise `desc`, optional `rank` 1-2.
