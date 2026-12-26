# Testing after a pull

Requirements: Python 3.12 or newer with `venv`, and a terminal of at least 80×25. Setup needs network access to install the dev tools. The tests need neither network nor `agy`.

## 1. Automated checks (every platform)

```sh
python3 tools/dev.py setup
python3 tools/dev.py lint
python3 tools/dev.py test
```

Expected: lint is clean and all tests pass. `tests/ui/test_terminal.py` plays the real game in a pseudo-terminal, so it needs macOS or Linux.

## 2. Manual checks on Steam Deck / Linux

The post-M10 fixes have only been run on macOS, so these checks are still open. Use separate directories to keep your own saves and settings out of the way:

```sh
export XDG_DATA_HOME=/tmp/udom-test/data XDG_CONFIG_HOME=/tmp/udom-test/config
.venv/bin/udom --deck --offline --new --seed 7
```

- [ ] The game starts in Desktop Mode (Konsole) and in Gaming Mode.
- [ ] The map and side panels fit the screen without wrapping.
- [ ] D-pad movement works with the template in [STEAM_DECK.md](STEAM_DECK.md).
- [ ] `i` opens the inventory, and `ESC` (B) closes it without a visible delay.
- [ ] `&` accepts text from the on-screen keyboard, including `é`. F1 and Shift-Tab insert nothing.
- [ ] `S` saves and exits, then `.venv/bin/udom --deck --offline --continue` resumes that run.
- [ ] Ctrl-C exits with a short message, not a Python traceback.

## 3. Live AI check (optional, uses `agy` quota)

Live world generation was not tested with these fixes. With `agy` installed and signed in:

```sh
.venv/bin/udom --new
```

- [ ] A world is generated and the game starts.
- [ ] Ctrl-C during generation exits cleanly and leaves no `agy` process running.

## Reporting a failure

Include the OS version, `python3 --version`, `echo $TERM`, the terminal size (`stty size`), and the full error output.
