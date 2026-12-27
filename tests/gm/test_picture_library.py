"""Tests for reusing pictures from earlier worlds."""

from __future__ import annotations

import base64
import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from udom.ai.cli_backend import ImageResult
from udom.engine.game import GameState, new_game
from udom.gm import illustrator as illustrator_mod
from udom.gm.illustrator import Illustrator, grave_env_info
from udom.gm.picture_library import PictureLibrary, catalog
from udom.rules.client import InProcessRules
from udom.ui.art import dominant_colors
from udom.ui.screen import BufferScreen
from udom.ui.views.gm_chat import run_gm_chat

RULES = InProcessRules()
RDEF = RULES.define()
RGB = {
    "red": (200, 20, 20), "brown": (140, 80, 30), "green": (30, 180, 40), "blue": (40, 60, 220),
    "white": (230, 230, 230), "grey": (110, 110, 110), "yellow": (220, 200, 30),
    "cyan": (30, 200, 210), "magenta": (200, 30, 200),
}


def _thumb(color: str, size: int = 8) -> dict[str, Any]:
    raw = bytes(RGB[color]) * (size * size)
    return {"w": size, "h": size, "pixel_aspect": 1, "rgb": base64.b64encode(raw).decode()}


def _world(folder: Path, run: str, pictures: dict[str, tuple[str, str, str]]) -> Path:
    """Write a past game's gallery from ``{name: (group, type, color)}``."""
    path = folder / f"{run}.json"
    data = {
        "seed": 1,
        "pictures": {k: _thumb(c) for k, (_, _, c) in pictures.items()},
        "about": {
            k: {"name": k.title(), "group": g, "type": t, "tags": []}
            for k, (g, t, _) in pictures.items()
        },
    }
    folder.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


class _Provider:
    def __init__(self, result: ImageResult | None = None) -> None:
        self.result = result or ImageResult(None, "timeout")
        self.prompts: list[str] = []

    def generate_image(self, prompt: str, *, cancel_event: threading.Event) -> ImageResult:
        self.prompts.append(prompt)
        return self.result


def _state(*, seed: int = 3, offline: bool = False) -> GameState:
    return new_game(RULES, seed=seed, offline_mode=offline)


def _last(state: GameState) -> str:
    return str(state.gm_chat_history[-1]["text"])


def _finish(art: Illustrator, state: GameState) -> bool:
    deadline = time.monotonic() + 10
    while art.pending and time.monotonic() < deadline:
        if art.collect(state):
            return True
        time.sleep(0.01)
    return False


def test_colors_are_named_like_the_templates() -> None:
    assert {c: dominant_colors(_thumb(c)) for c in RGB} == {c: [c] for c in RGB}
    assert dominant_colors({"w": 1, "h": 1, "rgb": "?"}) == []


def test_same_type_and_color_is_reused_instead_of_drawn(tmp_path: Path) -> None:
    source = _world(
        tmp_path,
        "run_old",
        {
            "rust hog": ("creature", "beast", "brown"),
            "tin guard": ("creature", "machine", "brown"),
            "frost hog": ("creature", "beast", "blue"),
            "tar boots": ("item", "footwear", "brown"),
        },
    )
    before = source.read_bytes()
    provider, state = _Provider(), _state()
    art = Illustrator(provider, gallery_dir=tmp_path)
    art.request(state, RDEF, "Cave Rat: a brown rat")
    assert _last(state) == "Illustration: Cave Rat (library: Rust Hog)"
    assert art.illustrate_mentions(state, RDEF, "You see Travel Boots.") == ["travel boots"]
    assert provider.prompts == [] and source.read_bytes() == before

    # The choice survives a restart, even when the library has grown since.
    _world(tmp_path, "run_new", {"mud ox": ("creature", "beast", "brown")})
    again = Illustrator(provider, gallery_dir=tmp_path)
    again.request(state, RDEF, "Cave Rat")
    assert _last(state) == "Illustration: Cave Rat (library: Rust Hog)"

    # The world's other brown beast gets another picture. A wrong color is drawn anew.
    again.request(state, RDEF, "Ash Hound")
    assert _last(state) == "Illustration: Ash Hound (library: Mud Ox)"
    again.request(state, RDEF, "Pale Wolf")
    assert again.pending and len(provider.prompts) == 1


