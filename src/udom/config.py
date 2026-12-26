"""Settings, XDG paths, display defaults, and world dimensions."""

from __future__ import annotations

import os
from pathlib import Path

APP_NAME = "udom"
MIN_TERM_WIDTH = 80
MIN_TERM_HEIGHT = 25
OVERWORLD_CHUNK_WIDTH = 64
OVERWORLD_CHUNK_HEIGHT = 32
DUNGEON_WIDTH = 80
DUNGEON_HEIGHT = 21
DEFAULT_FOV_RADIUS = 8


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


def config_dir() -> Path:
    """Return the XDG config directory for Unwritten Domains."""
    base = os.environ.get("XDG_CONFIG_HOME")
    if base:
        return Path(base) / APP_NAME
    return Path.home() / ".config" / APP_NAME


def keymap_path() -> Path:
    """Return the user keymap override JSON path."""
    return config_dir() / "keymap.json"
