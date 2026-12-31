"""The dialog screen: layout, keys, costs, and what reaches the chat and the AI."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest
from tests.gm.test_illustrations import _Provider as _Painter
from tests.gm.test_quests import _beside, _give, _in_town
from tests.ui.gallery import TALK, sample_world

from udom.ai.provider import AIRequest, AIResponse
from udom.engine.entities import Entity
from udom.engine.game import GameEngine, GameState
from udom.engine.save import deserialize_state, serialize_state
from udom.gm import quests, roles
from udom.gm.dialogue import FAREWELL, Line
from udom.gm.illustrator import Illustrator, hero_subject
from udom.rules.client import InProcessRules
from udom.ui.line_edit import LineEditor
from udom.ui.screen import BufferScreen
from udom.ui.views.dialogue import _HERO_ICON, _NPC_ICON, Talk, render_dialogue

RULES = InProcessRules()


class _Talker:
    """Answers every line and keeps the prompts."""

    def __init__(self, **data: Any) -> None:
        self.data = {"reply": "The relay hums.", "topics": ["Why does it hum?"], **data}
        self.prompts: list[str] = []

    async def generate(self, req: AIRequest) -> AIResponse:
        self.prompts.append(req.prompt)
        return AIResponse(data=self.data, raw="", model="m", latency_s=0.0)


class _Screen(BufferScreen):
    """Keeps every finished picture."""

    def __init__(self, *keys: str, width: int = 120, height: int = 30) -> None:
        super().__init__(width, height, keys=keys)
        self.seen: list[str] = []

    def refresh(self) -> None:
        super().refresh()
        self.seen.append(self.render_text())


def _engine(
    tmp_path: Path, *keys: str, provider: Any = None, **size: int
) -> tuple[GameEngine, GameState, Entity, _Screen]:
    state, npc = _in_town()
    _beside(state, npc)
    state.offline_mode = provider is None
    screen = _Screen(*keys, **size)
    art = Illustrator(None, gallery_dir=tmp_path)
    engine = GameEngine(state, RULES, screen, ai_provider=provider, illustrator=art)
    return engine, state, npc, screen


def _dialogue(state: GameState) -> list[tuple[str, str]]:
    return [(m["role"], m["text"]) for m in state.gm_chat_history if m["kind"] == "dialogue"]


@pytest.mark.parametrize(("w", "h"), [(80, 25), (120, 30), (154, 41), (220, 60)])
def test_the_npc_speaks_on_the_left_and_the_hero_on_the_right(w: int, h: int) -> None:
    _, state, _ = sample_world()
    screen = BufferScreen(w, h)
    render_dialogue(screen, state, Talk("Caleb", "Wanderer", TALK[:1]), LineEditor())
    rows = screen.render_text().split("\n")

    # The bubble closes around the words, and its tip points at the portrait.
    at = next(y for y, row in enumerate(rows) if "What brings you to me?" in row)
    x, end = rows[at].index("< A new face"), rows[at].index("to me? │") + len("to me? ")
    assert rows[at - 1][x : end + 1].startswith("╭─ Caleb ─") and rows[at - 1][end] == "╮"
    assert rows[at + 1][x : end + 1] == f"╰{'─' * (end - x - 1)}╯"
    assert min(row.index(_NPC_ICON[0].strip()) for row in rows if ".---." in row) < w // 2

    choices = [next(row for row in rows if f"[{n}] " in row) for n in range(1, 6)]
    assert len({row.index(f"[{n}]") for n, row in enumerate(choices, 1)}) == 1
    hero = next(row for row in rows if _HERO_ICON[5] in row)
    tip = next(row.index(" > ", row.index("] ")) for row in choices if " > " in row)
    assert hero.index(_HERO_ICON[5]) > tip


@pytest.mark.parametrize(("w", "h"), [(80, 25), (170, 46), (220, 40)])
def test_the_scrollbar_stands_at_the_frame(w: int, h: int) -> None:
    _, state, _ = sample_world()
    screen = BufferScreen(w, h)
    render_dialogue(screen, state, Talk("Caleb", "Wanderer", TALK * 4), LineEditor())
    bars = [row.rindex("█") for row in screen.render_text().split("\n") if "█" in row]
    assert bars and set(bars) == {w - 3}


def test_typing_moves_the_bubble_only_once() -> None:
    _, state, _ = sample_world()
    screen, editor = BufferScreen(130, 40), LineEditor()
    edges = []
    for _n in range(90):
        render_dialogue(screen, state, Talk("Caleb", "Wanderer", TALK[:1]), editor)
        row = next(r for r in screen.render_text().split("\n") if "╭─ Wanderer" in r)
        edges.append((row.index("╭─ Wanderer"), row.rindex("╮")))
        editor.insert("a")
    assert len(set(edges)) == 2 and len({right for _, right in edges}) == 1


def test_an_old_line_is_never_cut_at_the_top_until_the_player_scrolls() -> None:
    _, state, _ = sample_world()
    talk = Talk("Caleb", "Wanderer", [*TALK, *TALK])
    screen = BufferScreen(80, 25)
    assert render_dialogue(screen, state, talk, LineEditor()) > 0
    first = next(r for r in screen.render_text().split("\n")[1:] if r[2:-4].strip())
    assert "╭─ " in first or first[2:-4].strip() in {_NPC_ICON[0].strip(), _HERO_ICON[0].strip()}
    talk.scroll = 999
    render_dialogue(screen, state, talk, LineEditor())
    assert "What brings you to me?" in screen.render_text() and talk.scroll < 999


def test_a_talk_goes_to_the_chat_and_every_answer_knows_what_was_said(tmp_path: Path) -> None:
    provider = _Talker(memory_note="Asked about the relay.")
    keys = (*"Relay?", "ENTER", "1", "ESC")
    engine, state, npc, screen = _engine(tmp_path, *keys, provider=provider)
    assert engine.handle_player_key("j") > 0

    hero = state.player().name
    spoken = _dialogue(state)
    assert spoken[0][0] == "npc"
    assert spoken[1:] == [
        ("hero", f"{hero}: Relay?"),
        ("npc", f"{npc.name}: The relay hums."),
        ("hero", f"{hero}: Why does it hum?"),
        ("npc", f"{npc.name}: The relay hums."),
    ]
    assert {m["npc"] for m in state.gm_chat_history if m["kind"] == "dialogue"} == {npc.id}
    assert "(it starts now)" not in provider.prompts[1]
    assert "Player: Relay?\n" in provider.prompts[1]
    assert "[1] Why does it hum?" in screen.seen[-1] and "[2] Farewell." in screen.seen[-1]

    # The person remembers the hero after a reload.
    again = deserialize_state(serialize_state(state)).entities.require(npc.id)
    assert again.state["dialogue"]["memory"] == ["Asked about the relay."]


def test_leaving_without_a_word_costs_nothing(tmp_path: Path) -> None:
    engine, state, _, _ = _engine(tmp_path, *"never mind", "ESC")
    before = len(state.messages)
    assert engine.handle_player_key("j") == 0
    assert not _dialogue(state) and len(state.messages) == before


def test_farewell_ends_the_talk_without_ai(tmp_path: Path) -> None:
    provider = _Talker()
    engine, state, _, screen = _engine(tmp_path, "UP", "ENTER", "x", provider=provider)
    assert engine.handle_player_key("j") > 0
    assert not provider.prompts
    assert _dialogue(state)[1][1].endswith(FAREWELL)
    assert "[any key] leave" in screen.seen[-1]


def test_quests_are_given_and_settled_in_the_dialog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine, state, npc, screen = _engine(tmp_path, "2", "ESC")
    monkeypatch.setitem(roles.WORK, roles.role_of(npc, RULES.define()), ("deliver",))
    assert engine.handle_player_key("j") > 0
    quest = quests.open_quests(state)[0]
    assert quest["from_id"] == npc.id and "* Quest from" in screen.seen[-1]
    assert sum("Quest from" in m["text"] for m in state.gm_chat_history) == 1

    # The recipient takes the item before the hero says anything.
    _give(state, quest)
    _beside(state, state.entities.require(quest["to_id"]))
    engine.screen = later = _Screen("ESC")
    assert engine.handle_player_key("j") > 0
    assert quest["status"] == "done"
    assert "kept their word" in later.seen[0] and "* Quest done:" in later.seen[0]


def test_the_trade_opens_from_the_talk_and_the_talk_goes_on(tmp_path: Path) -> None:
    engine, _, npc, screen = _engine(tmp_path, "b", "1", "ESC", "ESC")
    npc.tags = {*npc.tags, "merchant"}
    engine.handle_player_key("j")
    trade = next(n for n, seen in enumerate(screen.seen) if "[Buy]" in seen)
    assert "What do you sell?" in screen.seen[trade - 1]
    assert "Take a look, and take your time" in screen.seen[-1]


def test_tab_turns_to_the_next_person_until_something_is_said(tmp_path: Path) -> None:
    engine, state, npc, screen = _engine(tmp_path, "TAB", "ESC")
    lid, x, y = state.player().pos or ("", 0, 0)
    level = state.levels[lid]
    spot = next(
        (x + dx, y + dy)
        for dx in (-1, 0, 1)
        for dy in (-1, 0, 1)
        if level.in_bounds(x + dx, y + dy)
        and state.entities.actor_at(lid, x + dx, y + dy) is None
    )
    state.entities.create("actor", "Zed the Cook", "@", "white", pos=(lid, *spot))
    names = {e.name for e in engine._people_nearby()}
    assert engine.handle_player_key("j") == 0
    told = [next(n for n in names if f"Talking to {n}" in text) for text in screen.seen[:2]]
    assert len(set(told)) == 2 and npc.name in names


def test_a_note_is_shown_once() -> None:
    from udom.gm.dialogue import DialogueResponse
    from udom.ui.views.dialogue import run_dialogue

    _, state, _ = sample_world()
    npc = state.entities.create("actor", "Ann", "@", "white", pos=state.player().pos)
    told: list[Line] = []
    answer = DialogueResponse("e:1", "Ann", "Hm.", notes=["Quest: go north."])
    screen = _Screen("1", "1", "ESC")
    end = run_dialogue(
        screen, state, npc, [Line("npc", "Yes?")], lambda _t, _s: answer, tell=told.extend
    )
    assert end == "talked"
    assert [line.who for line in told] == ["npc", "hero", "npc", "note", "hero", "npc"]


def test_the_hero_gets_an_own_portrait_that_is_drawn_once(tmp_path: Path) -> None:
    _, state, _ = sample_world()
    rdef = RULES.define()
    painter = _Painter()
    art = Illustrator(painter, gallery_dir=tmp_path)
    subject = hero_subject(state)
    chat = len(state.gm_chat_history)
    assert art.portrait(state, rdef, subject, own=True, draw=False) is None
    assert not art.pending
    assert art.portrait(state, rdef, subject, own=True) is None and art.pending
    deadline = time.monotonic() + 10
    while art.pending and time.monotonic() < deadline:
        art.collect(state)
        time.sleep(0.01)
    assert art.portrait(state, rdef, subject, own=True) is not None
    assert not art.pending and len(painter.prompts) == 1
    assert "head and shoulders portrait" in painter.prompts[0]
    assert len(state.gm_chat_history) == chat

    art.request(state, rdef, "me")
    assert state.gm_chat_history[-1]["text"].startswith(
        f"Illustration: {subject.split(':')[0]}"
    )


@pytest.mark.parametrize(("w", "h"), [(180, 45), (200, 50)])
def test_full_size_character_portraits_flank_the_conversation(w: int, h: int) -> None:
    import base64

    _, state, _ = sample_world()
    npc_rgb = base64.b64encode(bytes([60, 200, 90] * (64 * 64))).decode("ascii")
    hero_rgb = base64.b64encode(bytes([80, 170, 240] * (64 * 64))).decode("ascii")
    portraits = (
        {"w": 64, "h": 64, "pixel_aspect": 1, "rgb": npc_rgb},
        {"w": 64, "h": 64, "pixel_aspect": 1, "rgb": hero_rgb},
    )
    talk = Talk("Deacon", "Wanderer", TALK * 3)
    s0 = BufferScreen(w, h)
    limit = render_dialogue(s0, state, talk, LineEditor(), portraits=portraits)
    assert limit > 0
    rows = s0.render_text().split("\n")

    # Bubble bounds in the center column.
    bubble_left = min(r.index("╭─ ") for r in rows if "╭─ " in r)
    bubble_right = max(r.rindex("╮") for r in rows if "╮" in r)

    # Full-size NPC portrait strictly left of bubbles, Hero portrait strictly right & left of bar.
    left_art_rows = [
        y for y in range(2, h - 2) if rows[y][3:bubble_left].count("█") >= 40
    ]
    right_art_rows = [
        y for y in range(2, h - 2) if rows[y][bubble_right + 1 : w - 3].count("█") >= 40
    ]
    assert len(left_art_rows) >= 20
    assert len(right_art_rows) >= 20

    # Each character's nameplate appears once right below its anchored portrait.
    left_names = [
        y for y in range(2, h - 2) if "Deacon" in rows[y][3:bubble_left]
    ]
    right_names = [
        y for y in range(2, h - 2) if "Wanderer" in rows[y][bubble_right + 1 : w - 3]
    ]
    assert left_names == [left_art_rows[-1] + 1]
    assert right_names == [right_art_rows[-1] + 1]

    # Scrollbar stays at w - 3 with a clean gap from the Hero portrait.
    assert any(r[w - 3] == "█" for r in rows[2 : h - 2])
    assert all(r[w - 4] == " " for r in rows[2 : h - 2])

    # Scrolling changes the center chat while keeping both flanking portraits anchored.
    talk.scroll = 10
    s1 = BufferScreen(w, h)
    render_dialogue(s1, state, talk, LineEditor(), portraits=portraits)
    rows1 = s1.render_text().split("\n")
    assert [r[bubble_left : bubble_right + 1] for r in rows[3 : h - 3]] != [
        r[bubble_left : bubble_right + 1] for r in rows1[3 : h - 3]
    ]
    assert [r[3:bubble_left] for r in rows[3 : h - 3]] == [
        r[3:bubble_left] for r in rows1[3 : h - 3]
    ]
    assert [r[bubble_right + 1 : w - 3] for r in rows[3 : h - 3]] == [
        r[bubble_right + 1 : w - 3] for r in rows1[3 : h - 3]
    ]


def test_a_merchant_looks_the_same_in_chat_talk_and_trade(tmp_path: Path) -> None:
    from tests.gm.test_picture_library import _unique

    _, state, _ = sample_world()
    here = state.player().pos
    ivor = state.entities.create("actor", "Ivor the Merchant", "t", "red", pos=here)
    ivor.tags.add("merchant")
    engine = GameEngine(state, RULES, BufferScreen(100, 30))
    art = engine.illustrator = Illustrator(None, gallery_dir=tmp_path)
    for name, letter in (("Merchant", "m"), ("Corvin the Merchant", "c")):
        about = {"name": name, "desc": "", "group": "other", "type": ""}
        art._library.add(_unique(letter, "red"), {**about, "key": name.lower()})
    assert art._show_borrowed(state, ivor.name, loose=True)
    shown = state.gm_chat_history[-1]["art"]
    assert engine._portraits(ivor)()[0] == shown
    assert engine._merchant_picture(ivor)[0] == shown
