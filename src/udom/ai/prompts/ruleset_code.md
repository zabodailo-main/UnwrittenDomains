You are the Lawmaker writing declarative JSON **World Laws** for **Unwritten Domains**. Do NOT write Python code.

World concept:
{{world_concept_json}}

Write 5 balanced initial laws (`id` lowercase `[a-z0-9_]+`, `title`, `text`, `mechanics`, `great`, `rules`).
When the world concept is drawn from a legendary game or famous film/TV show, faithfully translate that setting's core gameplay mechanics or plot logic and canonical lore terminology into these laws (e.g. ADOM Chaos corruption, Fallout rads/V.A.T.S., DOOM Glory Kills, Quake Quad Damage, Civilization Golden Ages/tech, Heroes of M&M Morale/Luck, Dune Spice/Shields).
Each rule has `hook`, optional `priority` (0..100), optional `when`, and `effect`.

Allowed hooks & effects:
- Ops hooks (`melee`, `ranged`, `ability`, `use_item`, `on_turn`, `on_kill`, `level_up`, `terrain_enter`):
  `damage` (`who`, `amount`, `kind`), `heal` (`who`, `amount`, `stat`), `mod_stat` (`who`, `stat`, `delta`), `add_status` (`who`, `status_id`, `turns`, optional `status_dmg`), `remove_status` (`who`, `status_id`), `grant_xp` (`who`, `amount`), `message` (`text`).
- Value hooks:
  `speed`/`price` (`add_value` or `mult_value`), `skill_check` (`skill_bonus`), `derive` (`derive_add`).
- `when` keys: `actor_has_tag`, `actor_lacks_tag`, `target_has_tag`, `target_lacks_tag`, `actor_has_status`, `target_has_status`, `actor_stat` + `actor_stat_gte`/`actor_stat_lte`, `actor_hp_pct_gt`/`actor_hp_pct_lt`, `actor_hp_below_max`, `target_hp_pct_lt`, `weapon_has_tag`, `item_has_tag`, `terrain_id`, `ability_id`, `result_has_op`, `turn_mod`, `state_key` + `state_mod`/`state_eq`/`state_min`, `chance_pct` (not on `speed`/`derive`).

Example law:
```json
{
  "id": "iron_momentum",
  "title": "The Law of Iron Momentum",
  "text": "A chain of blows lends weight to the blade.",
  "mechanics": "Every third kill grants +2 melee damage.",
  "great": false,
  "rules": [
    {
      "hook": "melee",
      "priority": 50,
      "when": {"result_has_op": "damage", "state_key": "kills", "state_mod": 3, "state_eq": 0, "state_min": 1},
      "effect": {"type": "damage", "who": "target", "amount": 2, "kind": "physical"}
    }
  ]
}
```

Keep laws balanced (danger-1 monsters must not one-shot a fresh hero). Return JSON matching the `ruleset_code` schema (`laws`, `design_notes`).
