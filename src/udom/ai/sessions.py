"""Move the ``agy`` sessions made by the game out of the user's own session list.

Every ``agy -p`` call leaves a saved session behind. After a call, its transcript and pictures
are copied to ``agy_sessions/`` in the run's folder, and the session is then deleted with
``agy conversations clean``. Only sessions from the game's own calls are touched, and nothing is
deleted before its transcript is saved.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Callable, Iterable
from pathlib import Path

SESSIONS_DIR = "agy_sessions"
_INDEX = "index.json"
_IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png", ".webp")
_CONVERSATION_ID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_CLEAN_TIMEOUT_S = 15.0


def agy_home() -> Path:
    """Return the folder where ``agy`` keeps its data."""
    return Path.home() / ".gemini" / "antigravity-cli"


class SessionArchive:
    """Files the game's sessions under ``root``. Failures never reach the game.

    ``index.json`` in ``root`` lists the calls still running and the sessions still in ``agy``,
    so that work cut short by a crash is finished the next time the run is played.
    """

    def __init__(
        self,
        root: Path,
        *,
        agy_bin: str = "agy",
        home: Path | None = None,
        runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    ) -> None:
        self.root = Path(root)
        self._agy_bin = agy_bin
        self._home = home or agy_home()
        self._runner = runner
        self._lock = threading.RLock()

    def begin(self, cwd: str, kind: str) -> None:
        """Note a call before it starts. Its own temporary folder ``cwd`` identifies it."""
        with self._lock:
            running, waiting = self._load()
            running[os.path.realpath(cwd)] = kind
            self._store(running, waiting)

    def finish(self, cwd: str, conversation_id: str | None, *, keep: bool = False) -> None:
        """File the session of a finished call, or note it for later if it will be continued."""
        cwd = os.path.realpath(cwd)
        with self._lock:
            running, waiting = self._load()
            kind = running.pop(cwd, "call")
            # A call that was stopped never reports its id, but agy remembers it by folder.
            cid = conversation_id or self._last_conversations().get(cwd)
            if cid and _CONVERSATION_ID.fullmatch(cid):
                waiting[cid] = kind
            else:
                cid = None
            self._store(running, waiting)
        if cid and not keep:
            self._file([cid])

    def close(self, keep: Iterable[str | None] = (), *, wait_s: float = 3.0) -> None:
        """File everything still waiting, except the sessions in ``keep``."""
        deadline = time.monotonic() + wait_s
        while self._load()[0] and time.monotonic() < deadline:
            time.sleep(0.05)
        for cwd in self._load()[0]:
            self.finish(cwd, None, keep=True)
        kept = set(keep)
        self._file([cid for cid in self._load()[1] if cid not in kept])

    def _file(self, ids: list[str]) -> None:
        for cid in ids:
            kind = self._load()[1].get(cid, "call")
            if self._move(cid, kind):
                with self._lock:
                    running, waiting = self._load()
                    waiting.pop(cid, None)
                    self._store(running, waiting)

    def _move(self, cid: str, kind: str) -> bool:
        folder = self._home / "brain" / cid
        try:
            if folder.is_symlink():
                return False
            if folder.is_dir() and not self._copy(folder, cid, kind):
                return False
            proc = self._runner(
                [self._agy_bin, "conversations", "clean", "--yes", cid],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=_CLEAN_TIMEOUT_S,
            )
            if proc.returncode != 0 and "not found" not in f"{proc.stdout}{proc.stderr}":
                return False
            # agy leaves this folder behind.
            if folder.is_dir():
                shutil.rmtree(folder)
        except (OSError, subprocess.SubprocessError):
            return False
        return True

    def _copy(self, folder: Path, cid: str, kind: str) -> bool:
        logs = folder / ".system_generated" / "logs"
        transcript = next(
            (p for n in ("transcript_full.jsonl", "transcript.jsonl") if (p := logs / n).is_file()),
            None,
        )
        if transcript is None:
            return False
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(transcript.stat().st_mtime))
        name = f"{stamp}_{re.sub(r'[^a-z0-9_]+', '_', kind.lower())}_{cid[:8]}"
        self.root.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(transcript, self.root / f"{name}.jsonl")
        pictures = sorted(
            p
            for p in folder.iterdir()
            if p.suffix.lower() in _IMAGE_SUFFIXES and p.is_file() and not p.is_symlink()
        )
        for i, picture in enumerate(pictures, 1):
            shutil.copyfile(picture, self.root / f"{name}_{i}{picture.suffix.lower()}")
        return True

    def _last_conversations(self) -> dict[str, str]:
        return _str_dict(_read_json(self._home / "cache" / "last_conversations.json"))

    def _load(self) -> tuple[dict[str, str], dict[str, str]]:
        with self._lock:
            data = _read_json(self.root / _INDEX)
        if not isinstance(data, dict):
            return {}, {}
        return _str_dict(data.get("running")), _str_dict(data.get("waiting"))

    def _store(self, running: dict[str, str], waiting: dict[str, str]) -> None:
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            tmp = self.root / f".{_INDEX}.tmp"
            tmp.write_text(json.dumps({"running": running, "waiting": waiting}), encoding="utf-8")
            os.replace(tmp, self.root / _INDEX)
        except OSError:
            pass


def _read_json(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _str_dict(value: object) -> dict[str, str]:
    if not isinstance(value, dict):
        return {}
    return {k: v for k, v in value.items() if isinstance(k, str) and isinstance(v, str)}
