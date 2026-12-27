"""Tests for money pictures and for sheets that the player makes on the web."""

from __future__ import annotations

import io
import os
from pathlib import Path
from typing import Any

import pytest
from PIL import Image, ImageDraw

from udom.engine.game import GameState, new_game
from udom.engine.loot import drop_gold
from udom.gm import illustrator as illustrator_mod
from udom.gm.illustrator import SHEET_GRID, Illustrator
from udom.gm.picture_files import MAX_PER_NAME
from udom.rules.client import InProcessRules
from udom.ui.art import compact_art, slice_sheet
from udom.ui.screen import BufferScreen
from udom.ui.views.gm_chat import run_gm_chat

RULES = InProcessRules()
RDEF = RULES.define()


def _sheet(seed: int = 0) -> bytes:
    """Draw a differently colored box in every cell."""
    image = Image.new("RGB", (SHEET_GRID * 64, SHEET_GRID * 64))
    draw = ImageDraw.Draw(image)
    for i in range(SHEET_GRID**2):
        x, y = i % SHEET_GRID * 64 + 12, i // SHEET_GRID * 64 + 12
        color = (55 + 2 * i, 255 - 2 * i, 60 + 40 * (i % 4) + seed)
        draw.rectangle((x, y, x + 40, y + 20 + i % 4 * 6), fill=color)
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


@pytest.fixture
def state() -> GameState:
    return new_game(RULES, seed=3, offline_mode=True)


@pytest.fixture
def downloads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "Downloads"
    folder.mkdir()
    monkeypatch.setattr("udom.gm.picture_web.downloads_dir", lambda: folder)
    monkeypatch.setattr(illustrator_mod, "copy_text", lambda text: True)
    return folder


def _save(path: Path, data: bytes, age: float = -5) -> Path:
    path.write_bytes(data)
    when = path.stat().st_mtime - age
    os.utime(path, (when, when))
    return path


def _import(art: Illustrator, state: GameState, file: str = "") -> str:
    art.import_web_sheet(state, RDEF, file)
    if art._thread is not None:
        art._thread.join(20)
        art.collect(state)
    return next(m["text"] for m in reversed(state.gm_chat_history) if m["kind"] == "system")


def test_all_amounts_of_money_share_every_picture(tmp_path: Path, state: GameState) -> None:
    pics: list[Any] = [compact_art(p) for p in slice_sheet(_sheet(), SHEET_GRID) if p][:4]
    art = Illustrator(gallery_dir=tmp_path)
    gallery = art._load_gallery(state)
    # The last one is a copy, which must not count as another design.
    gallery |= {"10 gold": pics[0], "10 gold~1": pics[1], "2 gold": pics[2], "3 gold": pics[2]}
    gallery["10 golden rings"] = pics[3]

    for amount in (57, 8, 21):
        art.request(state, RDEF, f"{amount} gold")
    pos = state.player().pos
    assert pos is not None
    drop_gold(state, 99, pos, RDEF)
    assert art.illustrate_mentions(state, RDEF, "It drops 99 gold.") == ["99 gold"]

    shown = [m for m in state.gm_chat_history if "art" in m]
    assert [m["art"] for m in shown] == [pics[0], pics[1], pics[2], pics[0]]
    assert "57 gold" in shown[0]["text"] and "99 gold" in shown[3]["text"]


def test_a_web_sheet_is_found_and_added_under_the_planned_names(
    tmp_path: Path, state: GameState, downloads: Path
) -> None:
    _save(downloads / "old.png", _sheet(9), age=3600)
    art = Illustrator(gallery_dir=tmp_path / "gallery")
    screen = BufferScreen(130, 40, keys=[*"/web Moon Drake: silver", "ENTER", "ESC"])
    run_gm_chat(screen, state, RULES, illustrator=art)
    prompt = next((tmp_path / "gallery" / "web").glob("*.txt")).read_text(encoding="utf-8")
    assert "\n1. Moon Drake: silver\n" in prompt and "{{" not in prompt
    assert "subagent" not in prompt and "\n100. " in prompt
    assert "since the last /web prompt" in _import(art, state)

    _save(downloads / "sheet.png", _sheet())
    unrelated = io.BytesIO()
    Image.new("RGB", (900, 900), (200, 180, 160)).save(unrelated, "PNG")
    _save(downloads / "photo.png", unrelated.getvalue(), age=-60)
    # A new game must still know the prompt.
    art = Illustrator(gallery_dir=tmp_path / "gallery")
    assert "from sheet.png" in _import(art, state)
    assert "Illustration: Moon Drake" in state.gm_chat_history[-1]["text"]
    fresh = Illustrator(gallery_dir=tmp_path / "gallery")
    before = dict(fresh._load_gallery(state))
    assert "moon drake" in before and "cave rat" in before

    text = _import(fresh, state)
    assert "photo.png is not a clean" in text
    assert "already added" in _import(fresh, state, str(downloads / "sheet.png"))
    assert fresh._load_gallery(state) == before


def test_more_sheets_from_one_prompt_respect_the_limit_per_name(
    tmp_path: Path, state: GameState, downloads: Path
) -> None:
    art = Illustrator(gallery_dir=tmp_path / "gallery")
    art.make_web_prompt(state, RDEF, "Moon Drake")
    for n in range(4):
        # A file dragged into a terminal arrives with backslashes.
        path = _save(downloads / f"my sheet {n}.png", _sheet(n * 30))
        assert "Added" in _import(art, state, str(path).replace(" ", "\\ "))
    counts = {p.name: art._library.count(p.name) for p in art._library.pictures()}
    assert counts["Moon Drake"] > 4 and max(counts.values()) <= MAX_PER_NAME
