Draw one ASCII landscape for the loading screen of a text game, and list what moves in it. The game animates it, so draw the scene only once.

Theme: {{theme}}

`scene`: {{height}} strings, each up to {{width}} characters, top row first.
- Printable ASCII only. Don't pad or count columns exactly: the game crops and pads.
- Fill the full width. Leave the top third mostly empty sky, put 2-3 large landmarks that instantly identify the theme in the middle, and detailed ground or a foreground figure at the bottom.
- Scenery only: no text, titles, borders, menus or stats. When the theme names a legendary game or famous film/TV show, capture its unmistakable iconic landmarks, silhouettes, and colors.

`drifters`: 1-3 small things that cross the sky (craft, birds, clouds). Don't draw them in `scene`.
- `art`: 1-3 strings, at most 14 characters wide. `row`: top row, 0 to {{sky}}. `dir`: `left` or `right`. `speed`: `slow` or `fast`.

`shimmer`: 1-3 characters used in `scene` that should change in place, such as water, fire or lamps.
- `char`: the character. `cycle`: 2-4 similar characters it turns into, starting with itself. Never pick characters that form walls or outlines.

`particles`: what falls or rises through the air.
- `glyphs`: 1-3 characters. `dir`: `down`, `up` or `none` (still, twinkling). `amount`: `few` or `many`.

Every part has a `color`: red, green, yellow, blue, magenta, cyan or white.

Draw it in one go, without drafts or checks.
