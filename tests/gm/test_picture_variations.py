"""Tests for the other designs and animation frames that fill a sheet."""

from __future__ import annotations

import base64
import io
import time
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from PIL import Image, ImageDraw

from udom.ai.cli_backend import ImageResult
from udom.engine.game import GameEngine, GameState, new_game
from udom.gen.fallback._common import spawn_entity_from_template
from udom.gm.chat import _append_chat
from udom.gm.illustrator import (
    FRAMES,
    LOOKS,
    SHEET_GRID,
    Cell,
    Illustrator,
    _cut,
    library_subjects,
    pick_subjects,
    plan_sheet,
)
from udom.gm.picture_files import subject_key
from udom.gm.picture_library import PictureLibrary
from udom.rules.client import InProcessRules
from udom.ui.art import _pixels, is_moving, render_art, slice_sheet
from udom.ui.screen import BufferScreen
from udom.ui.views.gm_chat import view_illustration

RULES = InProcessRules()
RDEF = RULES.define()


def _png(draw_cell: Any, grid: int) -> bytes:
    image = Image.new("RGB", (grid * 64, grid * 64))
    draw = ImageDraw.Draw(image)
    for i in range(grid * grid):
        draw_cell(draw, i, i % grid * 64, i // grid * 64)
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def _body(draw: Any, x: int, y: int, arm: int) -> None:
    """Draw a figure whose arm is ``arm`` pixels lower."""
    draw.rectangle((x + 20, y + 10, x + 40, y + 52), fill=(200, 40, 40))
    draw.rectangle((x + 40, y + 16 + arm, x + 50, y + 22 + arm), fill=(240, 200, 60))


class _Provider:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.prompts: list[str] = []

    def generate_image(self, prompt: str, **_: Any) -> ImageResult:
        self.prompts.append(prompt)
        return ImageResult(self.data)


def _moving_sheet() -> bytes:
    """Every group of four cells is one figure lifting its arm. Each figure has its own hat."""

    def _cell(draw: Any, i: int, x: int, y: int) -> None:
        _body(draw, x, y, i % FRAMES * 6)
        hat = (40 + i // FRAMES * 12, 90, 220 - i // FRAMES * 12)
        draw.rectangle((x + 20, y + 10, x + 40, y + 18), fill=hat)

    return _png(_cell, SHEET_GRID)


def _finish(art: Illustrator, state: GameState) -> None:
    deadline = time.monotonic() + 30
    while art.pending and time.monotonic() < deadline:
        art.collect(state)
        time.sleep(0.01)
    assert not art.pending


def test_frames_are_aligned_and_other_designs_are_split_off() -> None:
    def _cell(draw: Any, i: int, x: int, y: int) -> None:
        if i == 3:  # Not the same figure at all.
            draw.ellipse((x + 8, y + 40, x + 56, y + 54), fill=(60, 220, 60))
        else:  # Cell 2 repeats cell 0, and cell 1 also slipped three pixels to the right.
            _body(draw, x + 3 * (i == 1), y, 12 * (i == 1))

    still, moved, same, other = slice_sheet(_png(_cell, 2), 2, [[0, 1, 2, 3]])
    assert still is not None and still["steps"] == 2
    assert moved is None and same is None
    assert other is not None and not is_moving(other)

    # The body stays where it is. Only the arm moves.
    w, h = still["w"], still["h"]
    a, b = (base64.b64decode(s) for s in _pixels(still))
    left = [i for i in range(0, w * h * 3, 3) if i // 3 % w < w // 2]
    assert sum(abs(a[i] - b[i]) > 60 for i in left) < len(left) * 0.03
    assert a != b


@pytest.mark.parametrize("style", ["ascii", "blocks"])
def test_moving_pictures_are_drawn_frame_by_frame(style: str) -> None:
    thumb = slice_sheet(_png(lambda d, i, x, y: _body(d, x, y, i * 6), 2), 2, [[0, 1, 2, 3]])[0]
    assert thumb is not None
    shown = [render_art(thumb, 40, 20, style=style, frame=n) for n in range(FRAMES + 1)]
    assert len(set(shown)) == FRAMES and shown[0] == shown[FRAMES]
    # A damaged frame shows the still picture instead of nothing.
    broken = {"w": thumb["w"], "h": thumb["h"], "pixel_aspect": 1, "rgb": _pixels(thumb)[0]}
    broken["frames"] = ["AAAA"]
    assert render_art(broken, 40, 20, style=style, frame=1) == shown[0]


def test_every_sheet_is_full_even_when_everything_is_drawn() -> None:
    state = new_game(RULES, seed=3)
    everything = library_subjects(RDEF)
    drawn = {s.split(":")[0].lower() for s in everything}
    for skip in (set(), drawn):
        subjects = pick_subjects(state, RDEF, "Moon Drake: a silver dragon", skip)
        known = pick_subjects(state, RDEF, "Moon Drake", set())[1:]
        cells = plan_sheet(subjects, RDEF, known=known)
        assert len(cells) == SHEET_GRID**2
        assert sum(c.key == "moon drake" for c in cells) == LOOKS * FRAMES
        assert sum(c.key == "moon drake" and not c.look for c in cells) == 1
        assert all(cells[c.first].key == c.key for c in cells if c.first is not None)
    # With nothing left to draw, the free cells give known content other designs.
    assert len({c.key for c in cells}) > 10

    first = plan_sheet(everything, RDEF, known=everything, requested=False)
    assert len(first) == SHEET_GRID**2
    assert max(Counter(c.key for c in first if not c.look).values()) == 1


def test_a_few_missing_things_all_move_on_web_sheets() -> None:
    names = [f"Relic {n}: old" for n in range(51)]
    for count, main, frames in ((30, 25, FRAMES), (51, 51, 1)):
        cells = plan_sheet(names[:count], RDEF, requested=False, moving=True)
        assert sum(not c.look for c in cells) == main
        assert sum(c.key == "relic 1" for c in cells) == frames


def _figures(kinds: str) -> bytes:
    """Draw a sheet of poses. Letters are figures, and each cell shows the next pose."""
    colors = {"a": (200, 40, 40), "b": (70, 90, 230), "c": (60, 220, 60)}

    def _cell(draw: Any, i: int, x: int, y: int) -> None:
        # The poses share almost no pixels, only the color.
        boxes = ((8, 8, 20, 56), (8, 44, 56, 56), (44, 8, 56, 56), (8, 8, 56, 20), (24, 8, 40, 56))
        a, b, c, d = boxes[i % 5]
        draw.rectangle((x + a, y + b, x + c, y + d), fill=colors[kinds[i]])
        draw.rectangle((x + 28, y + 28, x + 34, y + 34), fill=colors[kinds[i]])

    return _png(_cell, 4)


@pytest.mark.parametrize(
    ("kinds", "steps"),
    [
        ("aaaabbbbccccaaaa", [4, 4, 4, 4]),
        ("aaabbbbbccccaaaa", [3, 5, 4, 4]),  # The second figure began one cell too early.
    ],
)
def test_wide_moves_stay_one_animation(kinds: str, steps: list[int]) -> None:
    cells = [Cell(str(i // 4), "", i % 4 > 0, i // 4 * 4 if i % 4 else None) for i in range(16)]
    pictures = _cut(_figures(kinds), 4, cells, regroup=True)
    assert [p and p["steps"] for p in pictures[::4]] == steps
    assert sum(p is not None for p in pictures) == 4


def test_asking_again_shows_the_next_design(tmp_path: Path) -> None:
    state, provider = new_game(RULES, seed=3, offline_mode=False), _Provider(_moving_sheet())
    art = Illustrator(provider, gallery_dir=tmp_path)
    art.request(state, RDEF, "Moon Drake: a silver dragon")
    _finish(art, state)
    assert "2. Moon Drake, frame 2 of 4: cell 1 again" in provider.prompts[0]
    assert is_moving(state.gm_chat_history[-1]["art"])

    captions = [state.gm_chat_history[-1]["text"]]
    for _ in range(LOOKS):
        art.request(state, RDEF, "Moon Drake")
        captions.append(state.gm_chat_history[-1]["text"])
    assert len(provider.prompts) == 1
    assert captions == [
        "Illustration: Moon Drake",
        *(f"Illustration: Moon Drake (design {n} of {LOOKS})" for n in range(2, LOOKS + 1)),
        "Illustration: Moon Drake",
    ]

    # The designs are saved with their frames, and later worlds find them.
    library = PictureLibrary(tmp_path)
    saved = library.named("moon drake")
    assert len(saved) == LOOKS and {p.folder for p in saved} == {"dragons"}
    assert all(is_moving(library.thumb(p.id)) for p in saved)
    found = library.find("Moon Drake", None)
    assert found is not None and library.looks(found.id) == {p.id for p in saved}


def test_item_page_pictures_stay_out_of_the_chat(tmp_path: Path) -> None:
    state = new_game(RULES, seed=3, offline_mode=False)
    provider = _Provider(_moving_sheet())
    art = Illustrator(provider, gallery_dir=tmp_path)
    tpl = RDEF["item_templates"][0]
    items = [
        spawn_entity_from_template(state.entities, "item", tpl, state.current_level_id, 1, 1)
        for _ in range(12)
    ]
    before = list(state.gm_chat_history)
    picture, note = art.picture_for(state, RDEF, items[0])
    assert picture is None and note.startswith("Drawing")
    _finish(art, state)
    assert state.gm_chat_history == before

    shown = [art.picture_for(state, RDEF, i)[0] for i in items]
    assert shown == [art.picture_for(state, RDEF, i)[0] for i in items]
    assert None not in shown and len(provider.prompts) == 1
    gallery = art._load_gallery(state)
    used = {next(k for k, v in gallery.items() if v is s) for s in shown}
    assert len(used) > 1


class _LiveScreen(BufferScreen):
    """Lets a few polls time out before the next key."""

    supports_animation = True
    waits = 0

    def poll_key(self, timeout_ms: int = 0) -> str | None:
        self.waits += 1
        return None if self.waits % 3 else self.get_key()


def test_pinned_chat_and_viewer_keep_a_picture_moving(monkeypatch: pytest.MonkeyPatch) -> None:
    thumb = slice_sheet(_png(lambda d, i, x, y: _body(d, x, y, i * 6), 2), 2, [[0, 1, 2, 3]])[0]
    state = new_game(RULES, seed=3, offline_mode=True)
    _append_chat(state, "gm", "Illustration: Figure", kind="art", art=thumb)
    screen = _LiveScreen(130, 40, keys=["x", "y"])
    assert view_illustration(screen, state.gm_chat_history[-1]) == "x"
    assert screen.waits == 3

    engine = GameEngine(state, RULES, screen, settings={"gm_chat_pinned": True})
    draws: list[int] = []
    monkeypatch.setattr(engine, "render", lambda: draws.append(1))
    assert engine._wait_for_key() == "y"
    assert len(draws) == 2


def test_missing_pictures_come_before_other_designs_in_a_large_world() -> None:
    state = new_game(RULES, seed=3)
    items = [
        {"id": f"relic_{n}", "name": f"Relic {n}", "category": "weapon", "desc": "an old blade"}
        for n in range(150)
    ]
    rdef = {**RDEF, "item_templates": items}
    names = [subject_key(s) for s in library_subjects(rdef)]
    drawn = {n for n in names if n not in ("relic 148", "relic 149")}
    subjects = pick_subjects(state, rdef, "", drawn)[1:]
    known = pick_subjects(state, rdef, "", set())[1:]
    cells = plan_sheet(subjects, rdef, known=known, requested=False)
    assert [c.key for c in cells if not c.look] == ["relic 148", "relic 149"]
    assert len(cells) == SHEET_GRID**2

    # Of the drawn ones, those with the fewest pictures are first in line for another design.
    counts = {"relic 7": 1}
    first = pick_subjects(state, rdef, "", set(), lambda s: counts.get(subject_key(s), 2))[1]
    assert first.startswith("Relic 7:")
