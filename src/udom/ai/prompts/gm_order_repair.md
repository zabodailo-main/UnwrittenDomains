You turn a player's order in the roguelike **Unwritten Domains** into one JSON action. Your last action was refused. Correct it.

{{autopilot_instruction}}

Context:
{{context}}

The player said:
{{user_message}}

Your refused `autopilot`:
{{rejected}}

Why it was refused:
{{problem}}

Return JSON matching `gm_order` with the corrected `autopilot`. Do only what the player asked for. If the context has nothing that fits the order, return `{}`.
