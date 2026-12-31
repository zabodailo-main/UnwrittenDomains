"""Tests for docked split-pane GM chat and periodic/event-driven GM sensory narrator."""

from __future__ import annotations

import threading
import time
from typing import Any

from udom.ai.budget import BudgetManager
from udom.ai.provider import AIRequest, AIResponse
from udom.config import ROOMY_MAP_PANE_WIDTH
from udom.engine.game import GameEngine, new_game, update_fov
from udom.gm.narrator import (
    AI_COOLDOWN_TURNS,
    PERIODIC_INTERVAL_TURNS,
    VICTORY_AI_COOLDOWN_TURNS,
    GMNarrator,
    build_tactical_advice,
    render_commentary_strip,
    sanitize_ai_prose,
    select_gm_border,
)
from udom.rules.client import InProcessRules
from udom.ui.screen import BufferScreen
from udom.ui.views.gm_chat import compute_chat_layout, render_gm_chat


def test_docked_chat_shows_map_and_chat_at_80x25_and_130x35() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=41, offline_mode=True)
    update_fov(state, rules.define())

    mode_small, _, _ = compute_chat_layout(80, 25)
    assert mode_small == "bottom"
    scr_small = BufferScreen(80, 25)
    render_gm_chat(scr_small, state, rules, model="offline")
    txt_small = scr_small.render_text()
    assert "@" in txt_small
    assert "Game Master" in txt_small
    assert "[GAMER]" in txt_small
    assert "GM CHAT" in txt_small

    mode_wide, _, _ = compute_chat_layout(130, 35)
    assert mode_wide == "side"
    scr_wide = BufferScreen(130, 35)
    render_gm_chat(scr_wide, state, rules, model="offline")
    txt_wide = scr_wide.render_text()
    assert "@" in txt_wide
    assert "Game Master" in txt_wide
    assert "HP:" in txt_wide  # left pane keeps status HUD visible on wide screens
    assert "GM Session" in txt_wide
    assert "Welcome to" in txt_wide  # The log stands in the chat.
    assert "[M] history" not in txt_wide
    assert "[/] chat" not in txt_wide  # bottom GM section removed when big GM chat is open


def test_narrator_triggers_for_enemy_npc_level_and_periodic() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=45, offline_mode=True)
    lvl = state.current_level()
    player = state.player()
    px, py = player.pos[1], player.pos[2]
    narrator = GMNarrator()

    update_fov(state, rules.define())
    # Initial observation -> level_enter commentary.
    c0 = narrator.observe(state, rules)
    assert c0 is not None
    assert lvl.name in c0

    # Spawn a visible hostile undead enemy -> enemy_spotted sensory commentary.
    state.entities.create(
        "actor",
        "Crypt Skeleton",
        "s",
        "white",
        pos=(lvl.id, px + 1, py),
        tags={"undead"},
        faction="hostile",
    )
    lvl.visible.add((px + 1, py))
    c1 = narrator.observe(state, rules)
    assert c1 is not None
    assert "Crypt Skeleton" in c1
    assert "bone" in c1.lower() or "dust" in c1.lower()

    # Same actor on next turn should NOT re-trigger.
    assert narrator.observe(state, rules) is None

    # Spawn a visible peaceful NPC -> npc_spotted commentary.
    state.entities.create(
        "actor",
        "Elder Bram",
        "t",
        "cyan",
        pos=(lvl.id, px, py + 1),
        tags={"npc", "peaceful"},
        faction="peaceful",
    )
    lvl.visible.add((px, py + 1))
    c2 = narrator.observe(state, rules)
    assert c2 is not None
    assert "Elder Bram" in c2

    # Advance PERIODIC_INTERVAL_TURNS -> ambient periodic commentary.
    state.turn += PERIODIC_INTERVAL_TURNS
    c3 = narrator.observe(state, rules)
    assert c3 is not None
    assert lvl.name in c3


def test_narrator_nonblocking_ai_upgrade() -> None:
    class _FlavorProvider:
        async def generate(self, req: AIRequest) -> AIResponse:
            return AIResponse(
                data={"commentary": "Ash crackles softly; a sharp dread curls in your ribs."},
                raw="{}",
                model="gemini-4-hydrogen-low",
                latency_s=0.05,
                usage={"total_tokens": 90},
            )

    rules = InProcessRules()
    state = new_game(rules, seed=51, offline_mode=False)
    update_fov(state, rules.define())
    narrator = GMNarrator()
    budget = BudgetManager(caps={"flavor": 5}, offline=False)

    immediate = narrator.observe(state, rules, provider=_FlavorProvider(), budget=budget)
    assert immediate is not None
    # Wait briefly for daemon thread to finish upgrading gm_commentary.
    deadline = time.monotonic() + 2.0
    while "Ash crackles softly" not in state.gm_commentary and time.monotonic() < deadline:
        time.sleep(0.02)
    assert "Ash crackles softly" in state.gm_commentary
    assert budget.remaining("flavor") == 4


