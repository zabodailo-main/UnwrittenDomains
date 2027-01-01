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
from udom.gm.chat import MAX_STORED_ILLUSTRATIONS, _append_chat, send_chat_message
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
    for other in state.entities.actors_on(state.current_level_id):
        if other.id != state.player_id:
            state.entities.remove(other.id)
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
    assert len(set(keys)) == len(keys)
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


def test_quota_refusal_pauses_drawing_for_every_run_until_the_reset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    refused = _Provider(ImageResult(None, "agy did not create an image", quota_reset_s=7590))
    art, state = Illustrator(refused, gallery_dir=tmp_path), _state()
    art.illustrate_mentions(state, RDEF, "A cave rat bites.")
    assert art.pending
    _finish(art, state)
    # Automatic pictures fail silently, but the pause is announced.
    assert _chat_text(state).count("Drawing is paused until") == 1

    art.illustrate_mentions(state, RDEF, "A cave rat bites.")
    later = Illustrator(refused, gallery_dir=tmp_path)
    assert not later.start_library(RDEF, {})
    later.request(_state(), RDEF, "rat")
    assert not art.pending and not later.pending and len(refused.prompts) == 1
    assert _chat_text(state).count("Drawing is paused until") == 1

    now = time.time()
    monkeypatch.setattr(illustrator_mod.time, "time", lambda: now + 7600)
    refused.result = ImageResult(_sheet(SHEET_GRID))
    art.illustrate_mentions(state, RDEF, "A cave rat bites.")
    assert art.pending
    assert _finish(art, state)


