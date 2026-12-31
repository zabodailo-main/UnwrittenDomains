"""The GM jokes about a growling stomach and shouts when the hero is about to die of it."""

from __future__ import annotations

from typing import Any

from udom.engine.game import GameState, new_game, update_fov
from udom.engine.items import food_value
from udom.gm.narrator import GMNarrator, render_commentary_strip
from udom.rules.client import InProcessRules
from udom.ui.screen import BufferScreen
from udom.ui.views.gm_chat import _message_style


def _start() -> tuple[GameState, InProcessRules, GMNarrator]:
    rules = InProcessRules()
    state = new_game(rules, seed=41, offline_mode=True)
    update_fov(state, rules.define())
    narrator = GMNarrator()
    for _ in range(2):  # Whoever is in sight at the start comes first.
        narrator.observe(state, rules, stream_to_chat=True)
    return state, rules, narrator


def _with(state: GameState, turns: int, **needs: float) -> None:
    state.turn += turns
    state.player().state["needs"] = {"food": 100.0, "water": 100.0, "sleep": 100.0, **needs}


def _last(state: GameState) -> dict[str, Any]:
    return state.gm_chat_history[-1]


def test_a_new_need_gets_one_joke_with_advice() -> None:
    state, rules, narrator = _start()
    food = next(
        e.name for i in state.player().inventory if food_value(e := state.entities.require(i))
    )
    _with(state, 1, food=29)
    text = narrator.observe(state, rules, stream_to_chat=True) or ""
    assert f"Press q and eat: {food}." in text
    assert _message_style(_last(state))[1] == "yellow"
    _with(state, 1, food=25)
    assert "Press q" not in (narrator.observe(state, rules, stream_to_chat=True) or "")
    # After a meal, the next hunger is a new one.
    _with(state, 1)
    narrator.observe(state, rules, stream_to_chat=True)
    _with(state, 1, food=29)
    assert "Press q" in (narrator.observe(state, rules, stream_to_chat=True) or "")


def test_mortal_danger_is_red_and_repeated_until_it_ends() -> None:
    state, rules, narrator = _start()
    state.player().stats["hp"] = 10.0
    _with(state, 1, water=0, sleep=5)
    text = narrator.observe(state, rules, stream_to_chat=True) or ""
    assert "DYING OF THIRST" in text or "DRINK NOW" in text
    assert "about 40 turns to live" in text
    assert "waterskin" in text
    assert _message_style(_last(state))[1:] == ("red", True)
    screen = BufferScreen(80, 4)
    colors: list[str] = []
    put = screen.put
    screen.put = lambda x, y, t, c="white", **k: (colors.append(c), put(x, y, t, c, **k))[1]
    render_commentary_strip(screen, state, top=0, rows=3)
    assert set(colors) == {"red"}

    before = len(state.gm_chat_history)
    narrator.observe(state, rules, stream_to_chat=True)
    assert not any(m.get("alarm") for m in state.gm_chat_history[before:])
    _with(state, 15, water=0)
    narrator.observe(state, rules, stream_to_chat=True)
    assert _last(state).get("alarm")


def test_lack_of_sleep_is_serious_but_no_alarm() -> None:
    state, rules, narrator = _start()
    _with(state, 1, sleep=8)
    assert "Z" in (narrator.observe(state, rules, stream_to_chat=True) or "")
    assert not _last(state).get("alarm")
