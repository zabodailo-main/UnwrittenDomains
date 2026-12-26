"""Tests for GM chat illustrations: sheet slicing, gallery, chat flow, and lockdown."""

from __future__ import annotations

import io
import json
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from PIL import Image, ImageDraw

from udom.ai.budget import BudgetManager
from udom.ai.cli_backend import DENY_SETTINGS, CliBackend, ImageResult
from udom.ai.provider import AIRequest, AIResponse
from udom.engine.game import GameEngine, GameState, new_game
from udom.engine.save import load_game, save_game
from udom.gm import illustrator as illustrator_mod
from udom.gm.chat import MAX_STORED_ILLUSTRATIONS, _append_chat
from udom.gm.illustrator import (
    SHEET_GRID,
    Illustrator,
    library_subjects,
    pick_subjects,
    subject_key,
)
from udom.rules.client import InProcessRules
from udom.ui.art import render_art, slice_sheet
from udom.ui.screen import BufferScreen
from udom.ui.views.gm_chat import run_gm_chat

RULES = InProcessRules()
RDEF = RULES.define()


def _sheet(grid: int, *, skip: tuple[int, ...] = (), shift: int = 0) -> bytes:
    """Draw one colored square per cell; ``shift`` moves the sprites sideways."""
    size = grid * 64
    image = Image.new("RGB", (size, size))
    draw = ImageDraw.Draw(image)
    for i in range(grid * grid):
        if i not in skip:
            x, y = i % grid * 64 + 12 + shift, i // grid * 64 + 12
            draw.rectangle((x, y, x + 40, y + 40), fill=(255, 0, 0) if i == 0 else (0, 0, 255))
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


class _Provider:
    def __init__(self, result: ImageResult | None = None, chat: dict[str, Any] | None = None):
        self.result = result or ImageResult(_sheet(SHEET_GRID), usage={"total_tokens": 20000})
        self.chat = chat or {"reply": "Behold."}
        self.prompts: list[str] = []
        self.cancelled = False

    def generate_image(self, prompt: str, *, cancel_event: threading.Event) -> ImageResult:
        self.prompts.append(prompt)
        return self.result

    def reset_cancel(self) -> None:
        self.cancelled = False

    async def generate(self, req: AIRequest) -> AIResponse:
        if self.cancelled:
            return AIResponse(data=None, raw="", model="m", latency_s=0.0, error="cancelled")
        return AIResponse(data=self.chat, raw="", model="m", latency_s=0.0)


def _state() -> GameState:
    return new_game(RULES, seed=3, offline_mode=False)


def _finish(art: Illustrator, state: GameState) -> bool:
    deadline = time.monotonic() + 10
    while art.pending and time.monotonic() < deadline:
        if art.collect(state):
            return True
        time.sleep(0.01)
    return False


def _chat_text(state: GameState) -> str:
    return "\n".join(str(m["text"]) for m in state.gm_chat_history)


def test_sheet_is_sliced_in_order_and_unusable_cells_are_dropped() -> None:
    cells = slice_sheet(_sheet(4, skip=(5,)), 4)
    assert [i for i, c in enumerate(cells) if c is None] == [5]
    colors = [{color for row in render_art(c, 40, 20) for _, color in row} for c in cells[:2]]
    assert "x196" in colors[0] and "x21" in colors[1]

    # A margin that moves the sprites off the even grid still yields whole pictures.
    shifted = slice_sheet(_sheet(4, shift=-8), 4)
    assert None not in shifted
    # A sheet with a different grid than requested would show the wrong subjects.
    assert set(slice_sheet(_sheet(5), 4)) == {None}
    with pytest.raises(ValueError):
        slice_sheet(b"not an image", 4)


def test_art_fits_the_pane_and_ignores_damaged_data() -> None:
    thumb = slice_sheet(_sheet(1), 1)[0]
    rows = render_art(thumb, 30, 10)
    assert 0 < len(rows) <= 10
    assert all(sum(len(t) for t, _ in row) <= 30 for row in rows)
    for bad in (None, {}, {"w": 2, "h": 2, "rgb": "AAAA"}, {"w": 1, "h": 1, "rgb": "?"}):
        assert render_art(bad, 30, 10) == ()


