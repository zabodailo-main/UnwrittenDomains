"""Share Saved Universes between machines through a branch of the game's git repository.

The ``universes`` branch has no history in common with the code. ``<data_dir>/universes`` is
its working copy. Each universe lives in its own folder ``<universe_id>/`` with rules, maps,
pictures, and ``universe.json``. On conflict:
- Same ``source_run_id``: keep the newer ``saved_at`` timestamp.
- Different ``source_run_id``: keep the remote universe and re-home the local one to
  ``<universe_id>_<seed>/`` so neither machine's universe is ever lost.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import subprocess
import threading
from pathlib import Path

from udom.config import universes_dir

BRANCH = "universes"
_TIMEOUT_S = 180
_PUSH_TRIES = 3
# Git tracks only universe JSON and rules JSON files, ignoring locks/temp/merging dirs.
_EXCLUDE = (
    "*\n"
    "!*/\n"
    "!/*/*.json\n"
    "!/*/rules/\n"
    "!/*/rules/*.json\n"
    "!/*/rules/laws/\n"
    "!/*/rules/laws/*.json\n"
    "/.merging/\n"
)


class UniverseSyncError(Exception):
    pass


def _read_meta(u_dir: Path) -> dict[str, object]:
    meta_file = u_dir / "universe.json"
    if not meta_file.is_file():
        return {}
    try:
        raw = json.loads(meta_file.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


class UniverseSync:
    """Downloads shared universes, and uploads this machine's when ``share`` is set.

    ``SoundSync`` shares another folder on another branch the same way.
    """

    BRANCH = BRANCH
    WHAT = "universe"

    def __init__(
        self,
        universes_root: Path,
        url: str,
        push_url: str = "",
        *,
        share: bool = True,
    ) -> None:
        self._root = Path(universes_root)
        self._aside = self._root / ".merging"
        self._url = url
        self._push_url = push_url or url
        self.share = share
        self.status = "not synced yet"
        self._thread: threading.Thread | None = None
        self._again = False
        self._lock = threading.Lock()
        self._changed = threading.Event()

    @classmethod
    def for_this_install(cls, *, share: bool = True) -> UniverseSync | None:
        """Use the repository the game runs from, or return ``None`` if there is none."""
        root = Path(__file__).resolve().parents[3]
        if shutil.which("git") is None or not (root / ".git").exists():
            return None
        urls = []
        for extra in ((), ("--push",)):
            try:
                proc = subprocess.run(
                    ["git", "-C", str(root), "remote", "get-url", *extra, "origin"],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
            except (OSError, subprocess.SubprocessError):
                return None
            urls.append(proc.stdout.strip())
        return cls(cls._folder(), *urls, share=share) if all(urls) else None

    @staticmethod
    def _folder() -> Path:
        return universes_dir()

    @property
    def is_syncing(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        """Sync in the background. A call during a sync schedules one more pass after it."""
        with self._lock:
            if self._thread is not None:
                self._again = True
                return
            self._thread = threading.Thread(
                target=self._loop, name=f"{self.WHAT}-sync", daemon=True
            )
            self._thread.start()

    def wait(self, timeout_s: float = 2.0) -> None:
        """Wait briefly for an active background sync to finish."""
        with self._lock:
            thread = self._thread
        if thread is not None:
            thread.join(timeout=max(0.0, timeout_s))

    def take_changed(self) -> bool:
        """Return ``True`` once after a sync brought new or updated universe files."""
        changed = self._changed.is_set()
        self._changed.clear()
        return changed

    def _loop(self) -> None:
        while True:
            self.run()
            with self._lock:
                if not self._again:
                    self._thread = None
                    return
                self._again = False

    def run(self) -> None:
        """Sync once. Errors go into ``status`` and never interrupt gameplay."""
        try:
            self._root.mkdir(parents=True, exist_ok=True)
            with open(self._root / ".sync.lock", "w", encoding="utf-8") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError:
                    self.status = "another running game is syncing"
                    return
                self._run()
        except (OSError, ValueError, subprocess.SubprocessError, UniverseSyncError) as exc:
            self.status = "failed: " + re.sub(r"//[^/@\s]*@", "//", str(exc))[:200]

    def _run(self) -> None:
        self.status = "syncing"
        before = self._files()
        online = False
        for attempt in range(_PUSH_TRIES):
            online = self._download()
            if self._files() != before:
                self._changed.set()
            if not self.share:
                break
            # The merge may have moved a universe to another folder.
            self._write_exclude()
            self._git("add", "-A")
            porcelain = self._git("status", "--porcelain").strip()
            if not porcelain:
                break
            count = len(porcelain.splitlines())
            self._git("commit", "-q", "-m", f"Sync {count} {self.WHAT} file(s)")
            try:
                self._git("push", "-q", self._push_url, f"HEAD:refs/heads/{self.BRANCH}")
                online = True
                break
            except UniverseSyncError as exc:
                raced = re.search(r"fetch first|non-fast-forward|cannot lock ref", str(exc))
                if not raced or attempt == _PUSH_TRIES - 1:
                    raise UniverseSyncError(f"upload: {exc}") from exc
        self.status = "up to date" if online else "nothing has been shared yet"

    def _download(self) -> bool:
        """Fetch remote universes and merge them. ``False`` if the branch does not exist."""
        if not (self._root / ".git" / "HEAD").exists():
            self._root.mkdir(parents=True, exist_ok=True)
            self._git("init", "-q")
        self._write_exclude()
        try:
            self._git("fetch", "-q", "--depth", "1", self._url, self.BRANCH)
        except UniverseSyncError as exc:
            if "couldn't find remote ref" not in str(exc):
                raise
            self._git("symbolic-ref", "HEAD", f"refs/heads/{self.BRANCH}")
            self._git("update-ref", "-d", "HEAD")
            return False
        self._merge()
        return True

    def _write_exclude(self) -> None:
        """Hide the universes that the game saved by itself from git."""
        private = sorted(
            u_dir.name
            for u_dir in self._root.iterdir()
            if not u_dir.name.startswith(".") and _read_meta(u_dir).get("local_only")
        )
        exclude = self._root / ".git" / "info" / "exclude"
        exclude.parent.mkdir(exist_ok=True)
        exclude.write_text(_EXCLUDE + "".join(f"/{u}/\n" for u in private), encoding="utf-8")

    def _merge(self) -> None:
        # Never "reset --hard": unsynced local universes exist nowhere else.
        self._git("reset", "-q", "--mixed", "FETCH_HEAD")
        differing = self._git("diff", "--name-only", "--diff-filter=MT", "-z")
        affected_uids = sorted(
            {
                rel.split("/", 1)[0]
                for rel in filter(None, differing.split("\0"))
                if "/" in rel and not rel.startswith(".")
            }
        )
        for uid in affected_uids:
            local_dir = self._root / uid
            if local_dir.is_dir():
                aside_dir = self._aside / uid
                if aside_dir.exists():
                    shutil.rmtree(aside_dir)
                aside_dir.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(local_dir), str(aside_dir))
        self._git("checkout-index", "-q", "-a", "-f")
        self._reconcile(affected_uids)

    def _reconcile(self, affected_uids: list[str]) -> None:
        for uid in affected_uids:
            local_dir = self._aside / uid
            remote_dir = self._root / uid
            if not local_dir.is_dir():
                continue
            mine = _read_meta(local_dir)
            theirs = _read_meta(remote_dir)
            if not theirs:
                if remote_dir.exists():
                    shutil.rmtree(remote_dir)
                shutil.move(str(local_dir), str(remote_dir))
                continue
            if not mine:
                shutil.rmtree(local_dir)
                continue
            if mine.get("source_run_id") == theirs.get("source_run_id"):
                mine_ts = str(mine.get("saved_at", ""))
                theirs_ts = str(theirs.get("saved_at", ""))
                if mine_ts > theirs_ts:
                    if remote_dir.exists():
                        shutil.rmtree(remote_dir)
                    shutil.move(str(local_dir), str(remote_dir))
                else:
                    shutil.rmtree(local_dir)
                continue
            # Different runs collided on the same slug: keep both!
            seed = mine.get("seed", "local")
            new_uid = f"{uid}_{seed}"
            n = 2
            while (self._root / new_uid).exists():
                new_uid = f"{uid}_{seed}_{n}"
                n += 1
            mine["universe_id"] = new_uid
            (local_dir / "universe.json").write_text(
                json.dumps(mine, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            shutil.move(str(local_dir), str(self._root / new_uid))
        if self._aside.exists():
            shutil.rmtree(self._aside, ignore_errors=True)

    def _files(self) -> set[str]:
        return {
            str(p)
            for p in self._root.glob("*/*.json")
            if not p.parent.name.startswith(".")
        }

    def _git(self, *args: str) -> str:
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env |= {
            "LC_ALL": "C",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_SSH_COMMAND": "ssh -o BatchMode=yes -o ConnectTimeout=15",
        }
        options = (
            "user.name=Unwritten Domains",
            "user.email=udom@localhost",
            "commit.gpgsign=false",
            "core.hooksPath=/dev/null",
            "core.autocrlf=false",
            "core.symlinks=false",
            "core.quotePath=false",
        )
        proc = subprocess.run(
            [
                "git",
                f"--git-dir={self._root / '.git'}",
                f"--work-tree={self._root}",
                *(part for option in options for part in ("-c", option)),
                *args,
            ],
            cwd=self._root,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=_TIMEOUT_S,
        )
        if proc.returncode != 0:
            raise UniverseSyncError(" ".join(proc.stderr.split()) or f"git {args[0]} failed")
        return proc.stdout
