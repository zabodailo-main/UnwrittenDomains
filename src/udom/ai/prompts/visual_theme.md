Design the terminal look of one world in the text roguelike **Unwritten Domains**: its colors, the animated border around every menu, a small crest and a tiny status bar animation. Players see it on a black terminal for hours, so it must be striking but easy to read.

World concept:
{{world_concept_json}}

Take everything from this world: its signature colors, materials, weather, machines or magic. If it is based on a famous game, film or show, use that work's own look. It must not look like a generic fantasy or sci-fi screen.

Return JSON matching the schema:
- `name`: 2-3 words that name the look, at most 20 characters
- `colors`: a `#rrggbb` shade for each of the nine color names. All nine must be clearly different from each other and bright enough for text on black. `red` must still look red and `green` must look green, since they mark danger and safety. `white` is the normal text, `grey` the quiet text. Give every shade a slight tint of the world.
- `inner_color`: color name of the still border and headings
- `outer_color`: color name of the moving border, different from `inner_color`
- `frame`: line style of the still border: `light` ┌─┐, `heavy` ┏━┓, `double` ╔═╗, `pillared` ╓─╖, `gilded` ╒═╕ or `round` ╭─╮
- `motion`: how the outer border moves: `drift` (wind, flows right and falls), `rise` (flames, bubbles, flows left and up), `circle` (a patrol or signal around the screen), `pulse` (waves from the middle), `twinkle` (stars, sparks)
- `speed`: `slow`, `normal` or `fast`
- `band`: the repeating pattern of the moving border, 12-32 characters, about half of them spaces, such as `· ░▒▓▒░   ▄▀▄   `
- `side`: the same for the left and right side, 6-12 characters
- `crest`: 2-4 animation frames of an emblem of this world. Each frame is exactly 3 lines of at most 30 characters, all of one width, and symmetrical. Only small parts change between frames, such as a flag, a flame or an eye.
- `hud`: 3-6 animation frames of a tiny strip for the status bar, each 5-8 characters and all of one width, showing something that moves in this world

For `band`, `side`, `crest` and `hud` use only ASCII and these: ─│┌┐└┘├┤┬┴┼═║╔╗╚╝╠╣╦╩╬╭╮╯╰▀▄█▌▐░▒▓■□▪▫▲△▶▼▽◀◆◇◈○●◐◑◢◣◤◥·°«»‹›. `band` and `side` can't have letters, digits, brackets or dashes. No emoji.