@pytest.mark.parametrize("offline", [True, False])
def test_without_drawing_the_type_alone_is_enough(tmp_path: Path, offline: bool) -> None:
    _world(
        tmp_path,
        "run_old",
        {"frost hog": ("creature", "beast", "blue"), "sun gate": ("other", "", "yellow")},
    )
    provider = _Provider(ImageResult(None, "refused", quota_reset_s=600))
    art, state = Illustrator(None if offline else provider, gallery_dir=tmp_path), _state(
        offline=offline
    )
    art.request(state, RDEF, "Cave Rat")
    if not offline:
        # The refused drawing is replaced by the closest picture there is.
        assert _finish(art, state)
        assert "Drawing is paused" in str(state.gm_chat_history[-2]["text"])
    assert _last(state) == "Illustration: Cave Rat (library: Frost Hog)"
    art.request(state, RDEF, "an old gate")
    assert _last(state).endswith("(library: Sun Gate)")

    # Nothing fits: the player is told why, but a picture the GM offered is just skipped.
    shown = len(state.gm_chat_history)
    art.request(state, RDEF, "Iron Helm", explain=False)
    assert len(state.gm_chat_history) == shown
    art.request(state, RDEF, "Iron Helm")
    assert len(state.gm_chat_history) == shown + 1 and "art" not in state.gm_chat_history[-1]


def test_a_world_covered_by_the_library_needs_no_sheet(tmp_path: Path) -> None:
    world = {f"old {k}": (w["group"], w["type"], w["color"]) for k, w in catalog(RDEF).items()}
    _world(tmp_path / "full", "run_old", world)
    provider, state = _Provider(), _state()
    art = Illustrator(provider, gallery_dir=tmp_path / "full")
    assert not art.start_library(RDEF, {}) and provider.prompts == []
    art.collect(state)
    assert "reuses pictures from earlier games" in _last(state)

    half = dict(list(world.items())[::2])
    _world(tmp_path / "half", "run_old", half)
    assert Illustrator(provider, gallery_dir=tmp_path / "half").start_library(RDEF, {})


def test_no_picture_is_ever_overwritten(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        illustrator_mod, "slice_sheet", lambda data, grid: [_thumb("red" if data else "blue")]
    )
    state, provider = _state(), _Provider(ImageResult(b"1"))
    path = tmp_path / f"{state.run_id}.json"
    foreign = {"seed": state.seed + 1, "pictures": {"moon": _thumb("white")}}
    path.write_text(json.dumps(foreign), encoding="utf-8")

    art = Illustrator(provider, gallery_dir=tmp_path)
    art.request(state, RDEF, "Cave Rat")
    assert _finish(art, state)
    provider.result = ImageResult(b"")
    art.request(state, RDEF, "Cave Rat", fresh=True)
    assert _finish(art, state)

    saved = json.loads(path.read_text(encoding="utf-8"))["pictures"]
    assert saved == {"cave rat~1": _thumb("red"), "cave rat": _thumb("blue")}
    assert json.loads(path.with_stem(f"{path.stem}_1").read_text(encoding="utf-8")) == foreign
    found = {(p.name, p.type) for p in PictureLibrary(tmp_path).pictures()}
    assert found == {("Cave Rat", "beast"), ("moon", "")}


def test_old_galleries_get_their_types_from_the_saved_world(tmp_path: Path) -> None:
    from udom.config import data_dir, saves_dir

    gallery = data_dir() / "gallery"
    gallery.mkdir(parents=True)
    rules = saves_dir() / "run_7" / "rules" / "v1"
    rules.mkdir(parents=True)
    look = {"name": "Tin Warden", "desc": "tin", "color": "grey", "glyph": "W", "kind": "machine"}
    (rules / "content.json").write_text(json.dumps({"monsters": {"cave_rat": look}}))
    file = gallery / "run_7.json"
    file.write_text(json.dumps({"seed": 7, "pictures": {"tin warden": _thumb("grey")}}))
    (gallery / "broken.json").write_text("{")

    for _ in range(2):  # The second pass reads the index.
        (pic,) = PictureLibrary(gallery).pictures()
        assert (pic.group, pic.type, pic.colors) == ("creature", "machine", {"grey"})
        assert PictureLibrary(gallery).thumb(pic.ref) == _thumb("grey")


def test_graves_come_from_the_library_too(tmp_path: Path) -> None:
    state, provider = _state(), _Provider()
    env_key = grave_env_info(state, RDEF)[0]
    _world(tmp_path, "run_old", {f"grave:{env_key}:0": ("other", "", "red")})
    art = Illustrator(provider, gallery_dir=tmp_path)
    assert art.illustrate_grave(state, RDEF, "Cave Rat")
    assert state.gm_chat_history[-1]["art"] == _thumb("red")
    assert not art.pending and provider.prompts == []


def test_library_command_counts_by_type_and_color(tmp_path: Path) -> None:
    _world(
        tmp_path,
        "run_old",
        {"rust hog": ("creature", "beast", "brown"), "fizz": ("item", "potion", "cyan")},
    )

    class _Screen(BufferScreen):
        def get_key(self) -> str:
            return super().get_key() if self._keys else "ESC"

    state = _state(offline=True)
    art = Illustrator(None, gallery_dir=tmp_path)
    run_gm_chat(_Screen(130, 40, keys=[*"/library", "ENTER"]), state, RULES, illustrator=art)
    text = _last(state)
    for part in ("2 pictures from 1 game", "Creatures by type: beast 1", "Items by color: cyan 1"):
        assert part in text
