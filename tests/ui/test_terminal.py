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

NEW_GAME = ("--offline", "--new", "--seed", "7")


class Terminal:
    """A ``udom`` process attached to an 80x25 pseudo-terminal."""

    def __init__(self, args: tuple[str, ...], env: dict[str, str]) -> None:
        self.fd, child_fd = pty.openpty()
        fcntl.ioctl(child_fd, termios.TIOCSWINSZ, struct.pack("HHHH", 25, 80, 0, 0))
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

    def mouse(self, *buttons: int) -> None:
        """Press buttons (64/65 are the wheel) using the encoding the game asked for."""
        for button in buttons:
            if self.sgr_mouse:
                self.send(f"\x1b[<{button};10;10M")
                if button < 64:
                    self.send(f"\x1b[<{button};10;10m")
            else:
                self.send(f"\x1b[M{chr(32 + button)}**")
                if button < 64:
                    self.send("\x1b[M#**")

    def start_run(self) -> None:
        self.expect("Choose your Race")
        self.send("\r")
        self.expect("Fighter")
        self.send("\r")
        self.expect("Welcome")

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait()
        os.close(self.fd)


Launch = Callable[..., Terminal]


@pytest.fixture
def launch(tmp_path: Path) -> Iterator[Launch]:
    terminals: list[Terminal] = []

    def _launch(*args: str, **env: str) -> Terminal:
        base = {k: v for k, v in os.environ.items() if k != "ESCDELAY"}
        base |= {
            "TERM": "xterm-256color",
            "LC_ALL": "en_US.UTF-8" if sys.platform == "darwin" else "C.UTF-8",
            "XDG_DATA_HOME": str(tmp_path / "data"),
            "XDG_CONFIG_HOME": str(tmp_path / "config"),
        }
        terminals.append(Terminal(args, base | env))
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
    term.send("Q")
    assert term.wait() == 0


def test_escape_closes_overlay_without_lag(launch: Launch) -> None:
    term = launch(*NEW_GAME)
    term.start_run()
    term.send("i")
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
    assert term.seen.decode().split("é")[0].isascii()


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
    config.mkdir(parents=True)
    (config / "keymap.json").write_text("{", encoding="utf-8")
    (config / "settings.json").write_text('{"mists_timeout_s": "soon"}', encoding="utf-8")
    launch(*NEW_GAME).start_run()


def test_vim_ctrl_w_switches_focus_between_map_and_pinned_chat(launch: Launch) -> None:
    term = launch(*NEW_GAME)
    term.start_run()
    term.send("\\")
    term.expect("MAP FOCUS]")
    term.send("\x17w")
    term.expect("> _")
    term.send("/help\r")
    term.expect("Scroll GM Chat")
    term.send("\x15")
    term.expect("[+")
    term.send("\x04")
    term.expect("Level-ups trigger")  # hidden while scrolled up
    term.send("\x17k")
    term.expect("MAP FOCUS]")
    term.send("Q")
    assert term.wait() == 0


def test_mouse_scroll_never_moves_player_and_scrolls_chat(
    launch: Launch, tmp_path: Path
) -> None:
    term = launch(*NEW_GAME)
    term.start_run()
    # Wheel up/down and clicks on the map must never move the player or consume a turn.
    term.mouse(64, 64, 65, 65, 0, 2)
    term.send("/")
    term.expect("> _")
    term.send("/help\r")
    term.expect("Scroll GM Chat")
    term.mouse(64)
    term.expect("[+")
    term.mouse(65)
    term.expect("Quit: 'Q")  # the last line, hidden while scrolled up
    term.send("\x1b")
    term.expect("Welcome")
    term.send("S")
    assert term.wait() == 0
    run_file = tmp_path / "data" / "udom" / "saves" / "run_7" / "run.json"
    assert json.loads(run_file.read_text(encoding="utf-8"))["turn"] == 0
