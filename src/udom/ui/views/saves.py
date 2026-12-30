"""The list of saved runs that ``udom --load`` opens."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from udom.engine.difficulty import find
from udom.ui.keymap import ROW_LETTERS
from udom.ui.screen import Screen
from udom.ui.views.menu import pick_option

_AROUND = 11  # Columns that the frame, the cursor and the letter of a row take.


def save_line(meta: Mapping[str, Any]) -> str:
    """Describe a save from ``list_saves()``: when, which world, which hero, and where."""
    run = Path(str(meta["path"]))
    when = datetime.fromtimestamp((run / "run.json").stat().st_mtime)
    head = f"{when.day:2} {when:%b %H:%M}  {meta.get('world_name') or 'Unnamed world'}"
    try:
        data = json.loads((run / "state.json").read_text(encoding="utf-8"))
        hero = next(e for e in data["entities"]["entities"] if e["id"] == data["player_id"])
        level = int(hero["stats"].get("level", 1))
        place = str(data["levels"][data["current_level_id"]]["name"])
        difficulty = find(str((data.get("world_concept") or {}).get("difficulty") or ""))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, StopIteration):
        return f"{head}: damaged, turn {meta.get('turn', 0)}"
    name = str(meta.get("player_name") or "")
    who = f"level {level} {str(meta.get('player_class') or 'hero').replace('_', ' ')}"
    if name and name != "Wanderer":
        who = f"{name}, {who}"
    tail = f" ({difficulty.name})" if difficulty is not None else ""
    return f"{head}: {who}{tail}, {place}"


def pick_save(screen: Screen, saves: Sequence[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    """Let the player choose one of ``saves``. Returns ``None`` if they leave the list."""
    room = screen.width - _AROUND
    lines = [save_line(meta) for meta in saves]
    picked, _ = pick_option(
        screen,
        "Load a Saved Run",
        [line if len(line) <= room else f"{line[: room - 1]}…" for line in lines],
        shortcuts=ROW_LETTERS.ljust(len(saves)),
        heading="Which hero do you want to play? The latest save comes first.",
        escape=-1,
        escape_label="quit",
    )
    return saves[picked] if picked >= 0 else None
