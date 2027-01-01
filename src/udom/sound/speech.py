"""The voice of the Game Master: reads answers and stories aloud.

Speech is made one sentence at a time, and the next one while the last is heard. So it starts
soon, however long the text is. All of this happens in a thread of its own.
"""

from __future__ import annotations

import array
import re
import subprocess
import tempfile
import threading
import time
import wave
from collections.abc import Callable, Mapping
from functools import partial
from pathlib import Path
from typing import Any, Protocol

from udom.config import GM_VOICES, SOUND_DEFAULTS, SYSTEM_VOICE
from udom.sound.deck import find_program
from udom.sound.kokoro import Kokoro, is_cyrillic

SAMPLE = "The gate groans shut behind you. Somewhere below, a slow bell answers your footsteps."
_DUCKED = 0.35  # How much of the music is left while the GM speaks.
_DUCK_S = 0.5
_REST_S = 180.0  # After so much silence, the AI voice gives its memory back.
_LONGEST = 260  # A longer sentence is cut at a comma.
_TICK_S = 0.03

_NUMBERS = re.compile(r"\s*(?:\[[^\]]*\]|\([^()]*\d[^()]*\)|\(library\))")
_MARKUP = re.compile(r"[*_`#|~]+|^\s*[-•]\s+", re.MULTILINE)
_END = re.compile(r"(?<=[.!?…])[\"'”’)]*\s+")
_PAUSE = re.compile(r"(?<=[,;:])\s+")
_FIGURE = re.compile(r"[-+]?\d+(?:\.\d+)?%?")


class Stage(Protocol):
    """What the voice needs from the sound board."""

    def loudness(self, group: str) -> float: ...
    def play_file(self, group: str, write: Callable[[Path, float], None]) -> None: ...
    def hush(self, group: str = "") -> None: ...
    def sounds(self, group: str) -> bool: ...
    def follow_duck(self) -> None: ...


def spoken(text: str) -> list[str]:
    """Return the sentences of a message as they are read: without markup and figures."""
    text = _MARKUP.sub("", _NUMBERS.sub("", text))
    text = re.sub(r"([^.!?…:;,\s])[ \t]*\n+", r"\1. ", text)
    text = re.sub(r"\s*[—–]\s*", ", ", text)
    out = []
    for sentence in _END.split(" ".join(text.split())):
        if "->" in sentence or len(_FIGURE.findall(sentence)) > 3:
            continue  # A list of values is for the eyes.
        while len(sentence) > _LONGEST:
            cuts = [m.end() for m in _PAUSE.finditer(sentence, 0, _LONGEST)]
            at = cuts[-1] if cuts else sentence.rfind(" ", 0, _LONGEST) + 1 or _LONGEST
            out.append(sentence[:at].strip())
            sentence = sentence[at:]
        if any(c.isalpha() for c in sentence):
            out.append(sentence.strip())
    return out


class SystemVoice:
    """The speech program of this computer: ``say`` of macOS, or eSpeak on Linux."""

    def __init__(self, program: str) -> None:
        self._program = program
        self._is_say = Path(program).name == "say"
        self._names: list[str] | None = None

    def make(self, text: str, path: Path) -> None:
        """Write the speech into a file. The text goes through the input, never as an option."""
        language = "ru" if is_cyrillic(text) else "en"
        if self._is_say:
            command = [self._program, "-f", "-", "-o", str(path), "--data-format=LEI16@24000"]
            wanted = "Milena" if language == "ru" else "Daniel"
            if wanted in self._installed():
                command += ["-v", wanted]
        else:
            voice = "ru" if language == "ru" else "en-gb"
            command = [self._program, "--stdin", "-v", voice, "-s", "150", "-w", str(path)]
        subprocess.run(
            command,
            input=text.encode(),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=40,
            check=True,
        )

    def _installed(self) -> list[str]:
        if self._names is None:
            done = subprocess.run(
                [self._program, "-v", "?"], capture_output=True, text=True, timeout=10
            )
            self._names = [line.split(" ")[0] for line in done.stdout.splitlines()]
        return self._names


def system_voice() -> SystemVoice | None:
    """Return the speech program of this computer, if it has one."""
    program = next((p for n in ("say", "espeak-ng", "espeak") if (p := find_program(n))), None)
    return SystemVoice(program) if program else None


