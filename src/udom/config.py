"""Settings, XDG paths, display defaults, and world dimensions."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

APP_NAME = "udom"
MIN_TERM_WIDTH = 80
MIN_TERM_HEIGHT = 25
OVERWORLD_CHUNK_WIDTH = 64
OVERWORLD_CHUNK_HEIGHT = 32
DUNGEON_WIDTH = 80
DUNGEON_HEIGHT = 21
DEFAULT_FOV_RADIUS = 8
DEFAULT_MISTS_TIMEOUT_S = 20.0

ROLE_DEFAULTS: dict[str, dict[str, Any]] = {
    "genesis": {
        "model": "gemini-4-neon-medium",
        "fallback_model": "gemini-4-carbon-medium",
        "cap": 20,
    },
    "law_patch": {
        "model": "gemini-4-neon-medium",
        "fallback_model": "gemini-4-carbon-medium",
        "cap": 40,
    },
    "arc": {
        "model": "gemini-4-neon-medium",
        "fallback_model": "gemini-helium-high",
        "cap": 60,
    },
    "map": {
        "model": "gemini-helium-medium",
        "fallback_model": "gemini-4-hydrogen-medium",
        "cap": 400,
    },
    "content": {
        "model": "gemini-helium-low",
        "fallback_model": "gemini-4-hydrogen-low",
        "cap": 400,
    },
    "summarize": {
        "model": "gemini-4-hydrogen-low",
        "fallback_model": None,
        "cap": 300,
    },
    "gm": {
        "model": "gemini-helium-low",
        "fallback_model": "gemini-4-hydrogen-low",
        "cap": 0,  # Unlimited per-run GM chat/adjudication calls.
    },
    "flavor": {
        "model": "gemini-4-hydrogen-low",
        "fallback_model": None,
        "cap": 600,
    },
    "loading_art": {
        "model": "gemini-4-neon-low",
        "fallback_model": "gemini-helium-low",
        "cap": 3,
    },
    "illustration": {
        "model": "gemini-4-hydrogen-low",
        "fallback_model": "gemini-4-neon-low",
        "cap": 40,
    },
}


def data_dir() -> Path:
    """Return the XDG data directory for Unwritten Domains."""
    base = os.environ.get("XDG_DATA_HOME")
    if base:
        return Path(base) / APP_NAME
    return Path.home() / ".local" / "share" / APP_NAME


def saves_dir() -> Path:
    """Return the active saves directory."""
    return data_dir() / "saves"


def graveyard_dir() -> Path:
    """Return the graveyard directory for dead permadeath runs."""
    return data_dir() / "graveyard"


def universes_dir() -> Path:
    """Return the saved universes directory for reusable world setups."""
    return data_dir() / "universes"


def config_dir() -> Path:
    """Return the XDG config directory for Unwritten Domains."""
    base = os.environ.get("XDG_CONFIG_HOME")
    if base:
        return Path(base) / APP_NAME
    return Path.home() / ".config" / APP_NAME


def keymap_path() -> Path:
    """Return the user keymap override JSON path."""
    return config_dir() / "keymap.json"


def settings_path() -> Path:
    """Return the user settings JSON path."""
    return config_dir() / "settings.json"


def load_settings(path: Path | None = None) -> dict[str, Any]:
    """Load settings JSON merged lightly over ``ROLE_DEFAULTS``."""
    target = settings_path() if path is None else Path(path)
    out: dict[str, Any] = {
        "roles": {k: dict(v) for k, v in ROLE_DEFAULTS.items()},
        "mists_timeout_s": DEFAULT_MISTS_TIMEOUT_S,
        "theme": "default",
        "glyph_mode": "ascii",
        "show_reasoning": False,
        "gm_chat_pinned": False,
        "auto_illustrate_mentions": True,
        "gm_narrator_ai": True,
        "art_style": "ascii",
        "share_pictures": False,
        "share_universes": True,
    }
    if target.is_file():
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return out
        if isinstance(raw, dict):
            if "mists_timeout_s" in raw:
                try:
                    out["mists_timeout_s"] = float(raw["mists_timeout_s"])
                except (TypeError, ValueError):
                    pass
            if raw.get("theme") in ("default", "high_contrast", "monochrome"):
                out["theme"] = str(raw["theme"])
            if raw.get("glyph_mode") in ("ascii", "unicode"):
                out["glyph_mode"] = str(raw["glyph_mode"])
            if "show_reasoning" in raw:
                out["show_reasoning"] = bool(raw["show_reasoning"])
            if "gm_chat_pinned" in raw:
                out["gm_chat_pinned"] = bool(raw["gm_chat_pinned"])
            if "auto_illustrate_mentions" in raw:
                out["auto_illustrate_mentions"] = bool(raw["auto_illustrate_mentions"])
            if "gm_narrator_ai" in raw:
                out["gm_narrator_ai"] = bool(raw["gm_narrator_ai"])
            if "share_pictures" in raw:
                out["share_pictures"] = bool(raw["share_pictures"])
            if "share_universes" in raw:
                out["share_universes"] = bool(raw["share_universes"])
            if raw.get("art_style") in ("blocks", "ascii"):
                out["art_style"] = str(raw["art_style"])
            user_roles = raw.get("roles")
            if isinstance(user_roles, dict):
                for rname, rcfg in user_roles.items():
                    if rname in out["roles"] and isinstance(rcfg, dict):
                        out["roles"][rname].update(rcfg)
    return out


def save_settings(settings: dict[str, Any], path: Path | None = None) -> Path:
    """Persist settings dictionary atomically as JSON to ``settings.json``."""
    target = settings_path() if path is None else Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(settings, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return target
