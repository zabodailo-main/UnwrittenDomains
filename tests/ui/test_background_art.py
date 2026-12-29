"""Pictures are rendered off the UI thread and appear when they are ready."""

import base64
import random
import time

import pytest

from udom.ui import art
from udom.ui.screen import BufferScreen
from udom.ui.views.frame import wait_animated_key
from udom.ui.views.gm_chat import _wrap_history


def _thumb(seed: int, size: int = 24, **more) -> dict:
    raw = random.Random(seed).randbytes(size * size * 3)
    rgb = base64.b64encode(raw).decode("ascii")
    return {"w": size, "h": size, "pixel_aspect": 1, "rgb": rgb, **more}


@pytest.fixture(autouse=True)
def painter(monkeypatch):
    fresh = art._Painter()
    monkeypatch.setattr(art, "_painter", fresh)
    return fresh


def _ready(**kwargs) -> tuple:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        rows = art.render_art(**kwargs, wait=False)
        if not rows or any(text.strip() for row in rows for text, _ in row):
            return rows
        time.sleep(0.005)
    raise AssertionError("the picture never came")


def test_blank_rows_hold_the_place_until_the_picture_is_ready(painter, monkeypatch):
    monkeypatch.setattr(painter, "_work", lambda: None)
    want = {"thumb": _thumb(1), "max_cols": 20, "max_rows": 9, "style": "blocks"}
    blank = art.render_art(**want, wait=False)
    monkeypatch.undo()
    monkeypatch.setattr(art, "_painter", art._Painter())
    shown = _ready(**want)
    assert not "".join(text for row in blank for text, _ in row).strip()
    assert [sum(len(t) for t, _ in r) for r in blank] == [sum(len(t) for t, _ in r) for r in shown]
    monkeypatch.setattr(art, "_painter", art._Painter())
    assert shown == art.render_art(**want)


def test_the_view_is_redrawn_when_the_picture_is_ready():
    class Live(BufferScreen):
        supports_animation = True
        background_art = True

        def poll_key(self, timeout_ms: int = 0) -> str | None:
            waits.append(timeout_ms)
            time.sleep(timeout_ms / 1000)
            return "ESC" if drawn[-1] else None

    waits: list[int] = []
    drawn: list[bool] = []
    ticks: list[int] = []
    screen = Live(40, 20)
    thumb = _thumb(2, 48)

    def _draw(tick: int) -> None:
        ticks.append(tick)
        rows = art.render_art(thumb, 40, 20, style="blocks", wait=art.art_wait(screen))
        drawn.append(any(text.strip() for row in rows for text, _ in row))

    assert wait_animated_key(screen, _draw, tick_ms=5000)[0] == "ESC"
    assert drawn == [False, True]
    assert ticks == [0, 0]
    assert max(waits[:-1], default=0) <= art._ART_POLL_MS


def test_a_broken_picture_does_not_stop_the_others(monkeypatch):
    real = art._paint

    def _paint(thumb, *args):
        if thumb.get("broken"):
            raise RuntimeError("damaged")
        return real(thumb, *args)

    monkeypatch.setattr(art, "_paint", _paint)
    good = {"thumb": _thumb(3), "max_cols": 20, "max_rows": 9}
    bad = {"thumb": _thumb(4, broken=True), "max_cols": 20, "max_rows": 9}
    art.render_art(**good, wait=False)
    assert _ready(**bad) == ()
    assert _ready(**good)


def test_a_chat_full_of_moving_pictures_is_rendered_once(monkeypatch, painter):
    from types import SimpleNamespace

    painted = []
    real = art._paint
    monkeypatch.setattr(art, "_paint", lambda t, *a: painted.append(1) or real(t, *a))
    history = [
        {"role": "gm", "kind": "art", "text": f"Rat {i}", "art": _thumb(i, 8, frames=[
            _thumb(100 + i, 8)["rgb"], _thumb(200 + i, 8)["rgb"]
        ])}
        for i in range(60)
    ]
    state = SimpleNamespace(gm_chat_history=history)
    for frame in range(3):
        _wrap_history(state, 80, art_rows=20, frame=frame)
    assert len(painted) == 60


def test_the_palette_search_finds_the_closest_of_all_colors():
    rng = random.Random(5)
    greys = [(v + rng.randrange(6), v + rng.randrange(40), v) for v in range(0, 216, 2)]
    colors = [tuple(rng.randrange(256) for _ in range(3)) for _ in range(300)]
    for rgb in [(0, 0, 0), (255, 255, 255), *greys, *colors]:
        everything = range(16, 256)
        assert art.nearest_xterm(rgb) == min(
            everything, key=lambda i, c=rgb: art._distance(art._xterm_rgb(i), c)
        )
        assert art._nearest_block_xterm(rgb) == min(
            everything, key=lambda i, c=rgb: art._block_color_distance(c, art._xterm_rgb(i))
        )
