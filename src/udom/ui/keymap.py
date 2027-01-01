"""Data-driven JSON keymap, and the keys that all menus share."""

from __future__ import annotations

import json
from pathlib import Path

from udom.config import keymap_path

# The letters of the rows in a menu. The keys around j move and choose there instead.
ROW_LETTERS = "abcdefgilnopqrstvwxyz"
_MENU_LETTERS = {"u": "UP", "m": "DOWN", "h": "LEFT", "k": "RIGHT", "j": "ENTER"}
_MENU_DIGITS = {"8": "UP", "2": "DOWN", "4": "LEFT", "6": "RIGHT", "5": "ENTER"}

# The letters y u i / h j k / n m , are a second numpad around j. Actions without a key are
# part of "interact", and keymap.json can still give them one.
DEFAULT_KEYMAP: dict[str, list[str]] = {
    "move_n": ["UP", "8", "u"],
    "move_s": ["DOWN", "2", "m"],
    "move_w": ["LEFT", "4", "h"],
    "move_e": ["RIGHT", "6", "k"],
    "move_nw": ["7", "y"],
    "move_ne": ["9", "i"],
    "move_sw": ["1", "n"],
    "move_se": ["3", ","],
    "interact": ["j", "5"],
    "wait": ["."],
    "pickup": [],
    "drop": ["d"],
    "inventory": ["b", "I"],
    "equip": [],
    "eat": ["e", "E"],
    "swap_weapon": ["w"],
    "use": ["q"],
    "throw": ["t"],
    "kick": [],
    "ability": ["z", "a"],
    "drink": [],
    "sleep": ["Z"],
    "descend": [],
    "ascend": [],
    "look": ["X", "x"],
    "character": ["@"],
    "gm_chat": ["/"],
    "toggle_gm_chat": ["\\"],
    "gm_action": ["&"],
    "talk": [],
    "quests": ["J"],
    "quest_walk": ["g"],
    "quest_run": ["G"],
    "loot": ["l"],
    "loot_run": ["L"],
    "killemall": ["K"],
    "pray": [],
    "chronicle": ["C"],
    "codex": ["c"],
    "legends": ["H"],
    "msg_log": ["M"],
    "menu": ["\t"],
    "settings": ["="],
    "sound": ["v"],
    "music": ["V"],
    "delete_tune": ["N"],
    "hush": ["ESC"],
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
    "interact": ["ENTER", "5", "j"],
    "pickup": [","],
    "descend": [">"],
    "ascend": ["<"],
    "inventory": ["b", "I", "i"],
    "kick": ["f", "k"],
    "menu": ["m", "\t"],
    "gm_action": ["&"],
    "settings": ["="],
}


def menu_key(key: str, *, digits: bool = True) -> str:
    """Return the arrow or ENTER that a key around j stands for in a menu, or the key itself.

    Without ``digits``, for menus that number their rows, only the letters count.
    """
    return _MENU_LETTERS.get(key) or (_MENU_DIGITS.get(key) if digits else None) or key


def row_letter(idx: int) -> str:
    """Return the letter that chooses the row ``idx`` of a menu, or a space past the last one."""
    return ROW_LETTERS[idx] if idx < len(ROW_LETTERS) else " "


def letter_row(key: str) -> int | None:
    """Return the row that a letter chooses, or ``None`` for any other key."""
    return ROW_LETTERS.index(key) if len(key) == 1 and key in ROW_LETTERS else None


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
        # A key that the file gives to one action is no longer the default of another.
        taken = {str(k) for keys in data.values() if isinstance(keys, list) for k in keys}
        merged = {a: [k for k in v if k not in taken] for a, v in DEFAULT_KEYMAP.items()}
        for action, keys in data.items():
            if isinstance(action, str) and isinstance(keys, list):
                merged[action] = [str(k) for k in keys]
        return cls(merged)
