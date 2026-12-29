"""Share the picture library between machines through a branch of the game's git repository.

The ``pictures`` branch has no history in common with the code. ``<gallery>/library`` is its working
copy. Pictures are only ever added, so the one possible conflict is that two machines gave
the same name to different pictures. The local one then gets another number.
"""

from __future__ import annotations

import fcntl
import os
import re
import shutil
import subprocess
import threading
from pathlib import Path

from udom.config import data_dir
from udom.gm.picture_files import MOMENTS, NAMES_LOCK, SCENES, read_picture, renumbered
from udom.gm.picture_library import LIBRARY, PictureLibrary
from udom.ui.art import pillow_available

BRANCH = "pictures"
_TIMEOUT_S = 180
_PUSH_TRIES = 3
# Git sees only these files, whatever else is in the folder.
_EXCLUDE = f"*\n!*/\n!/*/*.webp\n!/{SCENES}/*.json\n/{MOMENTS}/\n"


class SyncError(Exception):
    pass


class PictureSync:
    """Downloads shared pictures, and uploads this machine's if ``share`` is set."""

    def __init__(self, gallery: Path, url: str, push_url: str = "", *, share: bool = False) -> None:
        self._gallery = gallery
        self._root = gallery / LIBRARY
        # Pictures whose name is taken wait here, so a crash cannot lose them.
        self._aside = gallery / ".renaming"
        self._url = url
        self._push_url = push_url or url
        self.share = share
        self.status = "not synced yet"
        self._thread: threading.Thread | None = None
        self._again = False
        self._lock = threading.Lock()
        self._changed = threading.Event()
        self.library: PictureLibrary | None = None  # With the pictures of the latest change.

    @classmethod
    def for_this_install(cls, *, share: bool) -> PictureSync | None:
        """Use the repository the game runs from, or return ``None`` if there is none."""
        root = Path(__file__).resolve().parents[3]
        if shutil.which("git") is None or not (root / ".git").exists():
            return None
        urls = []
        for extra in ((), ("--push",)):
            try:
                proc = subprocess.run(
                    ["git", "-C", str(root), "remote", "get-url", *extra, "origin"],
                    capture_output=True, text=True, timeout=10,
                )
            except (OSError, subprocess.SubprocessError):
                return None
            urls.append(proc.stdout.strip())
        return cls(data_dir() / "gallery", *urls, share=share) if all(urls) else None

    def start(self) -> None:
        """Sync in the background. A call during a sync starts another one after it."""
        # Galleries of older versions become files here, where the game cannot write them too.
        PictureLibrary(self._gallery).pictures()
        with self._lock:
            if self._thread is not None:
                self._again = True
                return
            self._thread = threading.Thread(target=self._loop, name="picture-sync", daemon=True)
            self._thread.start()

    def take_changed(self) -> bool:
        """Return once ``True`` after a sync has brought new pictures."""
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
        """Sync once. Problems end up in ``status`` and never interrupt the game."""
        try:
            self._gallery.mkdir(parents=True, exist_ok=True)
            with open(self._gallery / ".sync.lock", "w", encoding="utf-8") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError:
                    self.status = "another running game is syncing"
                    return
                self._run()
        except (OSError, ValueError, subprocess.SubprocessError, SyncError) as exc:
            # A URL may hold a password.
            self.status = "failed: " + re.sub(r"//[^/@\s]*@", "//", str(exc))[:200]

    def _run(self) -> None:
        self.status = "syncing"
        before = self._files()
        for attempt in range(_PUSH_TRIES):
            online = self._download()
            if self._files() != before:
                library = PictureLibrary(self._gallery)
                library.pictures()  # Lists them off the UI thread.
                self.library = library
                self._changed.set()
            if not self.share:
                break
            self._git("add", "-A")
            if not self._git("status", "--porcelain").strip():
                break
            added = len(self._git("status", "--porcelain").splitlines())
            self._git("commit", "-q", "-m", f"Add {added} picture(s)")
            try:
                self._git("push", "-q", self._push_url, f"HEAD:refs/heads/{BRANCH}")
                online = True
                break
            except SyncError as exc:
                # Another machine was faster, so take its pictures and try again.
                raced = re.search(r"fetch first|non-fast-forward|cannot lock ref", str(exc))
                if not raced or attempt == _PUSH_TRIES - 1:
                    raise SyncError(f"upload: {exc}") from exc
        self.status = "up to date" if online else "nothing has been shared yet"

    def _download(self) -> bool:
        """Add the remote pictures to the local ones. ``False`` if the branch does not exist."""
        if not (self._root / ".git" / "HEAD").exists():
            self._root.mkdir(parents=True, exist_ok=True)
            self._git("init", "-q")
        exclude = self._root / ".git" / "info" / "exclude"
        exclude.parent.mkdir(exist_ok=True)
        exclude.write_text(_EXCLUDE, encoding="utf-8")
        try:
            self._git("fetch", "-q", "--depth", "1", self._url, BRANCH)
        except SyncError as exc:
            if "couldn't find remote ref" not in str(exc):
                raise
            # Start a new history, but keep every file that is already here.
            self._git("symbolic-ref", "HEAD", f"refs/heads/{BRANCH}")
            self._git("update-ref", "-d", "HEAD")
            return False
        with NAMES_LOCK:
            self._merge()
        return True

    def _merge(self) -> None:
        # Never "reset --hard": files that are not uploaded yet exist nowhere else.
        self._git("reset", "-q", "--mixed", "FETCH_HEAD")
        differing = self._git("diff", "--name-only", "--diff-filter=MT", "-z")
        for name in filter(None, differing.split("\0")):
            if name.endswith(".webp"):
                aside = self._aside / name
                aside.parent.mkdir(parents=True, exist_ok=True)
                os.replace(self._root / name, aside)
        self._git("checkout-index", "-q", "-a", "-f")
        self._bring_back()

    def _bring_back(self) -> None:
        for file in sorted(self._aside.glob("*/*.webp")):
            target = self._root / file.relative_to(self._aside)
            mine, theirs = read_picture(file), read_picture(target)
            same = mine is not None and theirs is not None and mine[1]["id"] == theirs[1]["id"]
            if same or (mine is None and pillow_available()):
                file.unlink()
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(file, renumbered(target))

    def _files(self) -> set[str]:
        found = (*self._root.glob("*/*.webp"), *(self._root / SCENES).glob("*.json"))
        return {str(p) for p in found}

    def _git(self, *args: str) -> str:
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        # Never ask for a password, because that would write over the game screen.
        env |= {
            "LC_ALL": "C",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_SSH_COMMAND": "ssh -o BatchMode=yes -o ConnectTimeout=15",
        }
        # The branch may be public, so commits carry no personal name or address.
        options = (
            "user.name=Unwritten Domains", "user.email=udom@localhost",
            "commit.gpgsign=false", "core.hooksPath=/dev/null", "core.autocrlf=false",
            "core.symlinks=false", "core.quotePath=false",
        )
        proc = subprocess.run(
            [
                "git", f"--git-dir={self._root / '.git'}", f"--work-tree={self._root}",
                *(part for option in options for part in ("-c", option)), *args,
            ],
            cwd=self._root, env=env, stdin=subprocess.DEVNULL,
            capture_output=True, text=True, timeout=_TIMEOUT_S,
        )
        if proc.returncode != 0:
            raise SyncError(" ".join(proc.stderr.split()) or f"git {args[0]} failed")
        return proc.stdout
