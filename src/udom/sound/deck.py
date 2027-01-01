"""Stream single tracks from YouTube with mpv and yt-dlp, and search for them.

The way to drive mpv comes from the project ytm-term. Here the game owns each player: mpv hears
it through a private socket and ends by itself when the game is gone, even after a crash. Players
that the user has started are never touched.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import socket
import subprocess
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol

State = Literal["empty", "loading", "ready", "ended", "failed"]

_BIN_DIRS = (
    Path.home() / ".local/bin",
    Path("/home/linuxbrew/.linuxbrew/bin"),
    Path("/opt/homebrew/bin"),
    Path("/usr/local/bin"),
    Path("/usr/bin"),
)
_LOAD_S = 45.0  # A track that takes longer to load counts as failed.
_SEARCH_S = 30.0
_MOST_MIX_S = 15 * 60  # Longer finds are whole albums or shows, not tracks.
_FEW = 3  # With fewer tracks than this, the longer finds are taken too.
_TITLE = 80


@dataclass(frozen=True, slots=True)
class Track:
    """A video on YouTube."""

    video: str
    name: str

    @property
    def piece(self) -> dict[str, str]:
        """What the library of sounds needs to count deletions."""
        return {"video": self.video, "name": self.name}


def clean_track(video: Any, name: Any) -> Track | None:
    """Return a track, or ``None`` if the id can't be one."""
    if not re.fullmatch(r"[\w-]{11}", str(video), re.ASCII):
        return None
    title = " ".join("".join(c if c.isprintable() else " " for c in str(name)).split())
    return Track(str(video), title[:_TITLE].strip() or "Untitled")


class Deck(Protocol):
    """Holds one track, which can wait until it is needed."""

    track: Track | None

    @property
    def state(self) -> State: ...
    @property
    def position(self) -> float: ...
    @property
    def left(self) -> float: ...
    def load(self, track: Track, start: float = 0.0) -> None: ...
    def play(self, volume: float) -> None: ...
    def pause(self) -> None: ...
    def stop(self) -> None: ...
    def close(self) -> None: ...


@dataclass(frozen=True, slots=True)
class Streamer:
    """What is needed to play from YouTube."""

    deck: Callable[[Callable[[], None]], Deck]  # Gets what to call when something has changed.
    search: Callable[[str, int], list[Track]]


def find_program(name: str) -> str | None:
    """Return the path of a program, also if the folder is missing in ``PATH``."""
    places = os.pathsep.join(map(str, _BIN_DIRS))
    return shutil.which(name) or shutil.which(name, path=places)


def system_streamer() -> Streamer | None:
    """Return a way to stream with the programs of this computer, if it has them."""
    mpv, ytdlp = find_program("mpv"), find_program("yt-dlp")
    if mpv is None or ytdlp is None:
        return None
    return Streamer(
        lambda wake: MpvDeck(mpv, ytdlp, wake), lambda words, most: search(ytdlp, words, most)
    )


