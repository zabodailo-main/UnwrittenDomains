Write ONE bespoke starting World Law for **Unwritten Domains** matching the `law_patch` JSON schema (`action` must be `"add"`). Do NOT write Python code — use only declarative JSON `rules`.

World concept:
{{world_concept_json}}

Keep `title`, `text`, and `god_reply` faithful to the genre, era, lore terminology, and canonical naming of the world concept. When the world is based on a legendary game or famous film/TV show, translate its core gameplay mechanics or plot logic directly into balanced declarative JSON World Laws (for example: ADOM Chaos corruption, Fallout radiation/V.A.T.S., DOOM Glory Kills, Quake Quad Damage, Civilization Golden Ages/tech, Heroes of M&M Morale/Luck, Dune Spice/Shields). The example below is from a different world.

Law slot: {{law_slot}}
Existing law IDs (do NOT duplicate these): {{existing_laws}}

DECLARATIVE RULE VOCABULARY:
- `hook`: `melee`, `ranged`, `ability`, `use_item`, `on_turn`, `on_kill`, `level_up`, `terrain_enter`, `speed`, `price`, `skill_check`, `derive`
- `priority`: integer `0..100` (default `50`)
- `when` (optional conditions, all must match):
  `actor_has_tag`, `actor_lacks_tag`, `target_has_tag`, `target_lacks_tag`, `actor_has_status`, `target_has_status`, `actor_stat` + `actor_stat_gte`/`actor_stat_lte`, `actor_hp_pct_gt`/`actor_hp_pct_lt`, `actor_hp_below_max`, `target_hp_pct_lt`, `weapon_has_tag`, `item_has_tag`, `terrain_id`, `ability_id`, `result_has_op`, `turn_mod`, `state_key` + `state_mod`/`state_eq`/`state_min`, `chance_pct` (0 < x <= 100; NOT allowed on `speed`/`derive`)
- `effect`:
  - Ops hooks (`melee`, `ranged`, `ability`, `use_item`, `on_turn`, `on_kill`, `level_up`, `terrain_enter`):
    - `{"type": "damage", "who": "actor"|"target", "amount": 1..10, "kind": "physical"|"fire"|"cold"|...}`
    - `{"type": "heal", "who": "actor"|"target", "amount": 1..10, "stat": "hp"|"pp"}`
    - `{"type": "mod_stat", "who": "actor"|"target", "stat": "...", "delta": -10..10}`
    - `{"type": "add_status", "who": "actor"|"target", "status_id": "...", "turns": 1..10, "status_dmg": 0..10}`
    - `{"type": "remove_status", "who": "actor"|"target", "status_id": "..."}`
    - `{"type": "grant_xp", "who": "actor"|"target", "amount": 1..50}`
    - `{"type": "message", "text": "..."}`
  - `speed` / `price`: `{"type": "add_value", "delta": -50..50}` or `{"type": "mult_value", "factor": 0.5..2.0}`
  - `skill_check`: `{"type": "skill_bonus", "delta": -5..5}`
  - `derive`: `{"type": "derive_add", "key": "...", "delta": -10..10}`

`gifts` (optional) is what the law gives the hero alone. Use at most two of these. With gifts, `rules` may be `[]`:
- `skill`: a skill's name, or `random`, with `ranks` 1-3. `reading` lets even a beast or monster read
- `hp_max` 1-20, `pp_max` 1-15, `sight` 1-3 (tiles), `spell_power` 1-6, `pp_discount` 1-2
- in percent: `thrift` 5-60 (slower hunger and thirst), `insight` 5-40 (recognize unknown things), `xp_pct` 5-30, `loot_luck` 5-30, `heal_pct` 5-40, `ailment_ward_pct` 10-50
- `last_breath` 1: the hero survives a deadly blow once in 1000 turns

Write `text` as one short sentence (up to 90 characters). Write `mechanics` as one or two short, plain sentences that say what changes for the player, with the numbers. No riddles, no archaic words.

Keep laws balanced and flavorful (1-3 rules). Example:
```json
{
  "action": "add",
  "law_id": "salt_oath",
  "title": "The Law of the Salt Oath",
  "text": "Tide-sworn strikes bite deeper when blood is spilled.",
  "mechanics": "Adds +1 cold damage on damaging melee hits.",
  "god_reply": "The brine seals your vow.",
  "piety_cost": 10,
  "rules": [
    {
      "hook": "melee",
      "priority": 55,
      "when": {"result_has_op": "damage"},
      "effect": {"type": "damage", "who": "target", "amount": 1, "kind": "cold"}
    }
  ]
}
```

Return JSON matching `law_patch`.
