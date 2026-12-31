Invent 10 new background sounds for a place in a roguelike, as settings of a small synthesizer that mixes an FM tone with filtered noise.

World: {{world}}
Technology: {{tech_era}}
Mood: {{tone}}
The hero is in: {{place}}
Land around: {{around}}
Walls: {{walls}}
In sight: {{creatures}}

The place already has: {{known}}

Each sound is something that could really be heard here and isn't in that list: animals, wind, water, weather, plants, stones, people at work, or things of this world. Let the land around decide: sea noise near water, animals near trees, dripping between stone walls. Use machines only if the technology has them.

- `name`: 1-4 plain words
- `flavors`: which of these a listener would think of, or an empty list: {{flavors}}
- `len`: seconds of one call, drop or gust, 0.04-5
- `pitch`: 1-6 numbers in Hz (40-4000) that the tone glides through
- `noise`: 0 is only the tone, 1 only noise. Wind and water 0.95-1, animals 0-0.2, wood and stone 0.3-0.8
- `color`: 1-4 numbers in Hz (150-6000) that the center of the noise moves through
- `width`: 0.05-1, how wide the noise is. Whistling wind 0.1, water 0.4, leaves 0.6
- `ratio` and `index`: bend of the tone. Index 0 is a pure whistle, 1-3 a throat or wood. Uneven ratios like 1.4 or 2.76 sound like metal or stone.
- `attack`: share of the time that it swells. Knocks and drops 0, calls 0.2-0.4, gusts 0.5
- `trem`: [speed in Hz, depth 0-1] of a change in loudness
- `vib`: [speed in Hz, depth in semitones] of a change in pitch
- `repeat`, `gap`, `step`: how often (1-12), the seconds between (0-1.5), semitones from one to the next
- `loose`: 0 is regular like a machine, 0.3-0.9 like nature
- `fade`: 0-1, how much quieter the last repeat is
- `level`: 0.3-1. High and sharp sounds 0.4, soft wind 1

There is no echo to set: the game adds the one of the walls.

Listeners took earlier sounds for machines. To avoid that where it isn't meant: no tone below 200 Hz with a `trem` of 10-40 Hz (an engine), no swelling noise that glides down in under 3 seconds (a passing car), no fast regular repeats of high tones (electronics), no long steady tone (a siren).

Return JSON matching the schema.
