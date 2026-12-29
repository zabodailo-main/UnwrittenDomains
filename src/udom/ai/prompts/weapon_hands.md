Decide for each weapon of a text roguelike whether a person uses it with one hand or with both.

World: {{world_name}}
Technology: {{tech_era}}

Weapons, one per line as `id: name - description`:
{{weapons}}

Judge by what the name and description say the thing is. Pistols, knives, swords, hatchets, and clubs usually take one hand. Rifles, bows, shotguns, sledgehammers, and long poles take two. A shield fits only beside a one-handed weapon.

Return JSON matching the schema, with every id above exactly once in `weapons`:
- `id`: the id, unchanged
- `hands`: 1 or 2
