"""Tests for money pictures and for sheets that the player makes on the web."""

from __future__ import annotations

import io
import os
import time
from pathlib import Path
from typing import Any

import pytest
from PIL import Image, ImageDraw

from udom.ai.cli_backend import ImageResult
from udom.engine.game import GameEngine, GameState, new_game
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

    for amount in (57, 8, 21, 99):
        art.request(state, RDEF, f"{amount} gold")
    pos = state.player().pos
    assert pos is not None
    drop_gold(state, 99, pos, RDEF)
    assert art.illustrate_mentions(state, RDEF, "It drops 99 gold.") == []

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
    assert any("Illustration: Moon Drake" in m["text"] for m in state.gm_chat_history)
    fresh = Illustrator(gallery_dir=tmp_path / "gallery")
    before = dict(fresh._load_gallery(state))
    assert "moon drake" in before and "cave rat" in before

    text = _import(fresh, state)
    assert "photo.png is not a clean" in text
    assert sorted(p.name for p in downloads.iterdir()) == ["old.png", "photo.png"]
    _save(downloads / "sheet.png", _sheet())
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


def test_a_sheet_stays_if_it_is_elsewhere_or_its_pictures_were_not_saved(
    tmp_path: Path, state: GameState, downloads: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    art = Illustrator(gallery_dir=tmp_path / "gallery")
    art.make_web_prompt(state, RDEF, "Moon Drake")
    elsewhere = _save(tmp_path / "mine.png", _sheet())
    assert "Added" in _import(art, state, str(elsewhere))
    assert elsewhere.exists()
    monkeypatch.setattr(art, "_save_gallery", lambda *_: False)
    unsaved = _save(downloads / "sheet.png", _sheet(30))
    assert "deleted" not in _import(art, state)
    assert unsaved.exists()


class _Refusing:
    def __init__(self, **result: Any) -> None:
        self.result = ImageResult(None, "agy did not create an image", **result)

    def generate_image(self, prompt: str, *, cancel_event: Any) -> ImageResult:
        return self.result


def _watch(art: Illustrator, state: GameState, scans: int = 3) -> bool:
    """Look at the downloads ``scans`` times, and finish an import that this starts."""
    shown = False
    for _ in range(scans):
        art._next_scan = 0.0
        shown = art.collect(state) or shown
        if art._thread is not None:
            art._thread.join(20)
    return shown


@pytest.mark.parametrize("result", [{"busy": True}, {"quota_reset_s": 7590}, {}])
def test_a_failed_drawing_copies_a_prompt_and_adds_the_download(
    tmp_path: Path, downloads: Path, monkeypatch: pytest.MonkeyPatch, result: dict[str, Any]
) -> None:
    copied: list[str] = []
    monkeypatch.setattr(illustrator_mod, "copy_text", lambda text: not copied.append(text))
    state = new_game(RULES, seed=3, offline_mode=False)
    art = Illustrator(_Refusing(**result), gallery_dir=tmp_path / "gallery")
    art.request(state, RDEF, "Moon Drake: silver")
    _watch(art, state, 1)
    art.collect(state)
    assert len(copied) == 1 and "\n1. Moon Drake: silver\n" in copied[0]
    assert "on your clipboard" in state.messages[-1].text

    # The game may be restarted while the player draws.
    art = Illustrator(_Refusing(), gallery_dir=tmp_path / "gallery")
    sheet = _sheet()
    _save(downloads / "sheet.png", sheet[:200])
    art._next_scan = 0.0
    art.collect(state)
    _save(downloads / "sheet.png", sheet, age=-6)
    art._next_scan = 0.0
    art.collect(state)
    assert art.watching and not art.pending, "a growing file was read"
    assert _watch(art, state)
    assert any("Illustration: Moon Drake" in m["text"] for m in state.gm_chat_history)


def test_every_download_from_one_prompt_is_added_and_copies_are_deleted(
    tmp_path: Path, downloads: Path
) -> None:
    def _count(art: Illustrator) -> int:
        return art._library.count("moon drake")

    state = new_game(RULES, seed=3, offline_mode=False)
    art = Illustrator(_Refusing(), gallery_dir=tmp_path / "gallery")
    art.make_web_prompt(state, RDEF, "Moon Drake")
    _save(downloads / "one.png", _sheet())
    _save(downloads / "two.png", _sheet(30))  # Both are there before the first look.
    _watch(art, state, 8)
    texts = [m["text"] for m in state.gm_chat_history]
    assert sum(t.startswith("Added") for t in texts) == 2 and not list(downloads.iterdir())
    assert art.watching and art._waiting_plan(state) is None  # A new /web makes a new prompt.
    two = _count(art)

    art = Illustrator(_Refusing(), gallery_dir=tmp_path / "gallery")
    _save(downloads / "one (1).png", _sheet())
    _save(downloads / "three.png", _sheet(60))
    _watch(art, state, 8)
    assert _count(art) > two and not list(downloads.iterdir())
    assert any("This copy was deleted" in m["text"] for m in state.gm_chat_history)


def test_a_second_sheet_of_the_hero_is_not_added_unasked(
    tmp_path: Path, downloads: Path
) -> None:
    state = new_game(RULES, seed=3, offline_mode=False)
    art = Illustrator(_Refusing(), gallery_dir=tmp_path / "gallery")
    art.make_web_prompt(state, RDEF, "hero")
    plan = art._waiting_plan(state)
    assert plan is not None and art.watching
    art._mark_imported(state, plan, {"digest": "0"}, removed=True)
    assert not art.watching


def test_only_the_player_can_replace_a_prompt_that_waits_for_its_picture(
    tmp_path: Path, downloads: Path
) -> None:
    state = new_game(RULES, seed=3, offline_mode=False)
    art = Illustrator(_Refusing(), gallery_dir=tmp_path / "gallery")
    art.make_web_prompt(state, RDEF, "Moon Drake")
    plan = art._web_sheets(state).plan(state.seed)
    art.illustrate_mentions(state, RDEF, "A cave rat bites.")
    assert art.pending
    _watch(art, state, 2)
    art.make_web_prompt(state, RDEF, "Moon Drake")
    assert art._web_sheets(state).plan(state.seed) == plan

    unrelated = io.BytesIO()
    Image.new("RGB", (900, 900), (200, 180, 160)).save(unrelated, "PNG")
    _save(downloads / "photo.png", unrelated.getvalue())
    _watch(art, state, 6)
    texts = [m["text"] for m in state.gm_chat_history]
    assert sum("photo.png is not a clean" in t for t in texts) == 1 and art.watching

    art.request(state, RDEF, "Sun Drake")
    _watch(art, state, 2)
    assert "replaces the prompt for Moon Drake" in state.gm_chat_history[-1]["text"]


def test_a_download_is_added_while_the_player_idles_on_the_map(
    tmp_path: Path, state: GameState, downloads: Path
) -> None:
    class _Screen(BufferScreen):
        supports_animation = True
        polls = 0

        def poll_key(self, timeout_ms: int = 0) -> str | None:
            self.polls += 1
            assert self.polls < 1000
            time.sleep(0.02)
            art._next_scan = 0.0
            return "x" if any("is ready" in m.text for m in state.messages) else None

        def get_key(self) -> str:
            return "x"

    art = Illustrator(gallery_dir=tmp_path / "gallery")
    unpinned = {"gm_chat_pinned": False}
    engine = GameEngine(state, RULES, _Screen(100, 40), settings=unpinned, illustrator=art)
    art.make_web_prompt(state, RDEF, "Moon Drake")
    _save(downloads / "sheet.png", _sheet())
    assert engine._wait_for_key() == "x"
    assert any("Illustration: Moon Drake" in m["text"] for m in state.gm_chat_history)


def test_copy_text_supports_linux_xsel_and_kde_klipper_fallbacks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import subprocess

    from udom.gm import picture_web as pw

    prompt = "-line one\nline two"
    calls: list[tuple[list[str], bytes | None]] = []
    available: set[str] = set()
    rc_by_bin: dict[str, int] = {}

    monkeypatch.setattr(
        pw.shutil,
        "which",
        lambda name: f"/usr/bin/{name}" if name in available else None,
    )

    def _fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        calls.append((cmd, kwargs.get("input")))
        return subprocess.CompletedProcess(cmd, rc_by_bin.get(cmd[0], 0))

    monkeypatch.setattr(pw.subprocess, "run", _fake_run)

    # No clipboard utilities installed -> False cleanly.
    assert pw.copy_text(prompt) is False
    assert calls == []

    # SteamOS/KDE Wayland case: only dbus-send/qdbus6/qdbus present -> uses dbus-send.
    available.update({"dbus-send", "qdbus6", "qdbus"})
    assert pw.copy_text(prompt) is True
    assert len(calls) == 1
    assert calls[0][0][0] == "dbus-send"
    assert calls[0][0][-1] == f"string:{prompt}"
    assert calls[0][1] is None

    # dbus-send fails -> falls back to qdbus6.
    calls.clear()
    rc_by_bin["dbus-send"] = 1
    assert pw.copy_text(prompt) is True
    assert [c[0][0] for c in calls] == ["dbus-send", "qdbus6"]
    assert calls[1][0][-1] == prompt

    # All Klipper tools fail -> False cleanly.
    calls.clear()
    rc_by_bin.update({"dbus-send": 1, "qdbus6": 1, "qdbus": 1})
    assert pw.copy_text(prompt) is False
    assert [c[0][0] for c in calls] == ["dbus-send", "qdbus6", "qdbus"]

    # xsel receives encoded text on stdin when present.
    calls.clear()
    available.clear()
    available.add("xsel")
    rc_by_bin.clear()
    assert pw.copy_text(prompt) is True
    assert calls == [(["xsel", "--clipboard", "--input"], prompt.encode())]


def test_the_gm_asks_for_web_pictures_while_it_cannot_draw(
    tmp_path: Path, downloads: Path
) -> None:
    state = new_game(RULES, seed=3, offline_mode=False)
    art = Illustrator(_Refusing(), gallery_dir=tmp_path / "gallery")
    art._load_gallery(state)

    def _asked() -> list[str]:
        art._next_missing_check = 0.0
        art.collect(state, RDEF)
        return [m["text"] for m in state.gm_chat_history if "I need new pictures" in m["text"]]

    assert not _asked()
    art._pause(9000)
    text = _asked()[0]
    assert "quota is used up until" in text and "Type /web" in text
    assert len(_asked()) == 1, "it repeats itself"

    # A book that was just found is something new.
    state.entities.create("item", "Songs of Rust", "?", "yellow", tags={"consumable", "book"})
    assert len(_asked()) == 2

    art.make_web_prompt(state, RDEF, "book Songs of Rust")
    plan = art._web_sheets(state).plan(state.seed)
    assert plan is not None and plan["cells"][0]["key"] == "songs of rust"
    state.entities.create("item", "Songs of Dust", "?", "yellow", tags={"consumable", "book"})
    assert len(_asked()) == 2, "it asks while a prompt waits for its picture"
