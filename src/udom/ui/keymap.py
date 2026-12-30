"""Data-driven JSON keymap with ADOM-like default bindings."""

from __future__ import annotations

import json
from pathlib import Path

from udom.config import keymap_path

# The letters y u i / h j k / n m , are a second numpad around j.
DEFAULT_KEYMAP: dict[str, list[str]] = {
    "move_n": ["UP", "8", "u"],
    "move_s": ["DOWN", "2", "m"],
    "move_w": ["LEFT", "4", "h"],
    "move_e": ["RIGHT", "6", "k"],
    "move_nw": ["7", "y"],
    "move_ne": ["9", "i"],
    "move_sw": ["1", "n"],
    "move_se": ["3", ","],
    "wait": [".", "5", "j"],
    "pickup": ["g"],
    "drop": ["d"],
    "inventory": ["b", "I"],
    "equip": ["e"],
    "swap_weapon": ["w"],
    "use": ["q"],
    "throw": ["t"],
    "kick": ["f"],
    "ability": ["z", "a"],
    "drink": ["D"],
    "sleep": ["Z"],
    "descend": [">"],
    "ascend": ["<"],
    "look": ["X", "x"],
    "character": ["@"],
    "gm_chat": ["/"],
    "toggle_gm_chat": ["\\"],
    "gm_action": ["&"],
    "talk": ["T"],
    "quests": ["J"],
    "pray": ["P"],
    "chronicle": ["C"],
    "codex": ["K"],
    "legends": ["L"],
    "msg_log": ["M"],
    "menu": ["\t"],
    "settings": ["="],
    "help": ["?"],
    "save_quit": ["S"],
    "save_universe": ["U"],
    "quit": ["Q"],
}

# Steam Deck preset mirroring docs/STEAM_DECK.md (arrows + radial menu + quick overlays).
# It has no letters for movement, so that controller layouts with "m" and "," keep working.
DECK_KEYMAP: dict[str, list[str]] = {
    **{k: list(v) for k, v in DEFAULT_KEYMAP.items()},
    "move_n": ["UP", "8"],
    "move_s": ["DOWN", "2"],
    "move_w": ["LEFT", "4"],
    "move_e": ["RIGHT", "6"],
    "move_nw": ["7"],
    "move_ne": ["9"],
    "move_sw": ["1"],
    "move_se": ["3"],
    "wait": [".", "5"],
    "pickup": [",", "g"],
    "inventory": ["b", "I", "i"],
    "kick": ["f", "k"],
    "menu": ["m", "\t"],
    "gm_action": ["&"],
    "settings": ["="],
}

MOVE_DELTAS: dict[str, tuple[int, int]] = {
    "move_n": (0, -1),
    "move_s": (0, 1),
    "move_w": (-1, 0),
    "move_e": (1, 0),
    "move_nw": (-1, -1),
    "move_ne": (1, -1),
    "move_sw": (-1, 1),
    "move_se": (1, 1),
}


class Keymap:
    """Maps raw key tokens to logical game action names."""

    def __init__(self, bindings: dict[str, list[str]] | None = None) -> None:
        self.bindings: dict[str, list[str]] = {
            k: list(v) for k, v in (bindings or DEFAULT_KEYMAP).items()
        }
        self._reverse: dict[str, str] = {}
        self._rebuild()

    def _rebuild(self) -> None:
        rev: dict[str, str] = {}
        for action, keys in self.bindings.items():
            for k in keys:
                rev[k] = action
        self._reverse = rev

    def resolve(self, key: str) -> str | None:
        """Return logical action name bound to ``key``, or ``None``."""
        return self._reverse.get(key)

    def save(self, path: Path | None = None) -> Path:
        target = path or keymap_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(self.bindings, indent=2) + "\n", encoding="utf-8")
        return target

    @classmethod
    def load(cls, path: Path | None = None) -> Keymap:
        target = path or keymap_path()
        if not target.is_file():
            return cls()
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        if not isinstance(data, dict):
            return cls()
        merged = {k: list(v) for k, v in DEFAULT_KEYMAP.items()}
        for action, keys in data.items():
            if isinstance(action, str) and isinstance(keys, list):
                merged[action] = [str(k) for k in keys]
        return cls(merged)
