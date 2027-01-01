"""The in-game help: exact quest steps, the mark in the altar menu, and the GM's handbook."""

from __future__ import annotations

import json
import re

import pytest
from tests.gm.test_quests import _in_town, _stand_at
from tests.gods.test_prayer_and_laws import _sample_pantheon

from udom.ai.cli_backend import MAX_PROMPT_BYTES
from udom.ai.provider import AIRequest, AIResponse
from udom.engine.game import new_game
from udom.gm import handbook, quests
from udom.gm.chat import UI_CONTROLS_SUMMARY, _offline_reply, send_chat_message
from udom.gods.pantheon import convert_altar, desecrate_altar, gods_to_choose
from udom.rules.client import InProcessRules
from udom.ui.keymap import DEFAULT_KEYMAP, Keymap
from udom.ui.screen import BufferScreen
from udom.ui.views.altar import render_altar_menu

RULES = InProcessRules()


def _at_altar(kind: str):
    """Return a game with a quest of ``kind``, the hero on its altar, which the wrong god owns."""
    state, giver = _in_town(seed=13)
    state.pantheon = _sample_pantheon()
    quest = quests.offer(state, giver, RULES.define(), kind=kind)
    assert quest is not None
    spot = (quest["altar_level"], int(quest["altar_pos"][0]), int(quest["altar_pos"][1]))
    wrong = next(g for g in state.pantheon if g["id"] != quest["god_id"])
    assert convert_altar(state, wrong["id"], altar_pos=spot).ok
    _stand_at(state, *spot)
    return state, quest, wrong, spot


def test_consecrate_step_names_the_keys_the_god_and_the_present_owner() -> None:
    state, quest, wrong, spot = _at_altar("consecrate")
    keys = f"ress j, then c, then choose {quest['god_name']}."
    assert quests.next_step(state, quest) == f"P{keys} The altar now belongs to {wrong['name']}."

    assert desecrate_altar(state, wrong["id"], altar_pos=spot).ok
    assert quests.next_step(state, quest) == f"P{keys} The altar is shattered."

    _stand_at(state, spot[0], 1, 1)
    away = quests.next_step(state, quest)
    assert quest["altar_place"] in away and away.endswith(f"There p{keys}")


def test_sacrifice_step_wants_the_altar_back_first() -> None:
    state, quest, wrong, spot = _at_altar("sacrifice")
    step = quests.next_step(state, quest)
    assert step.startswith(f"Press j, then c, then choose {quest['god_name']}.")
    assert wrong["name"] in step and quest["item"] in step

    assert convert_altar(state, quest["god_id"], altar_pos=spot).ok
    assert "then c" not in quests.next_step(state, quest)


def test_the_altar_menu_marks_what_the_quest_wants() -> None:
    state, quest, wrong, _ = _at_altar("consecrate")

    def _marked(mode: str) -> list[str]:
        screen = BufferScreen(100, 30)
        render_altar_menu(screen, state, RULES.define(), wrong, mode=mode)
        return [ln for ln in screen.render_text().splitlines() if "← quest" in ln]

    (row,) = _marked("menu")
    assert "[c]" in row
    (row,) = _marked("convert")
    assert quest["god_name"] in row
    quest["status"] = "done"
    assert not _marked("menu") and not _marked("convert")


def test_every_page_is_found_and_filled_in() -> None:
    state, *_ = _at_altar("consecrate")
    for page in handbook.pages():
        assert page.words.search(page.title.lower()), page.title
        first = page.words.search(page.title.lower())
        assert first is not None
        found = handbook.look_up(state, RULES, first.group(), limit=9)
        text = next(t for t in found if t.startswith(page.title))
        assert not re.search(r"[{}]", text), page.title


def test_a_quest_question_brings_the_page_for_the_quests_kind() -> None:
    state, *_ = _at_altar("consecrate")

    def _titles(*asked: str) -> list[str]:
        return [t.split("\n")[0] for t in handbook.look_up(state, RULES, *asked)]

    assert _titles("why is my quest not done?")[:2] == ["Altars and favor", "Quests"]
    assert _titles("and why not?", "can I read this scroll?") == ["Reading, scrolls and books"]
    assert _titles("hello there") == []


@pytest.mark.parametrize("model", ["gemini-helium-low", "ollama:phi4-mini"])
def test_the_gm_gets_the_pages_and_the_keys_for_each_god(model: str) -> None:
    state, quest, wrong, _ = _at_altar("consecrate")
    state.offline_mode = False
    seen: list[AIRequest] = []

    class _Provider:
        async def generate(self, req: AIRequest) -> AIResponse:
            seen.append(req)
            data = {"reply": "Press j."}
            return AIResponse(data=data, raw="{}", model=req.model, latency_s=0.1)

    send_chat_message(
        state, "How do I consecrate the altar?", RULES, provider=_Provider(), model=model
    )
    prompt = seen[-1].prompt
    assert "Altars and favor" in prompt
    letter = next(k for k, g in gods_to_choose(state.pantheon, wrong["id"])
                  if g["id"] == quest["god_id"])
    keys = re.sub(r"\s", "", json.dumps({quest["god_name"]: f"j, c, {letter}"})[1:-1])
    assert keys in re.sub(r"\s", "", prompt)
    assert "interact_key_now" in prompt and "Turn to the altar" in prompt


