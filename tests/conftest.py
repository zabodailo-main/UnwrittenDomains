"""Shared fixtures."""

from __future__ import annotations

from pathlib import Path

import pytest

from udom.engine.universe_sync import UniverseSync
from udom.gm import illustrator, picture_web
from udom.gm.picture_sync import PictureSync
from udom.ui import deco, health_glow


@pytest.fixture(autouse=True)
def _isolated_user_folders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep tests away from the player's own settings, saves and pictures, and off the network."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg-config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg-data"))
    monkeypatch.setattr(illustrator, "copy_text", lambda text: True)
    monkeypatch.setattr(picture_web, "downloads_dir", lambda: tmp_path / "Downloads")
    monkeypatch.setattr(deco, "_ACTIVE_DECO", None)
    health_glow.GLOW.follow(None)
    for sync in (PictureSync, UniverseSync):
        monkeypatch.setattr(sync, "for_this_install", classmethod(lambda cls, **_: None))