def test_one_call_fills_the_gallery_for_later_requests(tmp_path: Path) -> None:
    state, provider, budget = _state(), _Provider(), BudgetManager()
    art = Illustrator(provider, budget, gallery_dir=tmp_path)
    art.request(state, RDEF, "Moon Drake: a silver dragon")
    assert _finish(art, state)
    assert "1. Moon Drake: a silver dragon" in provider.prompts[0]

    # A new session finds the saved pictures, including ones nobody asked for yet.
    again = Illustrator(provider, budget, gallery_dir=tmp_path)
    again.request(state, RDEF, "the cave rat")
    assert not again.pending
    assert state.gm_chat_history[-1]["text"] == "Illustration: the cave rat"
    assert "art" in state.gm_chat_history[-1]
    assert len(provider.prompts) == 1
    assert budget.used["illustration"] == 1

    again.request(state, RDEF, "Cave Rat", fresh=True)
    assert _finish(again, state)
    assert len(provider.prompts) == 2

    other = new_game(RULES, seed=4, offline_mode=False)
    other.run_id = state.run_id
    assert Illustrator(provider, gallery_dir=tmp_path)._load_gallery(other) == {}


def test_nearby_content_is_drawn_first() -> None:
    state = _state()
    last = RDEF["monster_templates"][-1]["name"]
    state.entities.create(
        kind="actor", name=last, glyph="x", color="white", pos=(state.current_level_id, 1, 1)
    )
    subjects = pick_subjects(state, RDEF, "dragon", set())
    assert subjects[1].startswith(last)
    assert len({subject_key(s) for s in subjects}) == len(subjects)


def test_new_world_library_is_drawn_before_the_game_starts(tmp_path: Path) -> None:
    gods = [{"name": "Solen", "domain": "light"}]
    subjects = library_subjects(RDEF, gods)
    keys = [subject_key(s) for s in subjects]
    names = [t["name"] for t in (*RDEF["monster_templates"], *RDEF["item_templates"])]
    assert keys[: len(names)] == [subject_key(n) for n in names]
    assert len(set(keys)) == len(keys) <= SHEET_GRID**2
    assert {"solen", "dwarf", "wizard", "town"} <= set(keys)

    provider, budget = _Provider(), BudgetManager()
    art = Illustrator(provider, budget, gallery_dir=tmp_path)
    assert art.start_library(RDEF, {"name": "Emberfall", "premise": "Ash."}, gods)
    assert "Emberfall. Ash." in provider.prompts[0]

    # A request for a picture on the sheet being drawn is delivered when it arrives.
    state = _state()
    art.request(state, RDEF, "Cave Rat")
    assert "will appear soon" in _chat_text(state)
    assert _finish(art, state)
    assert state.gm_chat_history[-1]["text"] == "Illustration: Cave Rat"
    assert len(provider.prompts) == 1 and state.budget["used"]["illustration"] == 1

    # Without a waiting request, the library arrives as a notice and not as a picture.
    quiet = Illustrator(_Provider(), gallery_dir=tmp_path / "quiet")
    quiet.start_library(RDEF, {})
    assert not _finish(quiet, state)
    assert "picture library is ready" in _chat_text(state)

    assert not Illustrator(None).start_library(RDEF, {})


