# Steam Deck & Controller Guide

Unwritten Domains runs cleanly on Steam Deck in **Desktop Mode** or **Gaming Mode** (via a terminal launcher or nested Konsole/foot session at `80×25` or larger).

## Quick Launch
```sh
.venv/bin/udom --deck --offline   # offline stock ruleset with Steam Deck keymap preset
.venv/bin/udom --deck             # live AI Genesis + Steam Deck keymap preset (requires agy)
```

## Recommended Steam Input Template
Create a **Keyboard & Mouse** layout for your non-Steam shortcut:

| Steam Deck Control | Key Binding | Game Action |
|---|---|---|
| D-pad / Left Stick | Arrow keys (`UP`/`DOWN`/`LEFT`/`RIGHT`) | Move / bump-attack / open door |
| Left Stick diagonals / Right Trackpad | Numpad `7`/`9`/`1`/`3` (optional) | Diagonal movement |
| **A** | `ENTER` (secondary `,` on tap) | Confirm / pick up item |
| **B** | `ESC` | Cancel / close overlay |
| **X** | `m` | Open Radial Quick-Menu |
| **Y** | `&` (+ Steam virtual keyboard `STEAM + X`) | Free-text GM action |
| **LB** / **RB** | `<` / `>` | Ascend / Descend stairs or enter location |
| **L4** / **R4** | `C` / `K` | Chronicle / Codex |
| **L5** / **R5** | `L` / `M` | Hall of Legends / Message Log history |
| **Menu (Start)** | `=` | Settings & AI Budget dashboard |
| **View (Select)** | `?` | Help overlay |

## Known Limits
- Picking an item, ability, race or class needs a letter key, so open the virtual keyboard (`STEAM + X`) or bind spare buttons to `a`–`d`.
- `--deck` uses its own preset and ignores a custom `keymap.json`.

## Tips for Small Screens
- Set terminal font size so the window reports at least **80 columns × 25 rows** (Konsole ~12–13 pt on the Deck's 1280×800 display fits comfortably).
- Open Settings (`=`) to toggle **high-contrast** or **monochrome** themes and **ASCII / Unicode** terrain glyphs.
- Press `STEAM + X` whenever entering free-text GM actions, dialogue, or prayers.