def test_game_engine_renders_commentary_strip() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=60, offline_mode=True)
    scr = BufferScreen(80, 25)
    eng = GameEngine(state, rules, scr)
    eng.render()
    text = scr.render_text()
    assert "Game Master" in text
    assert "[/] chat" in text
    assert "@" in text
    assert "HP:" in text


def test_sanitize_ai_prose_unwraps_fenced_json_commentary() -> None:
    corrupted = (
        '```json { "gm_commentary": '
        '"Frost-rimmed iron chimes softly in your hand, smelling of damp rust and wintergreen. '
        'A prickle of wary wonder warns that the Rusted Delve is listening." } ```'
    )
    cleaned = sanitize_ai_prose(corrupted)
    assert cleaned.startswith("Frost-rimmed iron chimes softly")
    assert "```" not in cleaned
    assert "gm_commentary" not in cleaned
    assert "{" not in cleaned

    rules = InProcessRules()
    state = new_game(rules, seed=61, offline_mode=True)
    state.gm_commentary = corrupted
    scr = BufferScreen(100, 25)
    render_commentary_strip(scr, state, top=20, rows=2)
    rendered = scr.render_text()
    assert "Frost-rimmed iron chimes softly" in rendered
    assert "```" not in rendered
    assert "gm_commentary" not in rendered
    # Both lines of the commentary strip must stay yellow (never flip to white).
    assert scr._cells[20][0].color == "yellow"
    assert scr._cells[20][0].bold is True
    assert scr._cells[21][4].color == "yellow"
    assert scr._cells[21][4].dim is False


def test_framed_gm_border_adapts_to_world_theme() -> None:
    col_ice, _, _ = select_gm_border("The Frostbell Ossuary")
    col_ash, _, _ = select_gm_border("Ashen Steppe")
    assert col_ice == "cyan"
    assert col_ash == "red"

    rules = InProcessRules()
    state = new_game(
        rules,
        seed=72,
        offline_mode=True,
        world_concept={"name": "The Frostbell Ossuary", "aesthetic": {"motif": "rime bells"}},
    )
    state.gm_commentary = (
        "Frost-rimmed iron groans softly, smelling of wet copper and pine. "
        "Your gut warns that something is watching from the dark."
    )
    for w, h in ((80, 25), (130, 35)):
        scr = BufferScreen(w, h)
        render_commentary_strip(scr, state, top=h - 7, rows=4, framed=True, glyph_mode="ascii")
        top_row = scr.row_text(h - 7)
        mid1 = scr.row_text(h - 6)
        mid2 = scr.row_text(h - 5)
        bot_row = scr.row_text(h - 4)
        assert top_row.startswith(".") and top_row.endswith(".")
        assert "Game Master" in top_row and "[/] chat" in top_row
        assert mid1.startswith("|") and mid1.endswith("|")
        assert mid2.startswith("|") and mid2.endswith("|")
        assert bot_row.startswith("'") and bot_row.endswith("'")
        assert scr._cells[h - 7][0].dim is True
        assert scr._cells[h - 6][2].color == "yellow"
        if mid2.strip("| "):
            assert scr._cells[h - 5][2].color == "yellow"

    # Unicode glyph mode draws clean box-drawing corners.
    uni = BufferScreen(80, 25)
    render_commentary_strip(uni, state, top=18, rows=4, framed=True, glyph_mode="unicode")
    assert uni.row_text(18).startswith("┌") and uni.row_text(18).endswith("┐")
    assert uni.row_text(21).startswith("└") and uni.row_text(21).endswith("┘")


