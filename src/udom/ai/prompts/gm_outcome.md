Adjudicate the player's free-text action in **Unwritten Domains**.

Return a `gm_outcome` JSON object with crisp second-person `narration` and at most 10 closed `ops`.
You must NEVER roll dice yourself: when an outcome is uncertain, emit a `check` op with `stat_or_skill`, `difficulty`, `on_success`, and `on_failure`.

Allowed GM ops: `damage`, `heal`, `mod_stat`, `set_stat`, `add_status`, `remove_status`, `move`, `knockback`, `spawn`, `destroy`, `give_item`, `take_item`, `set_state`, `grant_xp`, `piety`, `reveal`, `message`, `chronicle`, `noop`, `check`, `start_dialogue`, `faction`, `quest_update`, `thread_touch`, `transform_terrain`, `impossible`.

Player action:
{{action}}

Local context:
{{context}}
