"""Keeps AI-drawn loading scenes, so a theme played again needs no new drawing."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from udom.config import data_dir
from udom.gm.picture_files import SCENES
from udom.gm.picture_library import LIBRARY


def _folder() -> Path:
    return data_dir() / "gallery" / LIBRARY / SCENES


def _path(theme: str, size: tuple[int, int]) -> Path:
    name = " ".join(theme.lower().split())
    slug = re.sub(r"[^a-z0-9]+", "-", name)[:40].strip("-")
    digest = hashlib.sha256(name.encode()).hexdigest()[:8]
    return _folder() / f"{slug}-{digest}-{size[0]}x{size[1]}.json"


def load_scene(theme: str, size: tuple[int, int]) -> Any:
    """Return the saved AI reply for this theme and size, or ``None``."""
    try:
        return json.loads(_path(theme, size).read_text(encoding="utf-8"))["scene"]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def save_scene(theme: str, size: tuple[int, int], data: Any) -> None:
    path = _path(theme, size)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"theme": theme, "scene": data}), encoding="utf-8")
    except OSError:
        pass
