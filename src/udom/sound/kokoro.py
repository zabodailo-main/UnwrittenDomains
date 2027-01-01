"""The AI voices of Kokoro, which run on this computer, and how they get here.

Kokoro needs libraries that the game does without, so it lives in a folder of its own with its
own Python, and ``kokoro_worker.py`` speaks for it.
"""

from __future__ import annotations

import hashlib
import json
import os
import select
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

from udom.config import GM_VOICES, SYSTEM_VOICE, data_dir
from udom.sound.deck import find_program

PACKAGE = "kokoro-onnx==0.7.0"
_PYTHONS = ((3, 13), (3, 12), (3, 11), (3, 10), (3, 14))  # The package works with these.
_FROM = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
_MODEL, _VOICES = "kokoro-v1.0.int8.onnx", "voices-v1.0.bin"
_FILES = {
    _MODEL: "6e742170d309016e5891a994e1ce1559c702a2ccd0075e67ef7157974f6406cb",
    _VOICES: "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d",
}
_SPEED = 0.95  # A storyteller takes his time.
_ANSWER_S = 40.0
_FAILURES = 2


def is_cyrillic(text: str) -> bool:
    return any("\u0400" <= c <= "\u04ff" for c in text)


class Kokoro:
    """Speaks English. ``home`` is the folder with the program and the voices."""

    def __init__(self, home: Path | None = None) -> None:
        self.home = home if home is not None else data_dir() / "kokoro"
        self.news = ""  # How the installation is going, or why it failed.
        self.installing = False
        self._process: subprocess.Popen[bytes] | None = None
        self._lock = threading.Lock()
        self._closed = False
        self._failures = 0

    @property
    def installed(self) -> bool:
        return (self.home / "ready").is_file()

    def can(self, text: str, voice: str) -> bool:
        """Whether it has this voice and knows the language of the text."""
        return (
            voice != SYSTEM_VOICE
            and voice in GM_VOICES
            and self.installed
            and self._failures < _FAILURES
            and not is_cyrillic(text)
        )

    def make(self, text: str, voice: str, path: Path) -> None:
        """Write the speech into a file. Raises ``OSError`` if that fails."""
        order = {
            "text": text,
            "voice": voice,
            "lang": "en-gb" if voice.startswith("b") else "en-us",
            "speed": _SPEED,
            "path": str(path),
        }
        try:
            process = self._started()
            assert process.stdin is not None
            process.stdin.write(json.dumps(order).encode() + b"\n")
            process.stdin.flush()
            answer = self._answer(process)
        except OSError:
            self._failures += not self._closed
            self.rest()
            raise
        if answer != b"ok":  # It may be the fault of the text, so the program stays.
            raise OSError("Kokoro could not say this")
        self._failures = 0

    def _started(self) -> subprocess.Popen[bytes]:
        with self._lock:
            if self._closed:
                raise OSError("closed")
            if self._process is None or self._process.poll() is not None:
                self._process = subprocess.Popen(
                    [
                        str(self.home / "venv" / "bin" / "python"),
                        "-I",  # Without it, modules beside the worker would hide real ones.
                        str(Path(__file__).with_name("kokoro_worker.py")),
                        str(self.home / _MODEL),
                        str(self.home / _VOICES),
                    ],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,  # Ctrl+C in the terminal is meant for the game.
                )
            return self._process

    def _answer(self, process: subprocess.Popen[bytes]) -> bytes:
        assert process.stdout is not None
        line, end = b"", time.monotonic() + _ANSWER_S
        while not line.endswith(b"\n"):
            if not select.select([process.stdout], [], [], max(0.0, end - time.monotonic()))[0]:
                raise OSError("Kokoro takes too long")
            part = os.read(process.stdout.fileno(), 100)
            if not part:
                raise OSError("Kokoro has ended")
            line += part
        return line.strip()

    def rest(self) -> None:
        """Free the memory. The next ``make`` starts the program again."""
        with self._lock:
            process, self._process = self._process, None
        if process is None:
            return
        process.kill()
        process.wait()
        for pipe in (process.stdin, process.stdout):
            try:
                if pipe is not None:
                    pipe.close()
            except OSError:
                pass

    def close(self) -> None:
        self._closed = True
        with self._lock:
            if self._process is not None:
                self._process.kill()

    def start_install(self) -> None:
        """Install in the background. ``news`` tells how it goes."""
        if self.installing or self.installed:
            return
        self.installing, self.news = True, "starting"

        def _work() -> None:
            try:
                self.install(lambda news: setattr(self, "news", news))
                self.news = ""
            except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
                self.news = str(exc) or "The installation failed."
            finally:
                self.installing = False

        threading.Thread(target=_work, name="udom-kokoro", daemon=True).start()

    def install(self, tell: Callable[[str], None] = lambda _news: None) -> None:
        """Bring the program and the voices here, about 290 MB in all."""
        from udom.ai.local_setup import _download_file

        python = find_python()
        if python is None:
            raise OSError("The AI voices need Python 3.10 to 3.14 beside the game's own.")
        self.home.mkdir(parents=True, exist_ok=True)
        tell("program")
        venv = self.home / "venv"
        _run([python, "-m", "venv", "--clear", str(venv)], "Python can't make a venv.")
        _run(
            [str(venv / "bin" / "python"), "-m", "pip", "install", "-q", "--no-input", PACKAGE],
            "Its libraries could not be installed.",
        )
        for name, digest in _FILES.items():
            target = self.home / name
            if _digest(target) == digest:
                continue
            what = "model" if name == _MODEL else "voices"
            tell(what)

            def _on_chunk(done: int, total: int, _speed: float, what: str = what) -> None:
                tell(f"{what} {100 * done // total}%" if total else what)

            part = target.with_suffix(".part")
            _download_file(_FROM + name, part, on_chunk=_on_chunk)
            if _digest(part) != digest:
                part.unlink(missing_ok=True)
                raise OSError("The download is damaged. Please try again.")
            part.replace(target)
        (self.home / "ready").write_text(PACKAGE + "\n", encoding="utf-8")
        self._failures = 0


def find_python() -> str | None:
    """Return a Python that Kokoro works with."""
    if sys.version_info[:2] in _PYTHONS:
        return sys.executable
    return next((p for v in _PYTHONS if (p := find_program(f"python{v[0]}.{v[1]}"))), None)


def _run(command: list[str], problem: str) -> None:
    done = subprocess.run(
        command, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=900
    )
    if done.returncode:
        raise OSError(problem)


def _digest(path: Path) -> str:
    if not path.is_file():
        return ""
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()
