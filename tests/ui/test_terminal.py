"""End-to-end tests running the real curses UI inside a pseudo-terminal."""

from __future__ import annotations

import fcntl
import json
import os
import pty
import select
import signal
import struct
import subprocess
import sys
import termios
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from tests.ui.gallery import gallery, snapshot

from udom.engine.game import GameEngine, update_fov
from udom.engine.save import load_game
from udom.rules.client import InProcessRules
from udom.ui.screen import TILE_CURSOR, BufferScreen

NEW_GAME = ("--offline", "--new", "--seed", "7")


class Terminal:
    """A ``udom`` process attached to a pseudo-terminal (default 120x30 minimum)."""

    def __init__(
        self,
        args: tuple[str, ...],
        env: dict[str, str],
        *,
        rows: int = 30,
        cols: int = 120,
    ) -> None:
        self.fd, child_fd = pty.openpty()
        fcntl.ioctl(child_fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "udom", *args],
            stdin=child_fd,
            stdout=child_fd,
            stderr=child_fd,
            env=env,
            start_new_session=True,
        )
        os.close(child_fd)
        self.sgr_mouse = False

    def expect(self, text: str, timeout: float = 15.0) -> float:
        """Read until ``text`` is drawn and return the seconds it took."""
        start = time.monotonic()
        self.seen = seen = b""
        while time.monotonic() - start < timeout:
            if select.select([self.fd], [], [], 0.05)[0]:
                try:
                    chunk = os.read(self.fd, 65536)
                except OSError:
                    break
                if not chunk:
                    break
                seen += chunk
                self.seen = seen
                self.sgr_mouse |= b"1006" in seen
                if text.encode() in seen:
                    return time.monotonic() - start
        raise AssertionError(f"{text!r} not drawn; got {seen[-1500:]!r}")

    def wait(self, timeout: float = 15.0) -> int:
        """Drain output until exit; macOS blocks an exiting process on unread pty output."""
        deadline = time.monotonic() + timeout
        while self.proc.poll() is None and time.monotonic() < deadline:
            if select.select([self.fd], [], [], 0.05)[0]:
                try:
                    os.read(self.fd, 65536)
                except OSError:
                    break
        return self.proc.wait(timeout=1)

    def send(self, keys: str) -> None:
        os.write(self.fd, keys.encode())

    def mouse(self, *buttons: int, at: tuple[int, int] = (10, 10)) -> None:
        """Press buttons (64/65 are the wheel) using the encoding the game asked for."""
        x, y = at
        for button in buttons:
            if self.sgr_mouse:
                self.send(f"\x1b[<{button};{x};{y}M")
                if button < 64:
                    self.send(f"\x1b[<{button};{x};{y}m")
            else:
                spot = chr(32 + x) + chr(32 + y)
                self.send(f"\x1b[M{chr(32 + button)}{spot}")
                if button < 64:
                    self.send(f"\x1b[M#{spot}")

    def start_run(self) -> None:
        self.expect("Choose your Race")
        self.send("\r")
        self.expect("Fighter")
        self.send("\r")
        self.expect("Wanderer.")  # Of the title, only changed letters are sent.
        self.send("\r")
        self.expect("Welcome")

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait()
        os.close(self.fd)


BLOCK = f"\x1b[38;5;179m{TILE_CURSOR}".encode()  # The title of the chat has green ones.
Launch = Callable[..., Terminal]


@pytest.fixture
def launch(tmp_path: Path) -> Iterator[Launch]:
    terminals: list[Terminal] = []
    config = tmp_path / "config" / "udom" / "settings.json"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(json.dumps({"sound": {"enabled": False, "music_on": False}}))

    def _launch(*args: str, rows: int = 30, cols: int = 120, **env: str) -> Terminal:
        base = {k: v for k, v in os.environ.items() if k != "ESCDELAY"}
        base |= {
            "TERM": "xterm-256color",
            "LC_ALL": "en_US.UTF-8" if sys.platform == "darwin" else "C.UTF-8",
            "XDG_DATA_HOME": str(tmp_path / "data"),
            "XDG_CONFIG_HOME": str(tmp_path / "config"),
        }
        terminals.append(Terminal(args, base | env, rows=rows, cols=cols))
        return terminals[-1]

    yield _launch
    for terminal in terminals:
        terminal.close()


def test_new_run_saves_and_continues(launch: Launch, tmp_path: Path) -> None:
    term = launch(*NEW_GAME)
    term.start_run()
    term.send(".S")
    assert term.wait() == 0
    run_file = tmp_path / "data" / "udom" / "saves" / "run_7" / "run.json"
    assert json.loads(run_file.read_text(encoding="utf-8"))["turn"] == 1

    term = launch("--offline", "--continue", "--deck")
    term.expect("Welcome")
    term.send("Qy")
    assert term.wait() == 0


def test_quitting_before_the_game_begins_leaves_no_save(launch: Launch, tmp_path: Path) -> None:
    term = launch(*NEW_GAME)
    term.expect("Choose your Race")
    term.send("Q")
    term.expect("Your new hero will be lost")
    term.send("y")
    assert term.wait() == 0
    assert not list((tmp_path / "data").rglob("run.json"))


