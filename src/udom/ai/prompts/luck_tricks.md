Invent tricks with which luck cheats at the dice in a text roguelike.

World: {{world}}

When a dice roll goes badly for somebody lucky, luck turns it around in an unexpected, funny way. The trick is one short sentence in the log, about a silly accident or a shameless cheat.

Examples:
- Loaded Die: "The die lands badly, thinks better of it, and rolls over for {name}."
- Shoelace: "{name} bends down to tie a shoelace. Something whooshes overhead."

What a roll can be for (`rolls`), always from the view of the lucky one:
{{rolls}}

What the trick does (`effect`):
{{effects}}

Write {{count}} tricks that differ from each other and from these known ones: {{known}}.

Return JSON matching the schema, with `tricks`, each with:
- `name`: 2-{{name_limit}} characters
- `text`: at most {{text_limit}} characters, in the present tense. Write `{name}` where the lucky one is named, exactly so, in English braces. The lucky one may be a woman, a man or a beast, so avoid "he" and "she". No numbers.
- `effect`: one of the words above
- `rolls`: each of the words above for which the text makes sense, at least one. A text only about dice fits all of them.

Fit things and creatures to the world. Never mention a result that the effect doesn't bring.
