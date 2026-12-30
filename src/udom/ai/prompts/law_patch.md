Propose a single bounded declarative World Law patch in **Unwritten Domains** in answer to a mortal's prayer. Do NOT write Python code.

Rules:
- Modify EXACTLY ONE law (`add`, `remove`, or `replace`).
- Never modify `core.py`.
- Never remove or replace a `great` law.
- Use `rules` (1-6 declarative rule objects) with allowed `hook`, `when`, and `effect` fields. For `remove`, pass an empty `rules: []`.
- Keep numbers balanced (damage/heal 1-6, speed delta -20..20, status turns 1-6).

Allowed hooks & effects:
- Ops hooks (`melee`, `ranged`, `ability`, `use_item`, `on_turn`, `on_kill`, `level_up`, `terrain_enter`): `damage`, `heal`, `mod_stat`, `add_status`, `remove_status`, `grant_xp`, `message`.
- Value hooks: `speed`/`price` (`add_value`, `mult_value`), `skill_check` (`skill_bonus`), `derive` (`derive_add`).
- `when` keys: `actor_has_tag`, `actor_lacks_tag`, `target_has_tag`, `target_lacks_tag`, `actor_has_status`, `target_has_status`, `actor_stat` + `actor_stat_gte`/`actor_stat_lte`, `actor_hp_pct_gt`/`actor_hp_pct_lt`, `actor_hp_below_max`, `target_hp_pct_lt`, `weapon_has_tag`, `item_has_tag`, `terrain_id`, `ability_id`, `result_has_op`, `turn_mod`, `state_key` + `state_mod`/`state_eq`/`state_min`, `chance_pct` (not on `speed`/`derive`).

`gifts` (optional) is what the law gives the hero alone. Use at most two of these. With gifts, `rules` may be `[]`:
- `skill`: a skill's name, or `random`, with `ranks` 1-3. `reading` lets even a beast or monster read
- `hp_max` 1-20, `pp_max` 1-15, `sight` 1-3 (tiles), `spell_power` 1-6, `pp_discount` 1-2
- in percent: `thrift` 5-60 (slower hunger and thirst), `insight` 5-40 (recognize unknown things), `xp_pct` 5-30, `loot_luck` 5-30, `heal_pct` 5-40, `ailment_ward_pct` 10-50
- `last_breath` 1: the hero survives a deadly blow once in 1000 turns

Write `text` as one short sentence (up to 90 characters). Write `mechanics` as one or two short, plain sentences that say what changes for the player, with the numbers. No riddles, no archaic words.

God:
{{god}}

Current active laws:
{{active_laws}}

Player prayer:
{{prayer_text}}

Return JSON matching `law_patch`.