def test_escape_closes_overlay_without_lag(launch: Launch) -> None:
    term = launch(*NEW_GAME)
    term.start_run()
    term.send("b")
    term.expect("Inventory")
    term.send("\x1b")
    assert term.expect("Welcome") < 0.6


def test_text_prompt_accepts_unicode_and_ignores_function_keys(launch: Launch) -> None:
    term = launch(*NEW_GAME)
    term.start_run()
    term.send("&")
    term.expect("Describe your action")
    term.send("\x1bOP\x1b[Zé")
    term.expect("é")
    before = term.seen.decode(errors="ignore").split("é")[0]  # A read can split a glyph.
    # Function keys (KEY_F1=265 -> 'ĉ', KEY_BTAB=353 -> 'š') and raw CSI/SS3
    # sequences must not leak, while Unicode frame glyphs from Fallout themes may.
    assert not any(ch.isalpha() and not ch.isascii() for ch in before)
    assert "OP" not in before and "[Z" not in before


def test_ctrl_c_exits_without_traceback(launch: Launch) -> None:
    term = launch(*NEW_GAME)
    term.start_run()
    os.killpg(term.proc.pid, signal.SIGINT)
    term.expect("udom: interrupted")
    assert term.wait() == 130


def test_unknown_terminal_type_is_explained(launch: Launch) -> None:
    term = launch(*NEW_GAME, TERM="no-such-terminal")
    term.expect("cannot use terminal type 'no-such-terminal'")
    assert term.wait() == 1


def test_damaged_save_is_explained(launch: Launch, tmp_path: Path) -> None:
    run_dir = tmp_path / "data" / "udom" / "saves" / "run_1"
    run_dir.mkdir(parents=True)
    (run_dir / "run.json").write_text('{"run_id": "run_1", "alive": true}', encoding="utf-8")
    (run_dir / "state.json").write_text("{", encoding="utf-8")
    term = launch("--offline")
    term.expect("udom: cannot load the save")
    assert term.wait() == 1


def test_damaged_config_falls_back_to_defaults(launch: Launch, tmp_path: Path) -> None:
    config = tmp_path / "config" / "udom"
    (config / "keymap.json").write_text("{", encoding="utf-8")
    silent = json.loads((config / "settings.json").read_text(encoding="utf-8"))
    damaged = json.dumps(silent | {"mists_timeout_s": "soon"})
    (config / "settings.json").write_text(damaged, encoding="utf-8")
    launch(*NEW_GAME).start_run()


def test_pinned_chat_focus_and_pgup_scroll_in_pty(launch: Launch) -> None:
    term = launch(*NEW_GAME)
    term.start_run()
    # The GM chat stands at the side by default at >= 120x30.
    term.expect("MAP FOCUS]")
    term.send("/")
    term.expect("> _")
    term.send("/help\r")
    term.expect("deletes")
    term.send("\x1b[5~")
    term.expect("[+")
    term.send("\x1b[6~")
    term.expect("deletes")  # hidden while scrolled up
    term.send("\t")
    term.expect("MAP FOCUS]")
    # '\' folds it below the map, and back.
    term.send("\\")
    term.expect("XP:0/30")
    term.send("\\")
    term.expect("MAP FOCUS]")
    term.send("Qy")
    assert term.wait() == 0


def test_mouse_scroll_never_moves_player_and_scrolls_chat(
    launch: Launch, tmp_path: Path
) -> None:
    term = launch(*NEW_GAME)
    term.start_run()
    # The wheel on the map must never move the player or consume a turn.
    term.mouse(64, 64, 65, 65)
    term.send("/")
    term.expect("> _")
    term.send("/help\r")
    term.expect("deletes")
    term.mouse(64)
    term.expect("[+")
    term.mouse(65)
    term.expect("deletes")  # bottom line hidden while scrolled up
    term.send("\x1b")
    term.expect("MAP FOCUS]")
    term.send("S")
    assert term.wait() == 0
    run_file = tmp_path / "data" / "udom" / "saves" / "run_7" / "run.json"
    assert json.loads(run_file.read_text(encoding="utf-8"))["turn"] == 0


def test_gm_chat_history_and_readline_controls_in_pty(launch: Launch) -> None:
    term = launch(*NEW_GAME)
    term.start_run()
    term.send("/")
    term.expect("> _")
    # Type, Ctrl+W delete last word, replace, submit.
    term.send("look around foo\x17bar\r")
    term.expect("look around bar")
    # Up arrow recalls previous message; Left/Alt+B edit mid-line, Ctrl+E end, submit.
    term.send("\x1b[A")
    term.expect("look around bar_")
    term.send("\x1b[D\x1b[D\x1b[D")  # cursor at 'b'
    term.send("\x1bb")  # back to 'around'
    term.send("slowly \x05!\r")
    term.expect("look slowly around bar!")
    # Up recalls second entry; second Up recalls first; Down returns to second.
    # Curses diffs unchanged prefix cells ("look "), so assert the redrawn suffix on transitions.
    term.send("\x1b[A")
    term.expect("look slowly around bar!_")
    term.send("\x1b[A")
    term.expect("around bar_")
    term.send("\x1b[B")
    term.expect("slowly around bar!_")
    # Clear draft with ESC, return to map focus with second ESC.
    term.send("\x1b\x1b")
    term.expect("MAP FOCUS]")
    term.send("Qy")
    assert term.wait() == 0