def test_without_a_model_the_handbook_answers() -> None:
    state, quest, *_ = _at_altar("consecrate")
    reply = _offline_reply(state, "How do I finish my quest?", RULES)["reply"]
    assert quests.next_step(state, quest) in reply and "j, then c" in reply
    assert _offline_reply(state, "what are the keys?", RULES)["reply"] == UI_CONTROLS_SUMMARY


def test_the_real_question_about_the_chat_opens_its_page() -> None:
    state, *_ = _at_altar("consecrate")
    asked = "how do I swicth the GM chat layout?"
    page = handbook.look_up(state, RULES, asked)[0]
    assert page.startswith("The screen and the GM chat\n") and "The key \\ switches" in page
    assert _offline_reply(state, asked, RULES)["reply"] == page


def test_the_gm_knows_how_much_the_chat_keeps() -> None:
    page = handbook.look_up(new_game(RULES), RULES, "how long is the gm chat?")[0]
    assert "last 60 entries" in page and "500 messages" in page and "85% of that" in page


def test_the_texts_name_the_keys_that_work() -> None:
    named = set(re.findall(r"'(\S)'", UI_CONTROLS_SUMMARY))
    known = {k for keys in DEFAULT_KEYMAP.values() for k in keys}
    assert named <= known
    # Tab opens the menu and is spelled out.
    lacking = {a for a, keys in DEFAULT_KEYMAP.items() if keys and not named & set(keys)}
    assert lacking <= {"menu"}
    for page in handbook.pages():
        for key in re.findall(r"\(([^\w\s]|[A-Za-z])\)", page.text):
            assert key == "&" or not str(Keymap().resolve(key) or "move").startswith("move"), key


class _Scribe:
    def __init__(self) -> None:
        self.prompts: list[str] = []

    async def generate(self, req: AIRequest) -> AIResponse:
        self.prompts.append(req.prompt)
        return AIResponse(data={"reply": "ok"}, raw="", model="m", latency_s=0.0)


_EFREET = {
    "name": "Efreet's Sneeze",
    "effect": "flip",
    "text": "A spark makes the dice of {name} jump.",
    "rolls": ["lock"],
}


def test_what_a_world_stores_for_itself_stays_out_of_the_prompt() -> None:
    state = new_game(RULES, seed=3, offline_mode=False)
    state.world_concept |= {
        "premise": "The king is slain.",
        "sounds": {"cave": "x" * 150_000},
        "extra_monsters": [{"name": "Hidden Horror"}],
    }
    scribe = _Scribe()
    send_chat_message(state, "where am I?", RULES, provider=scribe)
    assert "The king is slain." in scribe.prompts[0]
    assert "xxxx" not in scribe.prompts[0] and "Hidden Horror" not in scribe.prompts[0]


def test_a_prompt_too_long_for_agy_loses_facts_but_not_the_question() -> None:
    state = new_game(RULES, seed=3, offline_mode=False)
    state.world_concept["epic"] = "\u0436" * 60_000
    scribe = _Scribe()
    send_chat_message(state, "what do I carry?", RULES, provider=scribe)
    prompt = scribe.prompts[0]
    assert len(prompt.encode()) <= MAX_PROMPT_BYTES
    assert '"left_out_for_space": ["world_concept"]' in prompt and '"inventory"' in prompt
    assert prompt.rstrip().endswith("what do I carry?\n\nReturn JSON matching `gm_chat`.")


def test_a_luck_trick_called_by_name_is_explained() -> None:
    state = new_game(RULES, seed=3)
    state.world_concept["luck_tricks"] = [_EFREET]
    for asked in ("tell me more about the efreet's sneeze", "what is the Efreet\u2019s Sneeze?"):
        found = handbook.look_up(state, RULES, asked)
        # The built-in trick "Sneeze" is not meant.
        assert [p.splitlines()[0] for p in found if p.startswith("Luck trick")] == [
            "Luck trick: Efreet's Sneeze"
        ]
        assert "upside down" in found[0] and "opening a lock" in found[0]
        assert "Efreet's Sneeze" in _offline_reply(state, asked, RULES)["reply"]
    assert not any(
        p.startswith("Luck trick") for p in handbook.look_up(state, RULES, "can armor rust?")
    )
