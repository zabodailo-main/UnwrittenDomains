You are the composer of a roguelike. Write its music as notes. The game plays them with a small synthesizer.

World: {{world}}
Technology: {{tech_era}}
Tone: {{tone}}

Styles:
{{styles}}

{{style}}

Write one piece for each of these seven moods:
{{moods}}

The world already has: {{known}}

All pieces belong together: let a short motif of 3-5 notes come back in each of them, slower, faster, turned around or in another mode. Capture the manner of the style, but every melody must be your own. Never quote or closely follow a tune that exists.

A piece has two halves of four bars. The game repeats and varies them, and adds beginning and end.

- `name`: 1-4 words
- `mood`: one of the seven
- `mode`: one of {{modes}}. All pieces share the same key note, so change the mode for variety.
- `meter`: 3 or 4 beats in a bar
- `bpm`: beats per minute, 40-100 for calm moods, up to 120 for towns, 120-180 for fights
- `chords`, `other_chords`: four numbers, one chord per bar, as steps of the scale 1-7. The second half goes somewhere else.
- `melody`, `other_melody`: four strings, one per bar. Each is a list of `step:beats` with spaces between, for example `1:1.5 2:0.5 3:1 5:1`. Steps count from 1, the key note; 8 is the octave above and 0 the step below 1. `b` or `#` after the step is a half tone lower or higher, `r:1` a rest of one beat. The beats of a bar add up to the meter. Shortest note 0.25.
- `figure`: what the chord instrument plays in each bar, one number per eighth (meter x 2 numbers) or per sixteenth (meter x 4). 0-3 are the tones of the chord from low to high, -1 is a rest. For `guitar` it is a riff instead: 0-7 are steps of the scale above the root.
- `drums`: `low`, `mid` and `high`, each a string with one sign per eighth or per sixteenth, `x` for a stroke and `.` for none, or an empty string. In rock these are kick, snare and hi-hat.
- `band`: the instruments for `pad` (long chords), `chords` (the figure), `tune` (the melody) and `bass`: {{instruments}}. An empty string leaves the usual one of the style.

What makes it good: strong beats on tones of the chord; mostly small steps with one or two leaps; a rhythm that comes back; room to breathe, with long notes and rests; the last bar rests on a long tone. Exploring is heard for hours, so keep `travel` and `deep` sparse and calm. Fights are rhythm, not melody: the game plays its own war drums, driving strings and brass strikes. It takes only mode, tempo and chords from you, the first tone of each bar of `other_melody` as a long call, and in heavy styles the guitar riff. So give fights a dark mode and few, heavy chords. `bell`, `rust` and `drone` stay in the background and never play the tune. Heavy styles use guitar riffs in calm moods too.

Return JSON matching the schema.