def test_refusals_and_failures_are_explained(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = _state()
    Illustrator(None, gallery_dir=tmp_path).request(state, RDEF, "rat")
    assert "need live AI" in _chat_text(state)

    failing = Illustrator(_Provider(ImageResult(None, "timeout")), gallery_dir=tmp_path)
    failing.request(state, RDEF, "rat")
    assert not _finish(failing, state)
    assert "The drawing failed (timeout)" in _chat_text(state)

    old_save_budget = BudgetManager(caps={"gm": 0})
    art = Illustrator(_Provider(), old_save_budget, gallery_dir=tmp_path)
    old_save_budget.used["illustration"] = 40
    assert "used up" in art.unavailable_reason(state)

    monkeypatch.setattr(illustrator_mod, "pillow_available", lambda: False)
    assert "Pillow" in Illustrator(_Provider(), gallery_dir=tmp_path).unavailable_reason(state)


def test_only_recent_pictures_are_saved(tmp_path: Path) -> None:
    state = _state()
    thumb = slice_sheet(_sheet(1), 1)[0]
    for i in range(MAX_STORED_ILLUSTRATIONS + 2):
        _append_chat(state, "gm", f"Illustration: {i}", kind="art", art=thumb)
    slot = save_game(state, saves_dir=tmp_path)
    loaded = load_game(slot, graveyard_root=tmp_path / "gy")
    kept = [m["text"] for m in loaded.gm_chat_history if m.get("art") == thumb]
    assert kept == [f"Illustration: {i}" for i in range(2, MAX_STORED_ILLUSTRATIONS + 2)]


@pytest.mark.parametrize("size", [(130, 40), (80, 25)])
def test_draw_command_shows_the_picture(tmp_path: Path, size: tuple[int, int]) -> None:
    state, provider = _state(), _Provider()
    frames: list[str] = []

    class _Screen(BufferScreen):
        def refresh(self) -> None:
            super().refresh()
            if any(cell.color == "x196" for row in self._cells for cell in row):
                frames.append(self.render_text())

        def get_key(self) -> str:
            return super().get_key() if self._keys else "ESC"

    art = Illustrator(provider, gallery_dir=tmp_path)
    screen = _Screen(*size, keys=[*"/draw red box", "ENTER"])
    run_gm_chat(screen, state, RULES, provider=provider, illustrator=art)
    assert frames and "Illustration: red box" in frames[0]
    # Small terminals open the picture full screen instead of squeezing it into the pane.
    assert ("back to chat" in frames[0]) == (size == (80, 25))


def test_gm_can_send_a_picture_and_esc_does_not_disable_ai(tmp_path: Path) -> None:
    state = _state()
    provider = _Provider(chat={"reply": "Look.", "illustration": "Cave Rat: brown, red eyes"})
    provider.cancelled = True
    art = Illustrator(provider, gallery_dir=tmp_path)

    class _Screen(BufferScreen):
        def get_key(self) -> str:
            return super().get_key() if self._keys else "ESC"

        def poll_key(self, timeout_ms: int = 0) -> str | None:
            time.sleep(0.01)
            return None

    screen = _Screen(130, 40, keys=[*"show me the rat", "ENTER"])
    run_gm_chat(screen, state, RULES, provider=provider, model="m", illustrator=art)
    assert "Look." in _chat_text(state)
    assert "Illustration: Cave Rat" in _chat_text(state)


def test_engine_announces_a_finished_picture(tmp_path: Path) -> None:
    state = _state()
    engine = GameEngine(state, RULES, BufferScreen(), settings={})
    engine.illustrator = Illustrator(_Provider(), gallery_dir=tmp_path)
    engine.illustrator.request(state, RDEF, "rat")
    assert engine.illustrator._thread is not None
    engine.illustrator._thread.join(10)
    engine.render()
    assert "Your illustration is ready" in state.messages[-1].text


def test_image_call_allows_only_the_image_tool_and_ignores_reported_paths(tmp_path: Path) -> None:
    conv = "3e17e5fd-bb9d-4882-a9fd-d4aaaaecb4a3"
    secret = tmp_path / "secret.png"
    secret.write_bytes(b"secret")
    envelope = {"status": "SUCCESS", "conversation_id": conv, "response": str(secret)}
    seen: list[list[str]] = []

    def _runner(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(envelope), stderr="")

    root = tmp_path / "brain"
    backend = CliBackend(runner=_runner, image_root=root)
    event = threading.Event()
    assert backend.generate_image("p", cancel_event=event).data is None

    (root / conv).mkdir(parents=True)
    (root / conv / "link.png").symlink_to(secret)
    assert backend.generate_image("p", cancel_event=event).data is None
    (root / conv / "art_1.jpg").write_bytes(b"jpeg")
    assert backend.generate_image("p", cancel_event=event).data == b"jpeg"

    envelope["conversation_id"] = "../" + conv
    assert backend.generate_image("p", cancel_event=event).data is None

    permissions = json.loads(seen[0][seen[0].index("--settings") + 1])["permissions"]
    assert permissions["allow"] == ["generate_image(*)"]
    assert permissions["deny"] == DENY_SETTINGS["permissions"]["deny"]
    assert "--dangerously-skip-permissions" not in seen[0]


def test_image_call_has_its_own_cancel(tmp_path: Path) -> None:
    fake = tmp_path / "agy"
    fake.write_text("#!/bin/sh\nexec sleep 30\n", encoding="utf-8")
    fake.chmod(0o755)
    backend = CliBackend(agy_bin=str(fake), image_root=tmp_path)
    event = threading.Event()
    results: list[ImageResult] = []
    thread = threading.Thread(
        target=lambda: results.append(backend.generate_image("p", cancel_event=event))
    )
    thread.start()
    time.sleep(0.3)
    backend.cancel()
    time.sleep(0.3)
    assert thread.is_alive()
    event.set()
    thread.join(5)
    assert results and results[0].error == "cancelled"
