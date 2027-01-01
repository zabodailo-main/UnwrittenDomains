"""The narrator's closing words on the death screen."""

from __future__ import annotations

import threading

import pytest
from tests.ui.gallery import sample_world

from udom.ai.budget import BudgetManager
from udom.ai.provider import AIRequest, AIResponse
from udom.engine.game import GameEngine
from udom.story.epilogue import Epilogue
from udom.ui.screen import BufferScreen
from udom.ui.views.death import render_death
from udom.ui.views.win import render_win

WORDS = " ".join(f"word{n}" for n in range(90))


class _Narrator:
    def __init__(self, data: object, off: bool = False) -> None:
        self.data, self.off = data, off
        self.calls: list[AIRequest] = []

    def role_is_off(self, role: str) -> bool:
        return self.off and role == "flavor"

    async def generate(self, req: AIRequest) -> AIResponse:
        self.calls.append(req)
        if isinstance(self.data, Exception):
            raise self.data
        return AIResponse(data=self.data, raw="", model="m", latency_s=0.0)


def _dead():
    _, state, _ = sample_world()
    state.offline_mode = False
    state.alive, state.cause_of_death = False, "Bitten by a cave rat"
    return state


@pytest.mark.parametrize("size", [(80, 25), (106, 30), (155, 42)])
def test_the_whole_epilogue_stands_on_the_grave(size: tuple[int, int]) -> None:
    state, budget = _dead(), BudgetManager()
    narrator = _Narrator({"title": "Teeth in the Dark", "epilogue": WORDS})
    end = Epilogue(narrator, budget)
    end.start(state)
    assert end.thread is not None
    end.thread.join()
    assert "Bitten by a cave rat" in narrator.calls[0].prompt and budget.used["flavor"] == 1
    screen = BufferScreen(*size)
    render_death(screen, state, epilogue=end)
    text = screen.render_text()
    assert "Teeth in the Dark" in text and "word0 " in text and "word89" in text
    assert "Bitten by a cave rat" in text and ". T" in text


@pytest.mark.parametrize(
    ("data", "off", "offline"),
    [({"epilogue": WORDS}, True, False), ({"epilogue": WORDS}, False, True)],
)
def test_no_call_when_the_narrator_is_off_or_offline(data: dict, off: bool, offline: bool) -> None:
    state, narrator = _dead(), _Narrator(data, off)
    state.offline_mode = offline
    end = Epilogue(narrator, None)
    end.start(state)
    assert not narrator.calls and not end.pending


@pytest.mark.parametrize("data", [RuntimeError("down"), None, {"epilogue": "x" * 5000}])
def test_a_failed_epilogue_leaves_the_grave_as_it_was(data: object) -> None:
    state = _dead()
    plain, after = BufferScreen(106, 30), BufferScreen(106, 30)
    render_death(plain, state)
    end = Epilogue(_Narrator(data), None)
    end.start(state)
    assert end.thread is not None
    end.thread.join()
    render_death(after, state, epilogue=end)
    assert after.render_text() == plain.render_text()


@pytest.mark.parametrize("narrator_on", [True, False])
def test_a_hero_who_dies_gets_an_epilogue(narrator_on: bool) -> None:
    rules, state, budget = sample_world()
    state.alive = False
    narrator = _Narrator({"title": "Teeth", "epilogue": WORDS})
    screen = BufferScreen(106, 30, ["ENTER"])
    engine = GameEngine(state, rules, screen, ai_provider=narrator, budget=budget)
    engine.settings["gm_narrator_ai"] = narrator_on
    engine._run_loop()
    for thread in threading.enumerate():
        if thread.name == "udom-epilogue":
            thread.join()
    assert "HERE LIES" in screen.render_text()
    assert [r.kind for r in narrator.calls] == ["epilogue"] * narrator_on


def test_a_winner_sees_the_victory_until_a_closing_key() -> None:
    rules, state, budget = sample_world()
    state.won, state.alive = True, False
    narrator = _Narrator({"title": "Beyond", "epilogue": WORDS})
    screen = BufferScreen(106, 30, ["f", "UP", "ENTER", "x"])
    engine = GameEngine(state, rules, screen, ai_provider=narrator, budget=budget)
    engine._run_loop()
    for thread in threading.enumerate():
        if thread.name == "udom-epilogue":
            thread.join()
    text = screen.render_text()
    assert "Hall of Legends" in text and "HERE LIES" not in text
    assert screen.get_key() == "x"
    prompt = narrator.calls[0].prompt
    assert "has won the game" in prompt and "has died" not in prompt


@pytest.mark.parametrize("size", [(80, 25), (106, 30), (149, 39)])
def test_the_whole_epilogue_stands_under_the_fireworks(size: tuple[int, int]) -> None:
    state, end = _dead(), Epilogue(_Narrator({"title": "Beyond", "epilogue": WORDS}), None)
    end.start(state)
    assert end.thread is not None
    end.thread.join()
    pictures = []
    for tick in range(12):
        screen = BufferScreen(*size)
        render_win(screen, state, tick=tick, epilogue=end)
        pictures.append(screen.render_text())
        assert "Beyond" in pictures[-1] and "word89" in pictures[-1]
    assert len(set(pictures)) == len(pictures)