def search(ytdlp: str, words: str, most: int) -> list[Track]:
    """Find up to ``most`` tracks. Raises ``OSError`` if the search itself doesn't work."""
    query = " ".join(words.split())
    # For a mix, more are asked for, since most long ones are left out.
    count = 1 if most <= 1 else most * 2
    try:
        done = subprocess.run(
            [
                *(ytdlp, "--flat-playlist", "--no-warnings"),
                *("--print", "%(id)s\t%(duration)s\t%(title)s", "--", f"ytsearch{count}:{query}"),
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=_SEARCH_S,
        )
    except subprocess.SubprocessError as exc:
        raise OSError(str(exc)) from exc
    if done.returncode and not done.stdout.strip():
        raise OSError("yt-dlp failed")
    return read_finds(done.stdout, most)


def read_finds(text: str, most: int) -> list[Track]:
    """Return the tracks in the answer of yt-dlp.

    For some styles, such as ambient, there are only mixes of an hour or more.
    """
    out: list[Track] = []
    long: list[Track] = []
    for line in text.splitlines():
        video, _, rest = line.partition("\t")
        length, _, title = rest.partition("\t")
        track = clean_track(video, title)
        if track is None or track in out or track in long:
            continue
        if most <= 1:
            out.append(track)
        elif re.match(r"\d", length):  # Live shows have no length.
            (long if float(length) > _MOST_MIX_S else out).append(track)
    return (out if len(out) >= _FEW else out + long)[:most]


class MpvDeck:
    """A deck that is a silent mpv of its own, started with the first track."""

    def __init__(self, mpv: str, ytdlp: str, wake: Callable[[], None]) -> None:
        self.track: Track | None = None
        self._command = [
            *(mpv, "--no-config", "--no-video", "--no-terminal", "--idle=yes", "--pause=yes"),
            *("--input-media-keys=no", "--audio-client-name=udom", "--ytdl=yes"),
            *("--ytdl-format=bestaudio/best", f"--script-opts=ytdl_hook-ytdl_path={ytdlp}"),
        ]
        self._wake = wake
        self._lock = threading.RLock()
        self._process: subprocess.Popen[bytes] | None = None
        self._line: socket.socket | None = None
        self._state: State = "empty"
        self._load = 0  # Counts the tracks, so that news of an earlier one can be told apart.
        self._entry: int | None = None  # What mpv calls the current one.
        self._loading_since = 0.0
        self._from = 0.0  # The position when it was last started or paused.
        self._since: float | None = None  # When it was started, if it runs.
        self._volume = -1.0
        self._length = math.inf

    @property
    def state(self) -> State:
        """Where the track stands."""
        with self._lock:
            if self._state == "loading" and time.monotonic() - self._loading_since > _LOAD_S:
                self._state = "failed"
            return self._state

    @property
    def position(self) -> float:
        """The seconds of the track that were played."""
        since = self._since
        return self._from + (time.monotonic() - since if since is not None else 0.0)

    @property
    def left(self) -> float:
        """The seconds until the end of the track, endless while nobody knows."""
        return self._length - self.position

    def load(self, track: Track, start: float = 0.0) -> None:
        """Get a track ready to play from a position. What was played before ends."""
        with self._lock:
            self.track, self._state, self._entry = track, "loading", None
            self._from, self._since, self._loading_since = start, None, time.monotonic()
            self._length = math.inf
            self._load += 1
            if not self._open():
                self._state = "failed"
                return
            self._send("set_property", "pause", True)
            self._send("set_property", "start", f"{start:.1f}" if start > 0 else "none")
            url = f"https://www.youtube.com/watch?v={track.video}"
            self._send("loadfile", url, "replace", number=self._load)

    def play(self, volume: float) -> None:
        """Let a track that is ready be heard, with a volume from 0 to 100."""
        with self._lock:
            if self._state != "ready":
                return
            if abs(volume - self._volume) > 0.05:
                self._volume = volume
                self._send("set_property", "volume", round(volume, 1))
            if self._since is None:
                self._since = time.monotonic()
                self._send("set_property", "pause", False)

    def pause(self) -> None:
        """Hold the track where it is."""
        with self._lock:
            if self._since is not None:
                self._from, self._since = self.position, None
                self._send("set_property", "pause", True)

    def stop(self) -> None:
        """Put the track away."""
        with self._lock:
            if self._state != "empty":
                self.track, self._state, self._since = None, "empty", None
                self._load += 1
                self._entry = None
                self._send("stop")

    def close(self) -> None:
        """End mpv."""
        with self._lock:
            line, process, self._line, self._process = self._line, self._process, None, None
            self.track, self._state, self._since = None, "empty", None
        if line is not None:
            try:
                line.shutdown(socket.SHUT_RDWR)  # This ends mpv, and wakes the listener.
            except OSError:
                pass
            line.close()
        if process is not None:
            try:
                process.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()

    def _open(self) -> bool:
        if self._line is not None:
            return True
        ours, theirs = socket.socketpair()
        try:
            self._process = subprocess.Popen(
                [*self._command, f"--input-ipc-client=fd://{theirs.fileno()}"],
                pass_fds=[theirs.fileno()],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,  # Ctrl+C in the terminal is for the game.
            )
        except OSError:
            ours.close()
            return False
        finally:
            theirs.close()
        self._line, self._volume = ours, -1.0
        threading.Thread(
            target=self._listen, args=(ours, self._process), name="udom-deck", daemon=True
        ).start()
        self._send("observe_property", 1, "duration")
        return True

    def _send(self, *command: Any, number: int = 0) -> None:
        if self._line is not None:
            text = json.dumps({"command": command, "request_id": number}) + "\n"
            try:
                self._line.sendall(text.encode())
            except OSError:
                pass  # The listener notices it too.

    def _listen(self, line: socket.socket, process: subprocess.Popen[bytes]) -> None:
        try:
            with line.makefile("r", encoding="utf-8", errors="replace") as lines:
                for text in lines:
                    try:
                        news = json.loads(text)
                    except ValueError:
                        continue
                    if isinstance(news, dict) and self._hear(news):
                        self._wake()
        except (OSError, ValueError):
            pass
        with self._lock:
            if self._line is not line:
                return
            line.close()
            self._line = self._process = None
            if self._state != "empty":
                self._state, self._since = "failed", None
        try:
            process.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        self._wake()

    def _hear(self, news: Mapping[str, Any]) -> bool:
        """Follow what mpv tells. Returns whether the state has changed."""
        with self._lock:
            before, event = self._state, news.get("event")
            if event == "property-change" and news.get("name") == "duration":
                length = news.get("data")
                self._length = float(length) if isinstance(length, (int, float)) else math.inf
            elif event is None and news.get("request_id") == self._load:
                data = news.get("data")
                self._entry = data.get("playlist_entry_id") if isinstance(data, dict) else None
                if news.get("error") != "success":
                    self._state = "failed"
            elif self._entry is None or self._state not in ("loading", "ready"):
                return False
            elif event == "file-loaded":
                self._state = "ready"
            elif event == "end-file" and news.get("playlist_entry_id") == self._entry:
                if news.get("reason") in ("eof", "error"):
                    self._state = "ended" if news["reason"] == "eof" else "failed"
                    self._since = None
            return self._state != before