def test_minimized_chat_tells_log_and_gm_lines_in_one_list() -> None:
    from udom.ui.views.console import LOG_COLOR

    rules = InProcessRules()
    state = new_game(rules, seed=80, offline_mode=True)
    settings = {"gm_chat_pinned": False, "gm_narrator_ai": False}
    for w, h in ((80, 25), (130, 35)):
        scr = BufferScreen(w, h)
        engine = GameEngine(state, rules, scr, settings=settings)
        engine.render()
        state.add_message("You pick up the Spirit Tonic.")
        engine.narrator._push_chat_commentary(state, f"Iron groans at {w}.")
        state.add_message("Hungry Ghoul falls! (+36 XP)")
        engine.render()
        rows = [scr.row_text(y) for y in range(h)]
        assert not any("[M] history" in row or " Log " in row for row in rows)
        header, item, gm, ghoul = (
            max(y for y, row in enumerate(rows) if needle in row)
            for needle in ("Game Master", "> You pick up", f"GM: Iron groans at {w}", "> Hungry")
        )
        assert header < item < gm < ghoul, "Everything stands in the order it happened"
        assert "[/] chat" in rows[header]
        assert scr._cells[item][1].color == LOG_COLOR
        assert scr._cells[gm][1].color == "yellow"
        assert state.unread_messages == []


def test_minimized_chat_gets_the_comments_of_the_gm() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=80, offline_mode=True)
    scr = BufferScreen(130, 35)
    engine = GameEngine(state, rules, scr, settings={"gm_chat_pinned": False})
    engine.render()
    assert state.gm_commentary
    assert "GM: " in scr.render_text()
    engine._toggle_gm_chat_pinned()
    told = [m["text"] for m in state.gm_chat_history if m.get("kind") == "narrator"]
    assert told.count(state.gm_commentary) == 1


def test_engine_render_has_no_top_message_bar_and_keeps_map() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=81, offline_mode=True)
    state.add_message("Unique log marker line.")
    scr = BufferScreen(80, 25)
    GameEngine(state, rules, scr, settings={"gm_chat_pinned": False}).render()
    assert "Unique log marker line." in scr.render_text()
    assert "Unique log marker line." not in scr.row_text(0)
    assert "@" in scr.render_text()


def test_stale_commentary_expires_when_subject_dies_or_ages() -> None:
    from udom.gm.narrator import COMMENT_TTL_TURNS

    rules = InProcessRules()
    state = new_game(rules, seed=90, offline_mode=True)
    lvl = state.current_level()
    px, py = state.player().pos[1], state.player().pos[2]
    narrator = GMNarrator()
    update_fov(state, rules.define())
    narrator.observe(state, rules)  # level_enter

    wight = state.entities.create(
        "actor", "Barrow Wight", "W", "white",
        pos=(lvl.id, px + 1, py), tags={"undead"}, faction="hostile",
    )
    lvl.visible.add((px + 1, py))
    assert "Barrow Wight" in (narrator.observe(state, rules) or "")
    assert "Barrow Wight" in state.gm_commentary

    # Still alive and visible -> commentary stays.
    state.turn += 1
    narrator.observe(state, rules)
    assert "Barrow Wight" in state.gm_commentary

    # Slain -> commentary retired immediately and not replaced by the level greeting.
    state.entities.remove(wight.id)
    state.turn += 1
    assert narrator.observe(state, rules) is None
    assert state.gm_commentary == ""

    # Ambient comments age out after the TTL.
    state.turn += PERIODIC_INTERVAL_TURNS
    assert narrator.observe(state, rules) is not None
    assert state.gm_commentary
    state.turn += COMMENT_TTL_TURNS
    narrator.observe(state, rules)
    assert state.gm_commentary == ""


