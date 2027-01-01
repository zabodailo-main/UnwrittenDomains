"""Tests for AI content in another language than English."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.gm.test_autopilot import RDEF, ROOM, _add, _engine

from udom.ai.language import content_language, set_content_language
from udom.ai.prompts import load_prompt, render_prompt
from udom.config import load_settings
from udom.engine.universe import slugify_universe_id
from udom.gm.autopilot import parse_order
from udom.ui.screen import BufferScreen
from udom.ui.views.settings import render_settings, run_settings_view


@pytest.fixture(autouse=True)
def _back_to_english() -> Iterator[None]:
    yield
    set_content_language("en")


def test_only_prompts_for_texts_ask_for_russian() -> None:
    assert render_prompt("dialogue_turn") == load_prompt("dialogue_turn")
    set_content_language("ru")
    assert "Russian" in render_prompt("dialogue_turn")
    assert "`domain` and `alignment`" in render_prompt("pantheon")
    for english in ("gm_order", "illustration_sheet", "place_sounds", "theme_ideas"):
        assert render_prompt(english) == load_prompt(english)
    set_content_language("xx")
    assert content_language() == "en"


@pytest.mark.parametrize("size", [(80, 25), (106, 30), (149, 39)])
def test_language_is_chosen_in_the_settings_and_kept(size: tuple[int, int], tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    screen = BufferScreen(*size, keys=["w", "s", "ESC"])
    settings = run_settings_view(screen, load_settings(path), path=path, local_models=[])
    render_settings(screen, settings, None)
    assert "AI Writes In  : Russian" in screen.render_text()
    assert content_language() == "ru"
    assert load_settings(path)["content_language"] == "ru"


def test_russian_names_work_in_file_names_and_orders() -> None:
    assert slugify_universe_id("Шёпот Щита") == "shepot_shchita"
    assert slugify_universe_id("Iron Atoll") == "iron_atoll"
    engine = _engine(ROOM)
    axe = _add(engine, "item", "hand_axe", 3, 2)
    axe.name = "Ржавый Топор"
    order = parse_order(engine.state, RDEF, "take the топор")
    assert order is not None and order.entity_id == axe.id
