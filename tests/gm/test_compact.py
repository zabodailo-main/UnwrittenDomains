"""The prompts for the Game Master stay within the window of a local model."""

from __future__ import annotations

import pytest

from udom.ai import language
from udom.ai.provider import AIRequest, AIResponse
from udom.engine.game import GameState, new_game
from udom.gm.adjudicator import adjudicate_action
from udom.gm.chat import send_chat_message
from udom.gm.compact import WINDOW_TOKENS, pack_lines, prompt_limit
from udom.gm.context import pack_gm_context
from udom.gm.dialogue import run_dialogue_turn
from udom.gm.narrator import clip_prose
from udom.rules.client import InProcessRules

RULES = InProcessRules()
MODELS = ("gemini-helium-low", "ollama:gemma4:12b")


class _Scribe:
    def __init__(self) -> None:
        self.prompts: list[str] = []

    async def generate(self, req: AIRequest) -> AIResponse:
        self.prompts.append(req.prompt)
        return AIResponse(data={"reply": "ok"}, raw="", model="m", latency_s=0.0)


def _hoarder(things: int = 300) -> GameState:
    """Return a game whose hero carries many different things and has talked a lot."""
    state = new_game(RULES, seed=3, offline_mode=False)
    hero = state.player()
    for n in range(things):
        item = state.entities.create("item", f"Odd Relic {n}", "*", "grey", stats={"armor": n})
        hero.inventory.append(item.id)
    gem = state.entities.create("item", "Moonlit Opal", "*", "grey", stats={"armor": 7})
    hero.inventory.append(gem.id)
    for n in range(12):
        state.gm_chat_history.append(
            {"role": "gm", "kind": "chat", "text": f"Tale {n}. " + "word " * 700}
        )
    return state


@pytest.mark.parametrize("model", MODELS)
@pytest.mark.parametrize("god", [False, True])
def test_a_long_game_fits_and_keeps_the_question(model: str, god: bool) -> None:
    state, scribe = _hoarder(), _Scribe()
    state.god_mode = god
    send_chat_message(state, "what is my moonlit opal good for?", RULES, provider=scribe,
                      model=model)  # fmt: skip
    prompt = scribe.prompts[-1]
    assert len(prompt.encode()) <= prompt_limit()
    assert prompt.rstrip().endswith("opal good for?\n\nReturn JSON matching `gm_chat`.")
    assert ": Moonlit Opal (" in prompt  # What is asked about keeps its stats.
    assert '"player"' in prompt


def test_free_actions_and_talks_fit_too() -> None:
    state, scribe = _hoarder(), _Scribe()
    adjudicate_action(state, "I climb the wall", RULES, provider=scribe)
    run_dialogue_turn(state, "e:1", "Harlan", "Nice weather", RULES, provider=scribe)
    assert len(scribe.prompts) == 2
    assert all(len(p.encode()) <= prompt_limit() for p in scribe.prompts)


def test_russian_answers_get_more_of_the_window(monkeypatch: pytest.MonkeyPatch) -> None:
    usual = prompt_limit()
    monkeypatch.setattr(language, "_current", "Russian")
    assert prompt_limit() < usual < WINDOW_TOKENS * 4


def test_equal_things_share_a_line_with_their_count() -> None:
    state = new_game(RULES, seed=3)
    hero = state.player()
    hero.inventory.clear()
    hero.equipment.clear()
    for qty in (5, 2):
        coin = state.entities.create("item", "Odd Token", "*", "grey")
        coin.qty = qty
        hero.inventory.append(coin.id)
    first = hero.inventory[0]
    (line,) = pack_lines(state, pack_gm_context(state, RULES)["inventory"])
    assert line.startswith(f"{first}: Odd Token x7")


def test_long_prose_ends_with_a_sentence() -> None:
    assert clip_prose("Wax drips. The stairs are at your feet, so climb out", 30) == "Wax drips."
    assert clip_prose("a sling (Dmg 6.5) and a very long way", 24) == "a sling (Dmg 6.5)..."
    assert clip_prose("Short.", 30) == "Short."


def _gear_game() -> GameState:
    """Return a game whose pack holds plenty of trifles first and much gear behind them."""
    state = new_game(RULES, seed=3, offline_mode=False)
    hero = state.player()
    for n in range(90):
        item = state.entities.create(
            "item", f"Tin of Stew {n}", "%", "grey", stats={"heal_hp": n + 1, "value": 5}
        )
        hero.inventory.append(item.id)
    for n in range(50):
        helm = state.entities.create(
            "item", f"Crest {n}", "[", "grey", stats={"armor": n + 1, "dex_bonus": 2, "value": 90}
        )
        helm.state["slot"] = "head"
        hero.inventory.append(helm.id)
    return state


@pytest.mark.parametrize("model", MODELS)
def test_gear_keeps_its_stats_when_the_talk_is_about_gear(model: str) -> None:
    state, scribe = _gear_game(), _Scribe()
    for words in ("equip something for stealth", "yes, do it"):
        send_chat_message(state, words, RULES, provider=scribe, model=model, can_walk=True)
        prompt = scribe.prompts[-1]
        assert len(prompt.encode()) <= prompt_limit()
        assert all(f": Crest {n} (head, +{n + 1} Arm" in prompt for n in range(50))
