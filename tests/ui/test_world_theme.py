"""Visual themes that generated universes bring along."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from udom.config import load_settings
from udom.ui.deco import (
    all_deco_themes,
    get_active_deco,
    resolve_world_deco,
    set_active_deco,
    validate_deco_aesthetics,
)
from udom.ui.screen import BufferScreen
from udom.ui.themes import DEFAULT_THEME, THEMES, all_themes, map_color_for_theme, theme_label
from udom.ui.views.frame import render_fairy_frame
from udom.ui.world_theme import (
    BASE_COLORS,
    FRAME_STYLES,
    MOTIONS,
    comet_cells,
    fallback_visual_theme,
    luminance,
    normalize_visual_theme,
    register_world_themes,
    spec_rgb,
    world_theme,
)

CONCEPT = {
    "name": "Antagarich",
    "aesthetic": {"palette": ["yellow", "blue"], "motif": "castle banner"},
}


@pytest.fixture(autouse=True)
def _clean_registry() -> Iterator[None]:
    before = get_active_deco()
    yield
    register_world_themes([])
    set_active_deco(before)


def _offer(theme: Any, uid: str = "antagarich") -> str:
    register_world_themes([{"universe_id": uid, "visual_theme": theme}])
    return f"world:{uid}"


@pytest.mark.parametrize("motion", MOTIONS)
@pytest.mark.parametrize("frame", FRAME_STYLES)
def test_every_frame_and_motion_draws_a_sound_border(frame: str, motion: str) -> None:
    theme_id = _offer({**fallback_visual_theme(CONCEPT, 3), "frame": frame, "motion": motion})
    report = validate_deco_aesthetics(resolve_world_deco(setting=theme_id))
    assert report.ok, report.issues
    theme = world_theme(theme_id)
    assert theme is not None
    for length in (1, 25, 80):
        frames = [comet_cells(theme, length, tick) for tick in range(60)]
        assert all(0 <= at < length for cells in frames for at, _ in cells)
        assert any(a != b for a, b in zip(frames, frames[1:], strict=False)) or length == 1


def test_worlds_without_ai_get_sound_and_different_themes() -> None:
    looks = set()
    for seed in range(40):
        theme_id = _offer(fallback_visual_theme({**CONCEPT, "name": f"World {seed}"}, seed))
        report = validate_deco_aesthetics(resolve_world_deco(color_theme=theme_id))
        assert report.ok, (seed, report.issues)
        theme = world_theme(theme_id)
        assert theme is not None and len(set(theme.crest)) > 1 and len(set(theme.hud)) > 1
        looks.add((theme.frame, theme.motion, theme.band))
    assert len(looks) > 30


def test_colors_stay_readable_distinct_and_meaningful() -> None:
    dark = dict.fromkeys(BASE_COLORS, "#101030")
    theme = world_theme(_offer({**fallback_visual_theme(CONCEPT, 1), "colors": dark}))
    assert theme is not None
    shades = [theme.color_map[name] for name in BASE_COLORS]
    assert len(set(shades)) == len(BASE_COLORS)
    assert all(luminance(spec_rgb(shade)) > 0.12 for shade in theme.color_map.values())
    red, green = spec_rgb(theme.color_map["red"]), spec_rgb(theme.color_map["green"])
    assert red[0] > max(red[1:]) and green[1] > max(green[0], green[2])


def test_hostile_theme_data_is_replaced_piece_by_piece() -> None:
    raw = {
        "name": "Evil\x1b[2J" + "x" * 90,
        "colors": {"red": "javascript", "blue": 7, "white": "#fefefe"},
        "inner_color": "cyan",
        "outer_color": "cyan",
        "frame": ["heavy"],
        "motion": {},
        "speed": None,
        "band": "\x1b[31m界🙂",
        "side": "----------",
        "crest": [["ok", "\x1b", "ok"]],
        "hud": ["same", "same"],
    }
    checked = normalize_visual_theme(raw, CONCEPT, 5)
    spare = fallback_visual_theme(CONCEPT, 5)
    assert checked is not None
    assert checked["colors"]["white"] == "#fefefe"
    assert "\x1b" not in json.dumps(checked, ensure_ascii=False) and len(checked["name"]) <= 20
    for key in ("inner_color", "outer_color", "frame", "motion", "band", "side", "crest", "hud"):
        assert checked[key] == spare[key], key
    assert validate_deco_aesthetics(resolve_world_deco(setting=_offer(raw))).ok
    register_world_themes(
        [{"universe_id": "../x", "visual_theme": raw}, {"universe_id": "old"}, {}]
    )
    assert all_themes() == THEMES


def test_theme_is_offered_but_not_chosen_and_may_disappear(tmp_path: Path) -> None:
    theme_id = _offer({**fallback_visual_theme(CONCEPT, 2), "name": "Erathian Gold"})
    assert all_themes() == (*THEMES, theme_id)
    assert all_deco_themes()[-1] == theme_id
    assert theme_label(theme_id) == "Erathian Gold"
    path = tmp_path / "settings.json"
    assert load_settings(path)["theme"] == DEFAULT_THEME

    path.write_text(json.dumps({"theme": theme_id, "deco_theme": theme_id}), encoding="utf-8")
    assert load_settings(path)["theme"] == theme_id
    register_world_themes([])
    assert theme_label(theme_id) == theme_label(DEFAULT_THEME)
    assert map_color_for_theme("green", theme_id) == map_color_for_theme("green", DEFAULT_THEME)
    assert resolve_world_deco(setting=theme_id, color_theme=theme_id) == resolve_world_deco(
        color_theme=DEFAULT_THEME
    )


@pytest.mark.parametrize(("w", "h"), [(80, 25), (106, 30), (149, 39)])
def test_crest_and_text_area_fit(w: int, h: int) -> None:
    set_active_deco(resolve_world_deco(setting=_offer(fallback_visual_theme(CONCEPT, 4))))
    pictures = []
    for tick in range(4):
        screen = BufferScreen(w, h)
        box = render_fairy_frame(screen, "Inventory", tick=tick, show_crest=True)
        rows = screen.render_text().splitlines()
        assert not any(row[box.left : box.left + box.width].strip() for row in rows[7 : h - 4])
        pictures.append("\n".join(row[2:-2] for row in rows[3:6]))
    assert len(set(pictures)) > 1
