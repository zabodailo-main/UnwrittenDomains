"""The dark tint behind everything."""

from __future__ import annotations

import curses
from typing import Any

import pytest

from udom.config import load_settings, save_settings
from udom.ui import curses_screen
from udom.ui.screen import BufferScreen
from udom.ui.tint import OFF, TINT_CHOICES, TINTS, apply_tint, tint_name
from udom.ui.views.settings import run_settings_view
from udom.ui.world_theme import register_world_themes


def test_auto_follows_the_color_theme() -> None:
    assert tint_name("auto", "pipboy_green") == "moss"
    assert tint_name("auto", "high_contrast") == OFF
    assert tint_name("plum", "high_contrast") == "plum"
    assert tint_name("no such tint", "pipboy_green") == OFF
    register_world_themes(
        [
            {
                "universe_id": "sea",
                "visual_theme": {"name": "Sea", "inner_color": "cyan", "outer_color": "blue"},
            }
        ]
    )
    try:
        assert tint_name("auto", "world:sea") == "lagoon"
    finally:
        register_world_themes([])


@pytest.mark.parametrize("size", [(80, 25), (106, 30), (149, 39)])
def test_settings_go_through_the_tints_and_keep_the_choice(tmp_path, size) -> None:
    path = tmp_path / "settings.json"
    settings = load_settings(path)
    screen = BufferScreen(*size, keys=["B", "s", "ESC"])
    run_settings_view(screen, settings, path=path, local_models=[])
    assert load_settings(path)["background"] == TINT_CHOICES[1]
    assert "[B] Background" in screen.render_text()
    save_settings({**settings, "background": TINT_CHOICES[-1]}, path)
    again = load_settings(path)
    run_settings_view(BufferScreen(*size, keys=["B", "ESC"]), again, local_models=[])
    assert again["background"] == "auto"


def test_the_terminal_gets_its_own_background_back(monkeypatch) -> None:
    class _Window:
        def keypad(self, _flag: bool) -> None:
            pass

    for name, value in {
        "curs_set": 0,
        "set_escdelay": None,
        "mouseinterval": 0,
        "mousemask": (0, 0),
        "has_colors": False,
    }.items():
        monkeypatch.setattr(curses, name, lambda *_a, _v=value: _v)
    monkeypatch.setenv("TERM", "xterm-256color")
    sent: list[str] = []
    monkeypatch.setattr(
        curses_screen.CursesScreen, "_tell_terminal", lambda _self, codes: sent.append(codes)
    )
    screen: Any = curses_screen.CursesScreen(_Window())
    for _ in range(2):  # Each frame asks for it, but only a change is sent.
        apply_tint(screen, {"background": "plum"})
    screen.close()
    tints = [codes for codes in sent if "]11" in codes]
    assert tints == [f"\x1b]11;{TINTS['plum']}\x1b\\", "\x1b]111\x1b\\"]