def test_narrator_congratulates_victory_and_advises_on_visible_map() -> None:
    from udom.gm.narrator import COMMENT_TTL_TURNS

    rules = InProcessRules()
    state = new_game(rules, seed=95, offline_mode=True)
    lvl = state.current_level()
    player = state.player()
    px, py = player.pos[1], player.pos[2]
    player.state["kills"] = 5  # pre-existing kills on save load must NOT trigger victory
    player.stats["hp"] = 41.0
    player.stats["hp_max"] = 79.0
    player.stats["pp"] = 10.0
    player.stats["pp_max"] = 72.0

    # Place a visible item to the north and an invisible item outside FOV.
    state.entities.create(
        "item", "Healing Potion", "!", "red", pos=(lvl.id, px, py - 2), tags={"potion"}
    )
    state.entities.create(
        "item", "Secret Relic", "*", "yellow", pos=(lvl.id, 1, 1), tags={"relic"}
    )
    update_fov(state, rules.define())
    lvl.visible.add((px, py - 2))
    lvl.visible.discard((1, 1))

    narrator = GMNarrator()
    c0 = narrator.observe(state, rules)
    assert c0 is not None
    assert "Secret Relic" not in c0
    assert "bested" not in c0.lower() and "victory" not in c0.lower()

    # Simulate killing Ember Imp -> congratulations + low PP + visible north item, no fog leak.
    player.state["kills"] = 6
    state.chronicle.append(
        {"turn": state.turn, "type": "kill", "summary": "Wanderer slew Ember Imp."}
    )
    state.turn += 1
    c1 = narrator.observe(state, rules)
    assert c1 is not None
    assert "Ember Imp" in c1
    assert "10/72" in c1
    assert "Healing Potion" in c1
    assert "north" in c1
    assert "Secret Relic" not in c1

    # When another visible hostile remains, advice warns about that hostile + direction first.
    state.entities.create(
        "actor",
        "Cave Goblin",
        "g",
        "green",
        pos=(lvl.id, px + 2, py),
        tags={"humanoid"},
        faction="hostile",
    )
    lvl.visible.add((px + 2, py))
    narrator.seen_actors[lvl.id].update(
        e.id for e in state.entities.actors_on(lvl.id) if e.name == "Cave Goblin"
    )
    player.state["kills"] = 7
    state.chronicle.append(
        {"turn": state.turn, "type": "kill", "summary": "Wanderer slew Ash Hound."}
    )
    state.turn += 1
    c2 = narrator.observe(state, rules)
    assert c2 is not None
    assert "Ash Hound" in c2
    assert "Cave Goblin" in c2
    assert "east" in c2

    # Victory commentary expires after COMMENT_TTL_TURNS.
    state.turn += COMMENT_TTL_TURNS
    narrator.observe(state, rules)
    assert state.gm_commentary == ""


def test_pinned_gm_chat_render_streams_narrator_and_excludes_from_prompt(
    tmp_path, monkeypatch
) -> None:
    from udom.gm.chat import send_chat_message

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    seen_prompts: list[str] = []

    class _RecordingFlavorProvider:
        async def generate(self, req: AIRequest) -> AIResponse:
            if req.kind == "gm_commentary":
                return AIResponse(
                    data={"commentary": "Cold echoes roll through the vaulted hall."},
                    raw="{}",
                    model="gemini-4-hydrogen-low",
                    latency_s=0.01,
                    usage={"total_tokens": 50},
                )
            seen_prompts.append(req.prompt)
            return AIResponse(
                data={"reply": "Ask anything."},
                raw="{}",
                model="gemini-helium-low",
                latency_s=0.01,
                usage={"total_tokens": 50},
            )

    rules = InProcessRules()
    state = new_game(rules, seed=97, offline_mode=False)
    provider = _RecordingFlavorProvider()
    settings = {"roles": {"gm": {"model": "gemini-helium-low"}}, "gm_chat_pinned": True}

    # Wide layout (130x35): pinned chat open, bottom GM strip removed, narrator streamed in yellow.
    scr_wide = BufferScreen(130, 35)
    eng = GameEngine(state, rules, scr_wide, settings=settings, ai_provider=provider)
    eng.render()
    deadline = time.monotonic() + 2.0
    while (
        "Cold echoes roll through the vaulted hall." not in state.gm_commentary
        and time.monotonic() < deadline
    ):
        time.sleep(0.02)
    eng.render()

    narrator_entries = [m for m in state.gm_chat_history if m.get("kind") == "narrator"]
    assert len(narrator_entries) == 1
    assert narrator_entries[0]["text"] == "Cold echoes roll through the vaulted hall."

    txt_wide = scr_wide.render_text()
    assert "[PIN]" in txt_wide
    assert "[MAP FOCUS]" in txt_wide
    assert "to chat" in txt_wide
    assert "> _" not in txt_wide
    assert "Welcome to" in txt_wide
    assert ".. Log .." not in txt_wide
    assert ".. Game Master" not in txt_wide
    assert "HP:" in txt_wide
    assert "Cold echoes roll" in txt_wide
    echo_row = next(y for y in range(35) if "Cold echoes roll" in scr_wide.row_text(y))
    echo_col = scr_wide.row_text(echo_row).index("GM:")
    assert scr_wide._cells[echo_row][echo_col].color == "yellow"
    # The divider shows the hero's full health, and isn't bold when the map has focus.
    assert scr_wide._cells[5][ROOMY_MAP_PANE_WIDTH].color in ("x65", "x71")
    assert scr_wide._cells[5][ROOMY_MAP_PANE_WIDTH].bold is False

    # Narrow layout (80x25): keeps map, HP status, and pinned chat visible.
    scr_small = BufferScreen(80, 25)
    eng_small = GameEngine(state, rules, scr_small, settings=settings)
    eng_small.render()
    txt_small = scr_small.render_text()
    assert "@" in txt_small
    assert "HP:" in txt_small
    assert "[PIN]" in txt_small
    assert "[MAP FOCUS]" in txt_small
    assert "> _" not in txt_small

    # Narrator entries must NOT pollute Q&A prompt history sent to the AI.
    send_chat_message(state, "What should I watch out for?", rules, provider=provider)
    assert len(seen_prompts) == 1
    assert "Cold echoes roll through the vaulted hall." not in seen_prompts[0]


