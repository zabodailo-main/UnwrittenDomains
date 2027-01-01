"""Sprite sheets that the player makes in a web interface: saved prompts and downloaded images."""

from __future__ import annotations

import hashlib
import shlex
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from udom.gm.picture_library import read_json, write_json

_IMAGES = {".png", ".jpg", ".jpeg", ".webp"}
_MAX_CANDIDATES = 5
_COPY_COMMANDS = (
    ["pbcopy"],
    ["wl-copy"],
    ["xclip", "-selection", "clipboard"],
    ["xsel", "--clipboard", "--input"],
)


class WebSheets:
    """The latest web prompt of each run, and which cell of its sheet shows what."""

    def __init__(self, gallery: Path, run: str) -> None:
        self.prompt_path = gallery / "web" / f"{run}.txt"
        self._plan_path = self.prompt_path.with_suffix(".json")

    def save(self, prompt: str, plan: dict[str, Any]) -> bool:
        try:
            self.prompt_path.parent.mkdir(parents=True, exist_ok=True)
            self.prompt_path.write_text(prompt, encoding="utf-8")
        except OSError:
            return False
        return write_json(self._plan_path, {**plan, "created": time.time(), "imported": []})

    def plan(self, seed: int) -> dict[str, Any] | None:
        plan = read_json(self._plan_path)
        return plan if plan.get("cells") and plan.get("seed") == seed else None

    def mark_imported(self, plan: dict[str, Any], digest: str, *, removed: bool) -> None:
        """Note an added sheet. ``removed`` means that its file is gone, so copies may go too."""
        # A newer prompt may have been made meanwhile.
        if read_json(self._plan_path).get("created") == plan["created"]:
            plan = {**plan, "imported": [*plan["imported"], digest]}
            if removed:
                plan["removed"] = [*plan.get("removed", ()), digest]
            write_json(self._plan_path, plan)


def downloads_dir() -> Path:
    return Path.home() / "Downloads"


def new_downloads(since: float) -> list[Path]:
    """Return the images downloaded after ``since``, newest first. May raise ``OSError``."""
    found = []
    for path in downloads_dir().iterdir():
        if path.suffix.lower() in _IMAGES and not path.name.startswith("."):
            changed = path.stat().st_mtime
            if changed >= since:
                found.append((changed, path))
    return [path for _, path in sorted(found, reverse=True)[:_MAX_CANDIDATES]]


def remove_download(path: Path, digest: str) -> bool:
    """Delete an image that was added, if it is in the downloads and still the same file."""
    try:
        if path.parent.resolve() != downloads_dir().resolve():
            return False
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            return False
        path.unlink()
    except OSError:
        return False
    return True


def typed_path(text: str) -> Path:
    """Read a typed path. A file dragged into a terminal arrives quoted or with backslashes."""
    try:
        words = shlex.split(text)
    except ValueError:
        words = []
    plain = Path(text).expanduser()
    return plain if len(words) != 1 or plain.exists() else Path(words[0]).expanduser()


def copy_text(text: str) -> bool:
    """Put ``text`` on the clipboard. Returns ``False`` if that is not possible."""
    for command in _COPY_COMMANDS:
        if shutil.which(command[0]):
            try:
                done = subprocess.run(
                    command,
                    input=text.encode(),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=3,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError):
                continue
            if done.returncode == 0:
                return True
    klipper_commands = (
        [
            "dbus-send",
            "--session",
            "--type=method_call",
            "--print-reply",
            "--dest=org.kde.klipper",
            "/klipper",
            "org.kde.klipper.klipper.setClipboardContents",
            f"string:{text}",
        ],
        [
            "qdbus6",
            "org.kde.klipper",
            "/klipper",
            "org.kde.klipper.klipper.setClipboardContents",
            text,
        ],
        [
            "qdbus",
            "org.kde.klipper",
            "/klipper",
            "org.kde.klipper.klipper.setClipboardContents",
            text,
        ],
    )
    for command in klipper_commands:
        if shutil.which(command[0]):
            try:
                done = subprocess.run(
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=3,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError):
                continue
            if done.returncode == 0:
                return True
    return False
