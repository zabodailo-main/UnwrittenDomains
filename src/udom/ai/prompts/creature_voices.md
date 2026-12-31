Design a short cry for each creature of a roguelike, as settings of a small FM synthesizer.

World: {{world_name}}
Technology: {{tech_era}}

Creatures, one per line as `id: name (kind) - description`:
{{creatures}}

A tone (`pitch`) is bent by a second wave (`ratio`, `index`), mixed with `noise`, shaken (`growl`, `vibrato`) and formed by a moving mouth (`mouth`).

- `pitch`: 1-6 numbers in Hz that the cry glides through. Huge 35-90, large 80-200, human 120-350, small 400-1200, tiny or ghostly up to 2500.
- `mouth`: 2-4 formant frequencies in Hz from 200 to 4000 that the mouth moves through. Low is closed, high is open. An empty list for machines and chirps without a mouth.
- `len`: seconds of one cry, 0.05-1.6
- `ratio`: 0.5, 1 or 2 sounds like a throat, uneven values like 1.41 or 3.7 like metal or insects
- `index`: 0 is a pure whistle, 2-4 a voice, 6-10 harsh
- `noise`: 0-1. Breath 0.2, hiss 0.7
- `growl_hz` and `growl`: speed 0-60 and depth 0-1 of a rough shake. Snarls use about 28 and 0.7.
- `vibrato_hz` and `vibrato`: speed 0-12 and depth 0-4 in semitones. Wails use about 5 and 1.5.
- `attack`: share of the time that the cry swells, 0.02-0.6
- `repeat` and `gap`: 1-6 cries, and the seconds between them, 0-0.4
- `echo`: 0-0.5, only for ghosts and huge creatures

Judge by what the name and description say the creature is. Make kinds of creatures easy to tell apart by ear: vary size, length, rhythm and roughness. Machines beep, click or hum, insects chirp or buzz, people shout or mutter, plants creak or breathe.

Return JSON matching the schema, with every id above exactly once in `voices`, unchanged.