def _themed_walk(provider: Any = None) -> tuple[Any, Any, GMNarrator, Any]:
    """Return a run in a world with one set of senses, and a function that walks 10 turns."""
    rules = InProcessRules()
    senses = ["a mainspring creaking", "cold verdigris dust", "every tick tells you to run"]
    places = {"senses": dict.fromkeys(("town", "dungeon", "wild"), senses)}
    themed = {**rules.define(), "places": places}
    rules.define = lambda: themed  # type: ignore[method-assign]
    state = new_game(rules, seed=45, offline_mode=provider is None)
    update_fov(state, rules.define())
    narrator = GMNarrator()

    def walk() -> str | None:
        state.turn += PERIODIC_INTERVAL_TURNS
        return narrator.observe(state, rules, provider=provider, stream_to_chat=True)

    return state, rules, narrator, walk


def test_narrator_is_told_how_the_fight_went() -> None:
    prompts: list[str] = []

    class _Recorder:
        async def generate(self, req: AIRequest) -> AIResponse:
            prompts.append(req.prompt)
            return AIResponse(data={"commentary": "Done."}, raw="{}", model="m", latency_s=0.1)

    rules = InProcessRules()
    state = new_game(rules, seed=80, offline_mode=True)
    state.add_message("An old rumor.")
    state.turn += 30
    state.add_message("Master Gremlin's shot hits Wanderer for 2.")
    state.add_message("Wanderer hits Master Gremlin for 9.")
    state.add_message("d20 18+4=22 vs 15 | 9 dmg =9", importance="math")
    state.add_message("Master Gremlin falls! (+18 XP)")
    for i in range(15):
        state.add_message(f"God {i} approves (+3 favor).")
    narrator = GMNarrator()
    narrator._spawn_ai_upgrade(state, "Victory: defeated Master Gremlin", _Recorder(), None, "m")
    deadline = time.monotonic() + 5
    while narrator._ai_busy and time.monotonic() < deadline:
        time.sleep(0.01)
    prompt = prompts[0]
    assert "shot hits Wanderer for 2" in prompt and "Wanderer hits Master Gremlin for 9" in prompt
    for noise in ("An old rumor", "d20 18+4", "approves"):
        assert noise not in prompt


def test_ambient_line_is_not_repeated() -> None:
    state, rules, _, walk = _themed_walk()
    for _ in range(12):
        walk()
    texts = [m["text"] for m in state.gm_chat_history if m["kind"] == "narrator"]
    assert sum("mainspring" in t for t in texts) == 1
    assert len(texts) == len(set(texts))

    # A restarted game still knows what was said, even without the chat.
    state.gm_chat_history.clear()
    state.turn += PERIODIC_INTERVAL_TURNS
    again = GMNarrator().observe(state, rules, stream_to_chat=True)
    assert again is None or "Entering" in again
    assert "mainspring" not in (again or "")


