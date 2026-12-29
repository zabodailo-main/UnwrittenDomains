"""Data-driven JSON keymap with ADOM-like default bindings."""

from __future__ import annotations

import json
from pathlib import Path

from udom.config import keymap_path

DEFAULT_KEYMAP: dict[str, list[str]] = {
    "move_n": ["k", "UP", "8"],
    "move_s": ["j", "DOWN", "2"],
    "move_w": ["h", "LEFT", "4"],
    "move_e": ["l", "RIGHT", "6"],
    "move_nw": ["y", "7"],
    "move_ne": ["u", "9"],
    "move_sw": ["b", "1"],
    "move_se": ["n", "3"],
    "wait": [".", "5"],
    "pickup": [",", "g"],
    "drop": ["d"],
    "inventory": ["i"],
    "equip": ["e"],
    "swap_weapon": ["w"],
    "use": ["q"],
    "fire": ["f"],
    "throw": ["t"],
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
    "menu": ["m", "\t"],
    "settings": ["="],
    "help": ["?"],
    "save_quit": ["S"],
    "save_universe": ["U"],
    "quit": ["Q"],
}

# Steam Deck preset mirroring docs/STEAM_DECK.md (arrows + radial menu + quick overlays).
DECK_KEYMAP: dict[str, list[str]] = {
    **{k: list(v) for k, v in DEFAULT_KEYMAP.items()},
    "move_n": ["UP", "k", "8"],
    "move_s": ["DOWN", "j", "2"],
    "move_w": ["LEFT", "h", "4"],
    "move_e": ["RIGHT", "l", "6"],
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