class Speech:
    """Reads aloud what it is given. Something new takes the place of what is being read."""

    def __init__(
        self,
        stage: Stage,
        config: Callable[[], Mapping[str, Any]],
        kokoro: Kokoro | None = None,
        system: SystemVoice | None = None,
    ) -> None:
        self._stage = stage
        self._config = config
        self.kokoro = kokoro
        self._system = system
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._closed = False
        self._serial = 0  # Changes when what is being read is no longer wanted.
        self._next: list[str] = []
        self.duck = 1.0  # By how much the music is turned down.

    @property
    def voice(self) -> str:
        return str(self._config().get("gm_voice", SOUND_DEFAULTS["gm_voice"]))

    @property
    def available(self) -> bool:
        """Whether this computer can speak."""
        return self._system is not None or (self.kokoro is not None and self.kokoro.installed)

    @property
    def lacks_ai(self) -> bool:
        """Whether the chosen voice is one that still has to be installed."""
        return (
            self.voice != SYSTEM_VOICE and self.kokoro is not None and not self.kokoro.installed
        )

    def label(self) -> str:
        """Return the voice that is heard, and how the installation goes."""
        name = GM_VOICES[self.voice]
        if self.kokoro is not None and self.kokoro.installing:
            return f"{name} (installing: {self.kokoro.news})"
        if self.lacks_ai:
            return f"{name} (not installed)"
        return name

    def _wanted(self) -> bool:
        return bool(self._config().get("narrator")) and self._stage.loudness("speech") > 0

    def say(self, text: str) -> None:
        """Read a text aloud, from any thread. Does nothing if the voice is off."""
        if self._closed or not self.available or not self._wanted():
            return
        words = spoken(text)
        if not words:
            return
        with self._lock:
            self._serial += 1
            self._next = words
            self._stage.hush("speech")
        self._wake.set()

    def stop(self) -> None:
        """Fall silent."""
        with self._lock:
            self._serial += 1
            self._next = []
            self._stage.hush("speech")

    def settle(self) -> None:
        """Follow a change of the settings."""
        if not self._wanted():
            self.stop()
        self._wake.set()  # The thread ends the AI voice if it has no more work.

    def close(self) -> None:
        """End the thread that runs ``play``."""
        self._closed = True
        self.stop()
        self._wake.set()
        if self.kokoro is not None:
            self.kokoro.close()

    def play(self) -> None:
        """Speak until closed. This is the work of a thread."""
        with tempfile.TemporaryDirectory(prefix="udom-voice-") as folder:
            while not self._closed:
                if not self._wake.wait(_REST_S):
                    if self.kokoro is not None:
                        self.kokoro.rest()
                    self._wake.wait()
                self._wake.clear()
                with self._lock:
                    serial, words, self._next = self._serial, self._next, []
                try:
                    self._read(serial, words, Path(folder) / "speech.wav")
                except (OSError, EOFError, wave.Error, subprocess.SubprocessError):
                    pass  # The text stands in the chat anyway.
                if not self._next:
                    self._turn_music(1.0)
                if self.kokoro is not None and not (self._wanted() and self.voice != SYSTEM_VOICE):
                    self.kokoro.rest()

    def _read(self, serial: int, words: list[str], path: Path) -> None:
        for sentence in words:
            if serial != self._serial:
                return
            self._make(sentence, path)
            self._wait(serial)
            with self._lock:
                if serial != self._serial:
                    return
                self._stage.play_file("speech", partial(_copy, path))
            self._turn_music(_DUCKED)
        self._wait(serial)

    def _wait(self, serial: int) -> None:
        while serial == self._serial and self._stage.sounds("speech"):
            time.sleep(_TICK_S)

    def _make(self, sentence: str, path: Path) -> None:
        voice = self.voice
        if self.kokoro is not None and self.kokoro.can(sentence, voice):
            try:
                self.kokoro.make(sentence, voice, path)
                return
            except OSError:
                if self._closed:
                    raise
        if self._system is None:
            raise OSError("no voice")
        self._system.make(sentence, path)

    def _turn_music(self, goal: float) -> None:
        """Turn the music down or up, without a jump."""
        step = (1 - _DUCKED) * _TICK_S / _DUCK_S
        while self.duck != goal and not self._closed:
            low, high = self.duck - step, self.duck + step
            self.duck = max(goal, low) if goal < self.duck else min(goal, high)
            self._stage.follow_duck()
            time.sleep(_TICK_S)


def _copy(source: Path, path: Path, gain: float) -> None:
    """Write a file again, as loud as the settings say."""
    with wave.open(str(source)) as f:
        shape, samples = f.getparams(), array.array("h", f.readframes(f.getnframes()))
    louder = array.array("h", [int(max(-32767, min(32767, v * gain))) for v in samples])
    with wave.open(str(path), "wb") as out:
        out.setnchannels(shape.nchannels)
        out.setsampwidth(2)
        out.setframerate(shape.framerate)
        out.writeframes(louder.tobytes())