def test_small_terminal_rejected_before_launch_with_helpful_error(launch: Launch) -> None:
    from udom.ui.terminal_check import format_terminal_too_small_error

    term = launch(*NEW_GAME, rows=24, cols=80)
    term.expect("120x30")
    out = term.seen.decode(errors="replace")
    assert "80x24" in out
    assert "+40 cols" in out and "+6 rows" in out
    assert "70x30" in out and "48x30" in out
    assert term.wait() == 2

    mac_msg = format_terminal_too_small_error(80, 24, platform="darwin")
    assert "macOS" in mac_msg
    assert "Control+Command+F" in mac_msg
    assert "Command+-" in mac_msg
    assert "Terminal.app" in mac_msg


def test_click_on_a_row_chooses_it(launch: Launch) -> None:
    term = launch(*NEW_GAME)
    term.expect("Choose your Race")
    rows = snapshot(gallery()["race choice"], 120, 30)
    y = next(y for y, row in enumerate(rows) if "b) Dwarf" in row)
    term.mouse(0, at=(rows[y].index("Dwarf") + 1, y + 1))
    term.expect("Fighter")


@pytest.mark.parametrize(("held", "sgr"), [(0.0, False), (0.1, False), (0.1, True)])
def test_click_on_the_floor_walks_there(
    launch: Launch, tmp_path: Path, held: float, sgr: bool
) -> None:
    term = launch(*NEW_GAME)
    term.start_run()
    term.send("S")
    assert term.wait() == 0
    run = tmp_path / "data" / "udom" / "saves" / "run_7"
    state, rules, screen = load_game(run), InProcessRules(), BufferScreen(120, 30)
    engine = GameEngine(state, rules, screen, settings={})
    update_fov(state, rules.define())
    engine.render()
    area, (_, hero_x, hero_y) = screen.clicks.map, state.player().pos
    goal_x, goal_y = max(  # A dark tile would only lead to the nearest known one.
        (
            tile
            for tile in state.current_level().visible
            if [c.kind for c in engine._choices_at(tile)] == ["go"]
        ),
        key=lambda tile: (abs(tile[0] - hero_x) + abs(tile[1] - hero_y), tile),
    )

    term = launch("--offline", "--continue")
    term.expect("FOCUS")
    column, row = area.left + goal_x - area.cam_x, area.top + goal_y - area.cam_y
    at = f"{chr(33 + column)}{chr(33 + row)}"
    down, up = f"\x1b[M {at}", f"\x1b[M#{at}"
    if sgr:
        down, up = (f"\x1b[<0;{column + 1};{row + 1}{end}" for end in "Mm")
        up += "\x1b[<35;9;9M\x1b[<35;12;9M"  # Moving on doesn't stop him.
    term.send(down + up * (not held))
    if held:  # The button goes up while the hero is on his way.
        time.sleep(held)
        term.send(up)
    deadline = time.monotonic() + 4  # A key during the walk would only stop it.
    while time.monotonic() < deadline:
        if select.select([term.fd], [], [], 0.05)[0]:
            os.read(term.fd, 65536)
    term.send("S")
    assert term.wait() == 0
    assert load_game(run).player().pos[1:] == (goal_x, goal_y)


def test_block_follows_the_mouse_over_the_map(launch: Launch) -> None:
    term = launch(*NEW_GAME)
    term.start_run()
    term.expect("FOCUS")

    def drawn(keys: str, seconds: float = 0.5) -> bytes:
        term.send(keys)
        seen, end = b"", time.monotonic() + seconds
        while time.monotonic() < end:
            if select.select([term.fd], [], [], 0.05)[0]:
                seen += os.read(term.fd, 65536)
        return seen

    drawn("")
    fast = "".join(f"\x1b[<35;{x};6M" for x in range(5, 21))
    shown = drawn(fast)
    assert BLOCK in shown and b"Look (" in shown and b"\x1b]22;crosshair" in shown
    assert BLOCK not in drawn("")  # It stays. Painting it again and again would flicker.
    away = drawn("\x1b[<35;110;6M")  # Over the chat, and the keys are back.
    assert b"act" in away and b"\x1b]22;\x1b" in away
    assert BLOCK not in drawn("")
    assert BLOCK in drawn("\x1b[<35;12;7M")
    term.mouse(0, at=(42, 30))  # The bag's hint, under the look line.
    term.expect("Inventory")
    term.send("\x1b")
    term.expect("FOCUS")
    term.send("S")
    assert term.wait() == 0