def test_slow_ai_lines_survive_a_fast_walk() -> None:
    answer = threading.Event()
    prompts: list[str] = []

    class _Slow:
        async def generate(self, req: AIRequest) -> AIResponse:
            prompts.append(req.prompt)
            answer.wait(5)
            return AIResponse(
                data={"commentary": f"Fresh line {len(prompts)}."},
                raw="{}", model="m", latency_s=0.1, usage={},
            )

    def finish() -> None:
        answer.set()
        deadline = time.monotonic() + 5
        while narrator._ai_busy and time.monotonic() < deadline:
            time.sleep(0.01)
        answer.clear()

    state, rules, narrator, walk = _themed_walk(_Slow())
    # The first line has text of its own, which the answer replaces although it is late.
    for _ in range(4):
        walk()
    finish()
    texts = [m["text"] for m in state.gm_chat_history if m["kind"] == "narrator"]
    assert texts[0] == "Fresh line 1."

    # Trigger a second worthy event (level re-entry) after AI cooldown while walking on.
    state.turn += AI_COOLDOWN_TURNS
    narrator.last_level_id = None
    assert narrator.observe(state, rules, provider=_Slow(), stream_to_chat=True) is not None
    walk()
    walk()
    finish()
    texts = [m["text"] for m in state.gm_chat_history if m["kind"] == "narrator"]
    assert texts[-1] == "Fresh line 2."
    assert "Fresh line 1." in prompts[1]

    # Verify the wordless late-delivery path (_late / _take_late) directly.
    before = len(state.gm_chat_history)
    state.gm_commentary = ""
    narrator._spawn_ai_upgrade(state, "Wordless late check", _Slow(), None, "m", chat_entry=None)
    finish()
    walk()
    assert [m["text"] for m in state.gm_chat_history[before:]] == ["Fresh line 3."]
    assert state.gm_commentary == "Fresh line 3."
    finish()


def test_narrator_skips_periodic_ai_respects_cooldown_and_toggle() -> None:
    calls: list[str] = []

    class _CountingProvider:
        async def generate(self, req: AIRequest) -> AIResponse:
            calls.append(req.prompt)
            return AIResponse(
                data={"commentary": f"AI line {len(calls)}."},
                raw="{}",
                model="gemini-4-hydrogen-low",
                latency_s=0.01,
                usage={"total_tokens": 100, "cache_read_tokens": 80},
            )

    def _wait(narrator: GMNarrator) -> None:
        deadline = time.monotonic() + 2.0
        while narrator._ai_busy and time.monotonic() < deadline:
            time.sleep(0.01)

    rules = InProcessRules()
    state = new_game(rules, seed=52, offline_mode=False)
    lvl = state.current_level()
    player = state.player()
    assert player.pos is not None
    px, py = player.pos[1], player.pos[2]
    update_fov(state, rules.define())
    provider = _CountingProvider()
    budget = BudgetManager(caps={"flavor": 10}, offline=False)
    narrator = GMNarrator()

    # Initial level_enter calls AI once.
    narrator.observe(state, rules, provider=provider, budget=budget)
    _wait(narrator)
    assert len(calls) == 1

    # Routine periodic turns keep instant procedural commentary at 0 AI calls.
    state.turn += AI_COOLDOWN_TURNS + PERIODIC_INTERVAL_TURNS
    periodic_text = narrator.observe(state, rules, provider=provider, budget=budget)
    _wait(narrator)
    assert periodic_text is not None
    assert len(calls) == 1

    # Victory inside VICTORY_AI_COOLDOWN_TURNS skips AI; past cooldown triggers it.
    player.state["kills"] = 1
    state.turn = narrator.last_ai_turn + VICTORY_AI_COOLDOWN_TURNS - 1
    assert narrator.observe(state, rules, provider=provider, budget=budget) is not None
    _wait(narrator)
    assert len(calls) == 1
    player.state["kills"] = 2
    state.turn = narrator.last_ai_turn + VICTORY_AI_COOLDOWN_TURNS
    assert narrator.observe(state, rules, provider=provider, budget=budget) is not None
    _wait(narrator)
    assert len(calls) == 2

    # Enemy spotted with ai_enabled=False returns procedural text and makes 0 AI calls.
    state.turn += AI_COOLDOWN_TURNS + 5
    state.entities.create(
        "actor",
        "Bone Sentinel",
        "s",
        "white",
        pos=(lvl.id, px + 1, py),
        tags={"undead"},
        faction="hostile",
    )
    lvl.visible.add((px + 1, py))
    disabled_text = narrator.observe(
        state, rules, provider=provider, budget=budget, ai_enabled=False
    )
    _wait(narrator)
    assert disabled_text is not None and "Bone Sentinel" in disabled_text
    assert len(calls) == 2
    assert budget.cached_tokens["flavor"] == 160
    assert budget.tokens["flavor"] == 200


def test_a_tip_about_something_underfoot_has_no_direction() -> None:
    rifle = {"name": "Spike Rifle", "dir": "here", "dist": 0}
    tip = build_tactical_advice({"items": [rifle, rifle]})
    assert tip == "Claim the Spike Rifle (+1 more) at your feet before moving on."
    tip = build_tactical_advice({"items": [{**rifle, "dir": "north"}]})
    assert tip == "Claim the Spike Rifle to the north before moving on."