@pytest.mark.parametrize(
    ("line", "wait"),
    [
        ("error generating image: You have exhausted your capacity. reset after 2h6m30s.", 7590),
        ("error generating image: RESOURCE_EXHAUSTED (code 429)", 900),
        ("error generating image: internal error", None),
        ("Run: attempt 1 failed: You have exhausted your capacity. reset after 4s.", None),
    ],
)
def test_picture_quota_wait_is_read_from_the_agy_log(
    tmp_path: Path, line: str, wait: float | None
) -> None:
    def _runner(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        Path(cmd[cmd.index("--log-file") + 1]).write_text(f"start\n{line}\nend\n")
        return subprocess.CompletedProcess(cmd, 0, stdout='{"status": "SUCCESS"}', stderr="")

    backend = CliBackend(runner=_runner, image_root=tmp_path)
    assert backend.generate_image("p", cancel_event=threading.Event()).quota_reset_s == wait


_BUSY = "error generating image: (Unavailable, HTTP 503): No capacity available for model x"
_QUOTA = "error generating image: You have exhausted your capacity. reset after 2h6m30s."


def test_busy_image_server_is_read_from_the_agy_log(tmp_path: Path) -> None:
    lines = [_QUOTA, _BUSY]

    def _runner(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        Path(cmd[cmd.index("--log-file") + 1]).write_text("\n".join(lines))
        return subprocess.CompletedProcess(cmd, 0, stdout='{"status": "SUCCESS"}', stderr="")

    backend = CliBackend(runner=_runner, image_root=tmp_path)
    result = backend.generate_image("p", cancel_event=threading.Event())
    assert result.busy and result.quota_reset_s is None
    lines.reverse()
    result = backend.generate_image("p", cancel_event=threading.Event())
    assert not result.busy and result.quota_reset_s == 7590


def test_busy_image_server_pauses_only_automatic_drawing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = _Provider(ImageResult(None, "agy did not create an image", busy=True))
    art, state = Illustrator(provider, gallery_dir=tmp_path), _state()
    art.illustrate_mentions(state, RDEF, "A cave rat bites.")
    _finish(art, state)
    assert _chat_text(state).count("picture server is busy") == 1

    art.illustrate_mentions(state, RDEF, "A cave rat bites.")
    art.illustrate_grave(state, RDEF, "cave rat")
    art.request(state, RDEF, "rat", explain=False)
    later = Illustrator(provider, gallery_dir=tmp_path)
    assert not later.start_library(RDEF, {})
    assert not art.pending and len(provider.prompts) == 1

    later.request(state, RDEF, "rat")
    assert later.pending
    _finish(later, state)
    assert len(provider.prompts) == 2

    now = time.time()
    monkeypatch.setattr(illustrator_mod.time, "time", lambda: now + 1900)
    art.illustrate_mentions(state, RDEF, "A cave rat bites.")
    assert art.pending
    _finish(art, state)


def test_tokens_of_the_helper_agent_are_counted(tmp_path: Path) -> None:
    main, helper = "a469cdb2-68db-48be-b705-23705089335a", "fff6afa2-708e-491d-8cba-b0abb6f2af4c"

    def _log(cid: str, *steps: dict[str, Any]) -> None:
        logs = tmp_path / cid / ".system_generated" / "logs"
        logs.mkdir(parents=True)
        text = "\n".join(map(json.dumps, steps))
        (logs / "transcript_full.jsonl").write_text(text + "\nnot json\n")

    started = {"type": "GENERIC", "content": f'Created\n{{\n  "conversationId":  "{helper}"\n}}'}
    _log(main, {"type": "PLANNER_RESPONSE", "input_tokens": 90, "output_tokens": 10}, started)
    _log(
        helper,
        {"type": "PLANNER_RESPONSE", "input_tokens": 50, "output_tokens": 5},
        {"type": "PLANNER_RESPONSE", "input_tokens": 20, "cache_read_tokens": 40},
        started,
    )
    usage = {"input_tokens": 90, "output_tokens": 10, "cache_read_tokens": 7, "total_tokens": 100}
    envelope = {"status": "SUCCESS", "conversation_id": main, "usage": usage}

    def _runner(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(envelope), stderr="")

    backend = CliBackend(runner=_runner, image_root=tmp_path)
    assert backend.generate_image("p", cancel_event=threading.Event()).usage == {
        "input_tokens": 160,
        "output_tokens": 15,
        "cache_read_tokens": 47,
        "total_tokens": 175,
    }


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
            if any(
                cell.color in {"x88", "x124", "x160", "x196"}
                for row in self._cells
                for cell in row
            ):
                frames.append(self.render_text())

        def get_key(self) -> str:
            return super().get_key() if self._keys else "ESC"

    art = Illustrator(provider, gallery_dir=tmp_path)
    screen = _Screen(*size, keys=[*"/draw red box", "ENTER"])
    run_gm_chat(screen, state, RULES, provider=provider, illustrator=art)
    assert frames and "red box" in frames[0] and "Illustration" not in frames[0]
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
    engine = GameEngine(state, RULES, BufferScreen(), settings={"gm_chat_pinned": False})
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


@pytest.mark.parametrize(
    "error", ['unknown agent "udom-painter"', "flags provided but not defined: -agent"]
)
def test_image_call_uses_its_own_agent_if_agy_can(tmp_path: Path, error: str) -> None:
    seen: list[tuple[list[str], list[str]]] = []
    old = False

    def _runner(cmd: list[str], *, cwd: str, **_: Any) -> subprocess.CompletedProcess[str]:
        seen.append((cmd, [p.stem for p in Path(cwd).glob(".agents/agents/*.md")]))
        if old and "--agent" in cmd:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr=error)
        return subprocess.CompletedProcess(cmd, 0, stdout='{"status": "SUCCESS"}', stderr="")

    backend = CliBackend(runner=_runner, image_root=tmp_path)
    backend.generate_image("a rat", cancel_event=threading.Event())
    ((cmd, agents),) = seen
    assert agents == [cmd[cmd.index("--agent") + 1]]
    assert cmd[cmd.index("-p") + 1] == "a rat"

    seen.clear()
    old = True
    backend.generate_image("a rat", cancel_event=threading.Event())
    backend.generate_image("a rat", cancel_event=threading.Event())
    assert ["--agent" in cmd for cmd, _ in seen] == [True, False, False]
    assert "a rat" in seen[1][0][seen[1][0].index("-p") + 1]


def test_lines_between_the_cells_do_not_spoil_a_sheet() -> None:
    image = Image.open(io.BytesIO(_sheet(4)))
    draw = ImageDraw.Draw(image)
    for at in range(64, 256, 64):
        draw.line((at, 0, at, 255), fill=(70, 70, 70), width=2)
        draw.line((0, at, 255, at), fill=(70, 70, 70), width=2)
    out = io.BytesIO()
    image.save(out, "PNG")
    assert slice_sheet(out.getvalue(), 4) == slice_sheet(_sheet(4), 4)


@pytest.mark.parametrize("touching", [False, True])
def test_names_below_the_sprites_are_cut_off(touching: bool) -> None:
    def _with_names(names: bool) -> bytes:
        image = Image.new("RGB", (1000, 1000))
        draw = ImageDraw.Draw(image)
        for i in range(100):
            x, y = i % 10 * 100, i // 10 * 100
            draw.rectangle((x + 15, y + 10, x + 85, y + 80), fill=(0, 2 * i, 255))
            if names:
                for letter in range(x + 5, x + 95, 6):
                    draw.rectangle((letter, y + 86, letter + 3, y + 94), fill="white")
        if names and touching:  # The tip of one sprite reaches its name.
            draw.line((450, 480, 450, 486), fill="blue", width=2)
        out = io.BytesIO()
        image.save(out, "PNG")
        return out.getvalue()

    named, plain = slice_sheet(_with_names(True), 10), slice_sheet(_with_names(False), 10)
    # A name left in a cell would make its sprite much smaller. The cut may move by a pixel.
    for cell, clean in zip(named, plain, strict=True):
        assert cell and clean and all(abs(cell[k] - clean[k]) <= 2 for k in ("w", "h"))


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


def test_mentioned_creatures_and_items_auto_illustrate_and_dedupe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from udom.gm.illustrator import find_mentioned_subjects

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    state = _state()
    state.entities.create(
        kind="actor",
        name="Goblin Archer",
        glyph="g",
        color="green",
        pos=(state.current_level_id, 2, 2),
    )
    state.entities.create(
        kind="item",
        name="Healing Potion",
        glyph="!",
        color="red",
        pos=(state.current_level_id, 3, 2),
    )
    state.entities.create(
        kind="actor",
        name="Goblin",
        glyph="g",
        color="green",
        pos=(state.current_level_id, 4, 2),
    )
    custom_def = {
        "monster_templates": [
            {"id": "goblin", "name": "Goblin"},
            {"id": "ga", "name": "Goblin Archer"},
        ],
        "item_templates": [
            {"id": "pot", "name": "Potion"},
            {"id": "hp", "name": "Healing Potion"},
        ],
    }
    matches = find_mentioned_subjects(
        f"{state.player().name} spots two Goblin Archers guarding Healing Potions.",
        state,
        custom_def,
    )
    keys = [k for k, _ in matches]
    # Longer names win over prefixes, plurals match, player name excluded, order preserved.
    assert keys == ["goblin archer", "healing potion"]

    # Pre-populate gallery: instant display, unseen=False, 0 AI calls, deduplicated.
    thumb = slice_sheet(_sheet(1), 1)[0]
    provider = _Provider(chat={"reply": "Watch out for the Goblin Archer."})
    art = Illustrator(provider, gallery_dir=tmp_path / "gal")
    art._gallery = {"goblin archer": thumb, "healing potion": thumb}
    shown = art.illustrate_mentions(
        state, custom_def, "Goblin Archer holds a Healing Potion.", max_shown=2
    )
    assert shown == ["goblin archer", "healing potion"]
    assert art.unseen is False
    assert provider.prompts == []
    assert art.illustrate_mentions(state, custom_def, "Another Goblin Archer!", max_shown=2) == []

    # Uncached mention triggers one silent background draw, never spams 'Drawing...'.
    state2 = _state()
    state2.entities.create(
        kind="actor", name="Cave Rat", glyph="r", color="grey", pos=(state2.current_level_id, 2, 2)
    )
    art2 = Illustrator(provider, gallery_dir=tmp_path / "gal2")
    art2.illustrate_mentions(state2, RDEF, "A Cave Rat darts past.", max_shown=2)
    assert art2.pending and art2._silent_auto is True
    assert "Drawing " not in _chat_text(state2)
    assert _finish(art2, state2)
    assert "Cave Rat had no picture yet, so a sheet was drawn" in _chat_text(state2)
    assert "Illustration: Cave Rat" in _chat_text(state2)
    assert art2.unseen is False

    # Failed silent draw does NOT spam error text and is not retried.
    state3 = _state()
    state3.entities.create(
        kind="actor", name="Ash Hound", glyph="d", color="red", pos=(state3.current_level_id, 2, 2)
    )
    fail_provider = _Provider(ImageResult(None, "timeout"))
    art3 = Illustrator(fail_provider, gallery_dir=tmp_path / "gal3")
    art3.illustrate_mentions(state3, custom_def, "Ash Hound growls.", max_shown=1)
    assert not _finish(art3, state3)
    assert "drawing failed" not in _chat_text(state3).lower()
    art3.illustrate_mentions(state3, custom_def, "Ash Hound returns.", max_shown=1)
    assert not art3.pending and len(fail_provider.prompts) == 1

    class _ChatScreen(BufferScreen):
        def get_key(self) -> str:
            return super().get_key() if self._keys else "ESC"

        def poll_key(self, timeout_ms: int = 0) -> str | None:
            time.sleep(0.01)
            return None

    # run_gm_chat shows gallery picture automatically; /autoart off disables it.
    state4 = _state()
    state4.entities.create(
        kind="actor",
        name="Goblin Archer",
        glyph="g",
        color="green",
        pos=(state4.current_level_id, 2, 2),
    )
    settings = {"roles": {"gm": {"model": "m"}}, "auto_illustrate_mentions": True}
    art4 = Illustrator(provider, gallery_dir=tmp_path / "gal4")
    art4._gallery = {"goblin archer": thumb}
    screen = _ChatScreen(130, 40, keys=[*"tell me about Goblin Archer", "ENTER"])
    run_gm_chat(
        screen, state4, RULES, provider=provider, model="m", illustrator=art4, settings=settings
    )
    assert "Illustration: Goblin Archer" in _chat_text(state4)

    state5 = _state()
    state5.entities.create(
        kind="actor",
        name="Goblin Archer",
        glyph="g",
        color="green",
        pos=(state5.current_level_id, 2, 2),
    )
    art5 = Illustrator(provider, gallery_dir=tmp_path / "gal5")
    art5._gallery = {"goblin archer": thumb}
    scr_off = _ChatScreen(
        130, 40, keys=[*"/autoart off", "ENTER", *"Goblin Archer", "ENTER"]
    )
    run_gm_chat(
        scr_off, state5, RULES, provider=provider, model="m", illustrator=art5, settings=settings
    )
    assert settings["auto_illustrate_mentions"] is False
    assert "Illustration: Goblin Archer" not in _chat_text(state5)

    # GameEngine.render() with pinned chat auto-shows gallery art for unread messages,
    # but not for pickups.
    state6 = _state()
    state6.entities.create(
        kind="item",
        name="Healing Potion",
        glyph="!",
        color="red",
        pos=(state6.current_level_id, 3, 2),
    )
    state6.add_message("You pick up the Healing Potion.")
    eng_settings = {"gm_chat_pinned": True, "auto_illustrate_mentions": True}
    eng = GameEngine(state6, RULES, BufferScreen(130, 40), settings=eng_settings)
    eng.illustrator = Illustrator(provider, gallery_dir=tmp_path / "gal6")
    eng.illustrator._gallery = {"healing potion": thumb}
    eng.render()
    assert "Illustration: Healing Potion" not in _chat_text(state6)
    state6.add_message("You see a Healing Potion.")
    eng.render()
    assert "Illustration: Healing Potion" in _chat_text(state6)


def test_half_block_pixel_art_doubles_vertical_detail_and_supports_ascii_toggle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    # Vertical split: red top half, blue bottom half on a black border.
    img = Image.new("RGB", (64, 64), (0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rectangle((16, 16, 47, 31), fill=(255, 0, 0))
    draw.rectangle((16, 32, 47, 47), fill=(0, 0, 255))
    buf = io.BytesIO()
    img.save(buf, "PNG")

    thumb = slice_sheet(buf.getvalue(), 1)[0]
    assert thumb is not None and thumb["pixel_aspect"] == 1

    # Half-block mode emits solid blocks, toned paired half-block seam '▀' x88:x18,
    # and never leaks ':x' on spaces.
    import base64

    from udom.ui.art import _xterm_rgb

    seam_thumb = {
        "w": 4,
        "h": 2,
        "pixel_aspect": 1,
        "rgb": base64.b64encode(bytes([255, 0, 0] * 4 + [0, 0, 255] * 4)).decode("ascii"),
    }
    seam_rows = render_art(seam_thumb, 4, 2, style="blocks")
    assert seam_rows == ((("▀▀▀▀", "x88:x18"),),)

    # Peak glare is toned down on solid half-blocks.
    white_thumb = {
        "w": 4,
        "h": 2,
        "pixel_aspect": 1,
        "rgb": base64.b64encode(bytes([255, 255, 255] * 8)).decode("ascii"),
    }
    white_rows = render_art(white_thumb, 4, 2, style="blocks")
    assert white_rows
    for row in white_rows:
        for txt, col in row:
            assert col.startswith("x") and ":" not in col and "█" in txt
            r, g, b = _xterm_rgb(int(col[1:]))
            luma = (r * 299 + g * 587 + b * 114) // 1000
            assert luma <= 160

    block_rows = render_art(thumb, 40, 20, style="blocks")
    assert 0 < len(block_rows) <= 20
    assert all(sum(len(t) for t, _ in row) <= 40 for row in block_rows)
    flat_blocks = [(t, c) for row in block_rows for t, c in row]
    assert any("█" in t for t, _ in flat_blocks)
    assert any(ch in t for t, _ in flat_blocks for ch in "▀▄")
    assert all(":" not in c for t, c in flat_blocks if t.strip() == "")

    # Default mode is classic ASCII and emits no Unicode block characters.
    default_rows = render_art(thumb, 40, 20)
    default_chars = "".join(t for row in default_rows for t, _ in row)
    assert default_chars and not any(ch in default_chars for ch in "▀▄█")

    # ASCII fallback mode emits no Unicode block characters.
    ascii_rows = render_art(thumb, 40, 20, style="ascii")
    ascii_chars = "".join(t for row in ascii_rows for t, _ in row)
    assert not any(ch in ascii_chars for ch in "▀▄█")

    # Legacy thumbnail (no pixel_aspect key) still renders cleanly in both styles.
    legacy = {k: v for k, v in thumb.items() if k != "pixel_aspect"}
    assert render_art(legacy, 40, 20, style="blocks")
    assert render_art(legacy, 40, 20, style="ascii")

    # /pixelart (and /artstyle alias) toggles and persists in run_gm_chat.
    state = _state()
    settings = {"roles": {"gm": {"model": "m"}}}
    scr = BufferScreen(
        130,
        35,
        keys=[
            *"/pixelart on",
            "ENTER",
            *"/pixelart off",
            "ENTER",
            *"/artstyle pixel",
            "ENTER",
            "ESC",
        ],
    )
    run_gm_chat(scr, state, RULES, model="offline", settings=settings)
    assert settings["art_style"] == "blocks"
    txt = _chat_text(state)
    assert "Half-block pixel art is now ON." in txt
    assert "Half-block pixel art is now OFF (classic ASCII)." in txt


def test_killing_monster_updates_portrait_to_environment_grave_canvas(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from udom.engine.priests import is_priest
    from udom.gm.illustrator import GRAVE_GRID, grave_env_info

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    state = _state()
    for actor in list(state.entities.actors_on(state.current_level_id)):
        if is_priest(actor):  # One stands in sight and would get a picture first.
            state.entities.remove(actor.id)
    state.entities.create(
        kind="actor",
        name="Orc Warlord",
        glyph="o",
        color="red",
        pos=(state.current_level_id, 2, 2),
    )
    env_key, env_desc, *_ = grave_env_info(state, RDEF)
    assert env_key and state.current_level().name in env_desc

    # Pre-populate chat with a living Orc Warlord portrait.
    living_thumb = slice_sheet(_sheet(1), 1)[0]
    assert living_thumb is not None
    _append_chat(state, "gm", "Illustration: Orc Warlord", kind="art", art=living_thumb)

    grave_provider = _Provider(ImageResult(_sheet(GRAVE_GRID), usage={"total_tokens": 5000}))
    eng = GameEngine(
        state,
        RULES,
        BufferScreen(130, 35),
        settings={"gm_chat_pinned": True, "auto_illustrate_mentions": True},
    )
    eng.illustrator = Illustrator(grave_provider, gallery_dir=tmp_path / "graves")
    eng.render()  # initialize kill baseline

    # Kill Orc Warlord -> in-place update to procedural grave + 4x4 AI canvas starts silently.
    state.player().state["kills"] = 1
    state.chronicle.append(
        {"turn": state.turn, "type": "kill", "summary": "Wanderer slew Orc Warlord."}
    )
    state.add_message("Orc Warlord falls! (+90 XP)")
    eng.render()

    art_entries = [m for m in state.gm_chat_history if "art" in m]
    assert len(art_entries) == 1
    assert art_entries[0]["text"] == "Illustration: Grave of Orc Warlord"
    assert art_entries[0]["art"] != living_thumb
    assert eng.illustrator.pending and eng.illustrator._silent_auto is True
    assert "Grave 1:" in grave_provider.prompts[0]
    assert "Grave 16:" in grave_provider.prompts[0]

    # Finish 4x4 grave canvas -> caches all 16 graves & upgrades the pending entry in-place.
    deadline = time.monotonic() + 10
    while eng.illustrator.pending and time.monotonic() < deadline:
        eng.illustrator.collect(state)
        time.sleep(0.01)
    assert not eng.illustrator.pending
    gallery = eng.illustrator._load_gallery(state)
    assert len([k for k in gallery if k.startswith(f"grave:{env_key}:")]) == GRAVE_GRID * GRAVE_GRID
    assert art_entries[0]["art"] in gallery.values()
    assert "Drew 16 grave pictures" in state.gm_chat_history[-1]["text"]

    # Subsequent kills reuse random non-repeating cached AI graves with 0 extra AI calls.
    state.player().state["kills"] = 2
    state.chronicle.append(
        {"turn": state.turn + 1, "type": "kill", "summary": "Wanderer slew Cave Rat."}
    )
    eng.render()
    assert len(grave_provider.prompts) == 1
    rat_grave = next(
        m for m in state.gm_chat_history if m["text"] == "Illustration: Grave of Cave Rat"
    )

    state.player().state["kills"] = 3
    state.chronicle.append(
        {"turn": state.turn + 2, "type": "kill", "summary": "Wanderer slew Ash Hound."}
    )
    eng.render()
    assert len(grave_provider.prompts) == 1
    hound_grave = next(
        m for m in state.gm_chat_history if m["text"] == "Illustration: Grave of Ash Hound"
    )
    assert hound_grave["art"] != rat_grave["art"]
    assert hound_grave["art"] in gallery.values() and rat_grave["art"] in gallery.values()


def test_the_gm_promises_no_new_picture_while_drawing_is_paused() -> None:
    asked: list[str] = []

    class _Listener(_Provider):
        async def generate(self, req: AIRequest) -> AIResponse:
            asked.append(str(req))
            return await super().generate(req)

    for can_draw in (True, False):
        send_chat_message(
            _state(), "show me the warden", RULES, provider=_Listener(),
            can_illustrate=True, can_draw=can_draw,
        )
    assert ["Drawing is paused" in text for text in asked] == [False, True]


def test_the_gm_knows_which_pictures_exist_and_which_prompt_waits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("udom.gm.illustrator.copy_text", lambda text: True)
    state, rdef = _state(), RULES.define()
    art = Illustrator(_Provider(), gallery_dir=tmp_path)
    creatures = len({t["name"].lower() for t in rdef["monster_templates"]})
    before = art.status(state, rdef)
    assert f"creatures: 0 of {creatures} have their own" in before
    assert rdef["item_templates"][0]["name"] in before
    assert rdef["monster_templates"][0]["name"] not in before
    assert "/web copies" in before and "No web prompt waits" in before

    gallery = art._load_gallery(state)
    gallery[rdef["monster_templates"][0]["name"].lower()] = {}
    art.make_web_prompt(state, rdef, "")
    after = art.status(state, rdef)
    assert f"creatures: 1 of {creatures} have their own" in after
    assert "prompt for this world waits" in after

    asked: list[str] = []

    class _Listener(_Provider):
        async def generate(self, req: AIRequest) -> AIResponse:
            asked.append(str(req))
            return await super().generate(req)

    send_chat_message(
        state, "any pending web image?", RULES, provider=_Listener(), picture_status=after
    )
    assert "prompt for this world waits" in asked[0]
