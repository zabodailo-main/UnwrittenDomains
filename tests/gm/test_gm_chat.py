"""Tests for Game Master ('agy' session) chat, lore canon, context bar, and God Mode."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from udom.ai.budget import BudgetManager
from udom.ai.cli_backend import _parse_agy_output, build_agy_cmd
from udom.ai.provider import AIRequest, AIResponse
from udom.config import ROOMY_MAP_PANE_WIDTH
from udom.engine.game import GameEngine, new_game
from udom.engine.save import load_game, save_game
from udom.gm.chat import (
    apply_god_ops,
    format_session_status_bar,
    pack_chat_context,
    send_chat_message,
)
from udom.rules.client import InProcessRules
from udom.ui.keymap import DECK_KEYMAP, DEFAULT_KEYMAP, Keymap
from udom.ui.screen import BufferScreen
from udom.ui.views.gm_chat import (
    complete_command,
    render_gm_chat,
    run_gm_chat,
    run_model_picker,
)
from udom.ui.views.map import render_map
from udom.ui.views.status import format_status_lines


class _FakeGMProvider:
    def __init__(self, responses: list[AIResponse]) -> None:
        self._responses = list(responses)
        self.seen_requests: list[AIRequest] = []

    async def generate(self, req: AIRequest) -> AIResponse:
        self.seen_requests.append(req)
        return self._responses.pop(0)


def test_cli_backend_conversation_flag_and_envelope_id(tmp_path: Path) -> None:
    sp = tmp_path / "s.json"
    sp.write_text("{}", encoding="utf-8")
    cmd = build_agy_cmd("hi", sp, "gemini-helium-low", 20.0, conversation_id="conv-123")
    assert "--conversation" in cmd
    assert cmd[cmd.index("--conversation") + 1] == "conv-123"

    env = {
        "status": "SUCCESS",
        "conversation_id": "conv-456",
        "structured_output": {"reply": "Hello mortal."},
        "usage": {"input_tokens": 14000, "output_tokens": 120, "cache_read_tokens": 4000},
    }
    resp, retryable = _parse_agy_output(0, json.dumps(env), "", "gemini-helium-low", 1.2)
    assert not retryable
    assert resp.conversation_id == "conv-456"
    assert resp.data == {"reply": "Hello mortal."}


def test_gamer_mode_blocks_god_commands_and_ai_god_ops() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=10, offline_mode=False)
    player = state.player()
    px, py = player.pos[1], player.pos[2]
    orig_tile = state.current_level().tile_at(px, py)

    # Slash commands blocked in Gamer Mode.
    for cmd in ("/reveal", "/heal", f"/tile {px} {py} altar", "/spawn goblin", "/tp 1 1"):
        res = send_chat_message(state, cmd, rules)
        assert "Restricted in Gamer Mode" in res["reply"]
    assert state.current_level().tile_at(px, py) == orig_tile

    # Direct apply_god_ops call also hard-blocked.
    applied, notes = apply_god_ops(state, [{"op": "reveal_all"}], rules)
    assert applied == 0
    assert "restricted" in notes[0].lower()

    # AI emitting god_ops in Gamer Mode is blocked while new_lore is still recorded.
    provider = _FakeGMProvider(
        [
            AIResponse(
                data={
                    "reply": "The altar holds an ancient secret.",
                    "new_lore": [{"topic": "Altar", "fact": "It hums before storms."}],
                    "god_ops": [{"op": "transform_terrain", "pos": [px, py], "terrain": "lava"}],
                },
                raw="{}",
                model="gemini-helium-low",
                latency_s=0.4,
                usage={"input_tokens": 15000, "output_tokens": 80, "total_tokens": 15080},
                conversation_id="conv-abc",
            )
        ]
    )
    budget = BudgetManager(caps={"gm": 10}, offline=False)
    res2 = send_chat_message(
        state,
        "Tell me about the altar and turn this tile into lava.",
        rules,
        provider=provider,
        budget=budget,
    )
    assert res2["used_ai"] is True
    assert state.current_level().tile_at(px, py) == orig_tile  # blocked!
    assert state.gm_conversation_id == "conv-abc"
    assert len(state.gm_lore) == 1
    assert state.gm_lore[0]["fact"] == "It hums before storms."
    assert budget.remaining("gm") == 9

    bar = format_session_status_bar(state, budget, model="gemini-helium-low", context_tokens=2000)
    assert "GAMER" in bar
    assert "15k/1000k" in bar
    assert "GM:9/10" in bar
    assert "Lore:1" in bar


def test_god_mode_reveals_edits_map_and_persists_session(tmp_path: Path) -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=12, offline_mode=False)
    level = state.current_level()
    player = state.player()
    px, py = player.pos[1], player.pos[2]

    # Gamer context only packs local visible map; God context packs full map & templates.
    gamer_ctx = pack_chat_context(state, rules, god_mode=False)
    assert gamer_ctx["mode"] == "GAMER"
    assert "all_level_entities" not in gamer_ctx
    assert "ascii_map" in gamer_ctx
    assert "controls_guide" in gamer_ctx

    # Enable God Mode -> entire map revealed.
    res_on = send_chat_message(state, "/god on", rules)
    assert state.god_mode is True
    assert "GOD MODE ENABLED" in res_on["reply"]
    assert len(level.visible) == level.width * level.height

    god_ctx = pack_chat_context(state, rules, god_mode=True)
    assert god_ctx["mode"] == "GOD"
    assert "all_level_entities" in god_ctx
    assert "known_monster_templates" in god_ctx

    # HUD shows [GOD] badge.
    _, meta = format_status_lines(state, rules.define())
    assert "[GOD]" in meta

    # Edit terrain via /tile and fill_rect via AI god_ops.
    send_chat_message(state, f"/tile {px} {py} altar", rules)
    assert level.tile_at(px, py) == "altar"

    applied, _ = apply_god_ops(
        state,
        [{"op": "fill_rect", "x1": 1, "y1": 1, "x2": 3, "y2": 2, "terrain": "water"}],
        rules,
    )
    assert applied == 1
    assert level.tile_at(2, 2) == "water"

    # Give item and XP via God Mode commands.
    send_chat_message(state, "/xp 70", rules)
    assert int(player.stats["level"]) == 2

    # Save & load preserves God Mode, conversation ID, lore, and chat history.
    state.gm_conversation_id = "conv-saved-99"
    state.gm_lore.append({"topic": "Bell", "fact": "It rings backwards."})
    slot = save_game(state, saves_dir=tmp_path)
    loaded = load_game(slot, graveyard_root=tmp_path / "gy")
    assert loaded.god_mode is True
    assert loaded.gm_conversation_id == "conv-saved-99"
    assert loaded.gm_lore[0]["topic"] == "Bell"
    assert len(loaded.gm_chat_history) >= 4

    # render_map with reveal_all=True shows far corner actors even if FOV cleared.
    level.visible.clear()
    level.memory.clear()
    scr = BufferScreen(80, 25)
    render_map(scr, state, rules.define(), reveal_all=True)
    assert scr.render_text().strip()


def test_gm_chat_ui_and_keymap_binding() -> None:
    km = Keymap(DEFAULT_KEYMAP)
    assert km.resolve("/") == "gm_chat"
    assert Keymap(DECK_KEYMAP).resolve("/") == "gm_chat"

    rules = InProcessRules()
    state = new_game(rules, seed=19, offline_mode=True)
    scr = BufferScreen(80, 25, keys=["/", "h", "e", "l", "p", "ENTER", "ESC"])
    eng = GameEngine(state, rules, scr, keymap=km)
    assert eng.handle_player_key("/") == 0
    assert any(
        "Game Master" in m.get("text", "") or "GM Session" in m.get("text", "")
        for m in state.gm_chat_history
    )

    render_gm_chat(scr, state, rules, model="offline")
    text = scr.render_text()
    assert "Game Master" in text
    assert "[GAMER]" in text
    assert "ctx " in text and "█" in text or "░" in text


def test_colored_block_bars_model_picker_and_reasoning_view(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    rules = InProcessRules()
    state = new_game(rules, seed=25, offline_mode=False)
    state.gm_last_usage = {"input_tokens": 90_000, "thinking_tokens": 220}
    state.gm_chat_history.append(
        {
            "turn": 1,
            "role": "gm",
            "kind": "chat",
            "text": "The corridor smells of pine and rust.",
            "reasoning": "Checked visible dungeon tiles and recent messages.",
            "thinking_tokens": 220,
        }
    )
    usage = {
        "gemini-5h": {
            "remaining_fraction": 0.15,
            "reset_time": "2099-01-01T01:00:00Z",
            "window": "5h",
        }
    }

    # Wide layout renders colored ctx (green at 9%) and 5h quota (red at 15%).
    scr = BufferScreen(160, 35)
    render_gm_chat(
        scr,
        state,
        rules,
        model="gemini-pro-orchestrator-neon",
        usage_buckets=usage,
        show_reasoning=True,
    )
    out = scr.render_text()
    assert "Orchestrator (Neon)" not in out  # model name hidden; checked via /model
    assert "GM:" not in scr.row_text(1)  # no GM call counter on status bar
    assert "ctx " in out and "9%" in out
    assert "Gemini 5h " in out and "15%" in out
    assert "█" in out and "░" in out
    assert "[Think 220t]" in out
    assert "Checked visible dungeon tiles" in out

    # The credit balance follows the quota, shortened or left out when it does not fit.
    for width, info, shown in (
        (160, {"remaining": 255, "enabled": True}, "| 255 credits"),
        (160, {"remaining": 255, "enabled": False}, "| credits off"),
        (110, {"remaining": 1234567, "enabled": True}, "| 1234567cr"),
    ):
        scr = BufferScreen(width, 35)
        soon = (datetime.now(UTC) + timedelta(hours=2)).isoformat()
        buckets = {"gemini-5h": {**usage["gemini-5h"], "reset_time": soon}, "credits": info}
        render_gm_chat(scr, state, rules, usage_buckets=buckets)
        assert shown in scr.render_text(), (width, info)

    # Unlimited GM budget (cap=0) never blocks GM chat.
    unlim = BudgetManager(caps={"gm": 0}, offline=False)
    assert unlim.can_spend("gm") is True
    assert unlim.divine_attention_ratio() == 1.0

    # Reasoning hidden when show_reasoning=False.
    scr_no_think = BufferScreen(160, 35)
    render_gm_chat(
        scr_no_think,
        state,
        rules,
        model="gemini-pro-orchestrator-neon",
        usage_buckets=usage,
        show_reasoning=False,
    )
    assert "[Think 220t]" not in scr_no_think.render_text()

    # Interactive model picker chooses next item and returns model ID.
    picked = run_model_picker(
        BufferScreen(100, 25, keys=["DOWN", "ENTER"]),
        [
            ("gemini-4-neon-high", "Gemini Neon (High)"),
            ("claude-sonnet-5-5-medium", "Claude Sonnet 5.5 (Medium)"),
        ],
        "gemini-4-neon-high",
    )
    assert picked == "claude-sonnet-5-5-medium"

    # '/think' and '/model <id>' update settings via run_gm_chat.
    settings: dict = {"roles": {"gm": {"model": "gemini-helium-low"}}, "show_reasoning": False}
    keys = [
        *list("/think on"),
        "ENTER",
        *list("/model claude-sonnet-5-5-medium"),
        "ENTER",
        "ESC",
    ]
    run_gm_chat(
        BufferScreen(120, 30, keys=keys),
        state,
        rules,
        model="gemini-helium-low",
        settings=settings,
    )
    assert settings["show_reasoning"] is True
    assert settings["roles"]["gm"]["model"] == "claude-sonnet-5-5-medium"


def test_pin_toggle_and_focus_switching(tmp_path: Path, monkeypatch) -> None:
    from udom.config import load_settings

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    km = Keymap(DEFAULT_KEYMAP)
    assert km.resolve("\\") == "toggle_gm_chat"
    assert Keymap(DECK_KEYMAP).resolve("\\") == "toggle_gm_chat"

    rules = InProcessRules()
    state = new_game(rules, seed=29, offline_mode=True)
    state.gm_commentary = "A cold wind whispers down the corridor."
    settings: dict = {"roles": {"gm": {"model": "offline"}}, "gm_chat_pinned": False}

    # Toggle pinned ON from the map via '\', persist to settings.json, and seed commentary.
    scr = BufferScreen(130, 35)
    eng = GameEngine(state, rules, scr, keymap=km, settings=settings)
    assert eng.handle_player_key("\\") == 0
    assert settings["gm_chat_pinned"] is True
    assert load_settings()["gm_chat_pinned"] is True
    assert any(
        m.get("kind") == "narrator" and "cold wind" in m.get("text", "")
        for m in state.gm_chat_history
    )

    # Focused chat renders a bold divider in the health color, and the cursor;
    # Tab returns focus to map while pinned.
    scr_focus = BufferScreen(130, 35, keys=["\t"])
    run_gm_chat(scr_focus, state, rules, model="offline", settings=settings)
    assert settings["gm_chat_pinned"] is True
    assert "> _" in scr_focus.render_text()
    assert scr_focus._cells[5][ROOMY_MAP_PANE_WIDTH].color in ("x65", "x71")
    assert scr_focus._cells[5][ROOMY_MAP_PANE_WIDTH].bold is True

    # '\\' in an empty prompt folds the chat below the map, where the player can go on typing.
    scr_unpin = BufferScreen(130, 35, keys=["\\", *"a\\b", "ESC", "ESC"])
    run_gm_chat(scr_unpin, state, rules, model="offline", settings=settings)
    assert settings["gm_chat_pinned"] is False
    assert load_settings()["gm_chat_pinned"] is False

    eng.render()
    restored = scr.render_text()
    assert "── Game Master" in restored
    assert "[/] chat" in restored

    for command in ("/pin", "/close"):
        scr = BufferScreen(130, 35, keys=[*command, "ENTER", "ESC"])
        run_gm_chat(scr, state, rules, model="offline", settings=settings)
        assert "Unknown command" in state.gm_chat_history[-1]["text"]


def test_gm_chat_focus_switching_and_draft_preserved(
    tmp_path: Path, monkeypatch
) -> None:

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))

    # Vim Ctrl+W window chord is removed from both keymaps.
    km = Keymap(DEFAULT_KEYMAP)
    assert km.resolve("\x17") is None
    assert Keymap(DECK_KEYMAP).resolve("\x17") is None

    rules = InProcessRules()
    state = new_game(rules, seed=31, offline_mode=True)
    settings: dict = {"roles": {"gm": {"model": "offline"}}, "gm_chat_pinned": True}

    # Wide layout (130x35): '/' enters chat, type draft 'hello', Tab returns to map
    # with draft preserved and shown as '(draft) hello'.
    scr_wide = BufferScreen(130, 35, keys=[*"hello", "\t"])
    eng = GameEngine(state, rules, scr_wide, keymap=km, settings=settings)
    assert eng.handle_player_key("/") == 0
    assert "".join(eng._gm_chat_draft) == "hello"
    eng.render()
    assert "(draft) hello" in scr_wide.render_text()

    # Re-enter via '/', verify draft is active, Ctrl+W deletes word back and stays in chat
    # even when repeated on an empty prompt.
    scr_wide.push_keys("\x17", "\x17", "ESC")
    assert eng.handle_player_key("/") == 0
    assert eng._gm_chat_draft == []

    # Narrow bottom layout (80x25): '/' enters chat, type 'hi', Tab returns to map
    # with draft preserved; ESC clears draft, second ESC leaves chat.
    settings["gm_chat_pinned"] = True
    scr_narrow = BufferScreen(80, 25, keys=[*"hi", "\t"])
    eng_narrow = GameEngine(state, rules, scr_narrow, keymap=km, settings=settings)
    assert eng_narrow.handle_player_key("/") == 0
    assert "".join(eng_narrow._gm_chat_draft) == "hi"
    assert settings["gm_chat_pinned"] is True
    scr_narrow.push_keys("ESC", "ESC")
    assert eng_narrow.handle_player_key("/") == 0
    assert eng_narrow._gm_chat_draft == []


def test_gm_chat_scroll_keys_and_controls_guide() -> None:
    from udom.gm.chat import UI_CONTROLS_SUMMARY, handle_chat_command

    assert "PgUp/PgDn" in UI_CONTROLS_SUMMARY and "Ctrl+W" in UI_CONTROLS_SUMMARY
    rules = InProcessRules()
    state = new_game(rules, seed=33, offline_mode=True)
    help_res = handle_chat_command(state, "/help", rules)
    assert help_res is not None
    assert "PgUp/PgDn" in help_res["reply"]

    for i in range(1, 26):
        state.gm_chat_history.append(
            {"turn": i, "role": "gm", "kind": "chat", "text": f"Entry line {i:02d}"}
        )

    class _RecordingScreen(BufferScreen):
        def __init__(self, width: int, height: int, keys: list[str]) -> None:
            super().__init__(width, height, keys)
            self.frames: list[str] = []

        def refresh(self) -> None:
            super().refresh()
            self.frames.append(self.render_text())

    # Sequence on 80x25 (body_h = 8, half_page = 4):
    # start(0) -> PGUP(4) -> PGDN(0) -> SCROLL_UP(3) -> SCROLL_DOWN(0)
    # -> CTRL_UP(1) -> CTRL_DOWN(0) -> SCROLL_UP(3) -> Ctrl+L(0)
    scr = _RecordingScreen(
        80,
        25,
        keys=[
            "PGUP",
            "PGDN",
            "SCROLL_UP",
            "SCROLL_DOWN",
            "CTRL_UP",
            "CTRL_DOWN",
            "SCROLL_UP",
            "\x0c",
            "ESC",
        ],
    )
    run_gm_chat(scr, state, rules, model="offline")
    f = scr.frames
    assert "[+" not in f[0]
    assert "[+4]" in f[1]
    assert "[+" not in f[2]
    assert "[+3]" in f[3]
    assert "[+" not in f[4]
    assert "[+1]" in f[5]
    assert "[+" not in f[6]
    assert "[+3]" in f[7]
    assert "[+" not in f[8]
    assert "Entry line 25" in f[8]


def test_gm_session_compacts_on_border_commands_and_threshold() -> None:
    from udom.engine.level import Level
    from udom.gm.chat import _record_lore, select_lore_for_context

    rules = InProcessRules()
    state = new_game(rules, seed=40, offline_mode=False)
    orig_lvl = state.current_level_id
    state.gm_conversation_id = "conv-old-123"
    state.gm_last_usage = {"input_tokens": 500_000, "output_tokens": 200}

    # Global lore vs local lore scoped to orig_lvl.
    _record_lore(state, "Sun-Clapper", "The gods forbid melting the bell.")
    _record_lore(state, "Cellar Key", "Rusty brass key hangs behind the bar.")
    assert state.gm_lore[0]["scope"] == "global"
    assert state.gm_lore[1]["scope"] == orig_lvl

    # /compact resets session & usage while keeping visible chat history and /lore.
    send_chat_message(state, "Remember this", rules)
    res_c = send_chat_message(state, "/compact", rules)
    assert "compacted" in res_c["reply"].lower()
    assert state.gm_conversation_id is None
    assert state.gm_last_usage == {}
    assert len(state.gm_lore) == 2
    assert any("Remember this" in m.get("text", "") for m in state.gm_chat_history)

    # Crossing a border refreshes GM context and swaps local lore cleanly.
    state.gm_conversation_id = "conv-border-456"
    state.gm_last_usage = {"input_tokens": 120_000}
    eng = GameEngine(state, rules, BufferScreen(100, 30))
    dun = Level(
        id="dun:1:1",
        kind="dungeon",
        name="Deep Crypt",
        width=20,
        height=15,
        terrain=["floor"] * (20 * 15),
        danger=2,
    )
    dun.terrain = ["floor"] * (20 * 15)
    state.levels[dun.id] = dun
    state.current_level_id = dun.id
    state.player().pos = (dun.id, 5, 5)
    state.entities.create("actor", "Crypt Rat", "r", "grey", pos=(dun.id, 6, 5))
    eng.render()

    assert state.gm_conversation_id is None
    assert state.gm_last_usage == {}
    assert any("GM context refreshed for this area" in m["text"] for m in state.gm_chat_history)

    dun_lore = [e["topic"] for e in select_lore_for_context(state)]
    assert "Sun-Clapper" in dun_lore
    assert "Cellar Key" not in dun_lore
    dun_ctx = pack_chat_context(state, rules, god_mode=False)
    assert any(e["name"] == "Crypt Rat" for e in dun_ctx["adjacent_entities"])

    # Returning to orig_lvl brings back its local lore.
    state.current_level_id = orig_lvl
    state.player().pos = (orig_lvl, 5, 5)
    back_lore = [e["topic"] for e in select_lore_for_context(state)]
    assert "Sun-Clapper" in back_lore and "Cellar Key" in back_lore

    # Each message starts a new `agy` conversation, so no earlier prompt is sent again.
    state.gm_conversation_id = "conv-full-999"
    state.gm_last_usage = {"input_tokens": 900_000}
    provider = _FakeGMProvider(
        [
            AIResponse(
                data={"reply": "Fresh start!"},
                raw="{}",
                model="gemini-4-hydrogen-medium",
                latency_s=0.1,
                usage={"input_tokens": 12_000, "output_tokens": 40},
                conversation_id="conv-fresh-001",
            )
        ]
    )
    res_auto = send_chat_message(
        state, "Status check?", rules, provider=provider, model="gemini-4-hydrogen-medium"
    )
    assert res_auto["used_ai"] is True
    assert provider.seen_requests[0].conversation_id is None
    assert provider.seen_requests[0].keep_session is False
    assert "Remember this" not in provider.seen_requests[0].prompt  # Said before `/compact`.
    assert state.gm_conversation_id == "conv-fresh-001"
    assert state.gm_last_usage["input_tokens"] == 12_000

    # /clear wipes visible chat history AND resets session while preserving /lore.
    res_clr = send_chat_message(state, "/clear", rules)
    assert "cleared" in res_clr["reply"].lower()
    assert state.gm_conversation_id is None
    assert state.gm_last_usage == {}
    assert len(state.gm_chat_history) == 1
    assert len(state.gm_lore) == 2


def test_gm_chat_numpad_handoff_to_map_and_typing_digits() -> None:
    from udom.engine.game import GameEngine
    from udom.ui.keymap import Keymap

    rules = InProcessRules()
    state = new_game(rules, seed=42, offline_mode=True)
    lvl = state.current_level()
    player = state.player()
    assert player.pos is not None
    lid, px, py = player.pos
    for dx, dy in ((1, 0), (1, -1), (0, -1), (2, -1)):
        tx, ty = px + dx, py + dy
        if lvl.in_bounds(tx, ty):
            lvl.terrain[lvl.index(tx, ty)] = "floor"
            for ent in list(state.entities.actors_on(lid)):
                if ent.id != player.id and ent.pos == (lid, tx, ty):
                    state.entities.remove(ent.id)

    settings = {"gm_chat_pinned": True}

    # Direct return values on empty input while keeping pinned chat pinned.
    for key in ("6", "7", "5"):
        scr = BufferScreen(130, 35, keys=[key])
        assert run_gm_chat(scr, state, rules, model="offline", settings=settings) == key
        assert settings["gm_chat_pinned"] is True

    # Opening via '/' and pressing '6' leaves chat and moves east.
    eng_slash = GameEngine(state, rules, BufferScreen(130, 35, keys=["6"]), settings=settings)
    cost = eng_slash.handle_player_key("/")
    assert cost > 0
    assert player.pos == (lid, px + 1, py)
    assert settings["gm_chat_pinned"] is True

    # Focusing pinned chat via '/' and pressing '9' leaves chat and moves northeast.
    cur_x, cur_y = player.pos[1], player.pos[2]
    eng_slash2 = GameEngine(
        state,
        rules,
        BufferScreen(130, 35, keys=["9"]),
        keymap=Keymap(),
        settings=settings,
    )
    cost2 = eng_slash2.handle_player_key("/")
    assert cost2 > 0
    assert player.pos == (lid, cur_x + 1, cur_y - 1)

    # Digits typed mid-message remain in the chat prompt and do not leave chat.
    before_pos = player.pos
    scr_msg = BufferScreen(130, 35, keys=[*"buy 3 potions", "ENTER", "ESC"])
    res = run_gm_chat(scr_msg, state, rules, model="offline", settings=settings)
    assert res is None
    assert player.pos == before_pos
    assert any(m["role"] == "user" and m["text"] == "buy 3 potions" for m in state.gm_chat_history)


def test_gm_chat_history_and_terminal_line_editing() -> None:
    from udom.ui.line_edit import LineEditor, visible_window

    # 1. Pure LineEditor unit coverage for history, cursor, word motions, kill/yank, transpose.
    ed = LineEditor()
    ed.seed_history(["  first cmd  ", "first cmd", "", "second cmd"])
    assert ed.history == ["first cmd", "second cmd"]
    ed.record_history("second cmd")  # consecutive duplicate ignored
    assert ed.history == ["first cmd", "second cmd"]
    ed.record_history("third one")
    assert ed.history == ["first cmd", "second cmd", "third one"]

    # Up/Down + Ctrl+P/Ctrl+N preserve & restore live draft.
    ed.set_text("live draft")
    assert ed.handle_key("UP")
    assert ed.text == "third one" and ed.cursor == len("third one")
    assert ed.handle_key("\x10")
    assert ed.text == "second cmd"
    assert ed.handle_key("UP")
    assert ed.text == "first cmd"
    assert ed.handle_key("UP")  # clamps at oldest
    assert ed.text == "first cmd"
    assert ed.handle_key("\x0e")
    assert ed.text == "second cmd"
    assert ed.handle_key("DOWN")
    assert ed.text == "third one"
    assert ed.handle_key("DOWN")
    assert ed.text == "live draft"

    # Ctrl+W unix-word-rubout, trailing spaces, and empty-buffer handling.
    assert not hasattr(ed, "cw_emptied")
    ed.set_text("alpha beta   ")
    assert ed.handle_key("\x17")
    assert ed.text == "alpha " and ed.kill_ring == "beta   "
    assert ed.handle_key("\x17")
    assert ed.text == ""
    assert ed.handle_key("\x17") is True

    # Cursor movement, mid-line insert, Backspace, Delete/Ctrl+D, Alt+BS/D, Ctrl+U/K/Y/T.
    ed.set_text("hello world-one")
    assert ed.handle_key("\x01") and ed.cursor == 0  # Ctrl+A
    assert ed.handle_key("CTRL_RIGHT") and ed.cursor == 5
    assert ed.handle_key("ALT_F") and ed.cursor == 11
    assert ed.handle_key("CTRL_LEFT") and ed.cursor == 6
    assert ed.handle_key("ALT_B") and ed.cursor == 0
    assert ed.handle_key("\x05") and ed.cursor == len("hello world-one")  # Ctrl+E
    assert ed.handle_key("ALT_BACKSPACE")
    assert ed.text == "hello world-" and ed.kill_ring == "one"
    assert ed.handle_key("BACKSPACE")
    assert ed.text == "hello world"
    assert ed.handle_key("HOME") and ed.cursor == 0
    assert ed.handle_key("ALT_D")
    assert ed.text == " world" and ed.kill_ring == "hello"
    assert ed.handle_key("DELETE")
    assert ed.text == "world"
    assert ed.handle_key("RIGHT") and ed.cursor == 1
    assert ed.handle_key("\x04")  # Ctrl+D
    assert ed.text == "wrld"
    assert ed.handle_key("END") and ed.cursor == 4
    assert ed.handle_key("\x19")  # Ctrl+Y yank
    assert ed.text == "wrldhello"
    assert ed.handle_key("\x01") and ed.handle_key("\x06")  # Ctrl+A, Ctrl+F -> idx 1
    assert ed.handle_key("\x14")  # Ctrl+T transpose
    assert ed.text == "rwldhello" and ed.cursor == 2
    assert ed.handle_key("\x0b")  # Ctrl+K kill to end
    assert ed.text == "rw" and ed.kill_ring == "ldhello"
    ed.insert("!")
    assert ed.text == "rw!"
    assert ed.handle_key("\x15")  # Ctrl+U kill to start
    assert ed.text == "" and ed.kill_ring == "rw!"
    # Empty buffer keeps all readline keys bound unconditionally (no Vim dual-mode).
    assert ed.handle_key("\x15") is True
    assert ed.handle_key("\x04") is True
    assert ed.handle_key("\x02") is True
    assert ed.handle_key("\x06") is True
    assert ed.handle_key("\x05") is True
    assert ed.handle_key("HOME") is True
    assert ed.handle_key("END") is True
    ed.kill_ring = ""
    assert ed.handle_key("\x19") is True

    # Horizontal windowing helper.
    vis_fit, rel_fit = visible_window("abc", 2, 10)
    assert (vis_fit, rel_fit) == ("abc", 2)
    vis_end, rel_end = visible_window("0123456789abcdef", 16, 8)
    assert len(vis_end) == 7 and rel_end == 7 and vis_end.endswith("abcdef")
    vis_mid, rel_mid = visible_window("0123456789abcdef", 3, 8)
    assert vis_mid == "01234567" and rel_mid == 3

    # 2. Integrated run_gm_chat: history seeded from saved chat, editing & mid-line cursor render.
    rules = InProcessRules()
    state = new_game(rules, seed=55, offline_mode=True)
    state.gm_chat_history.extend(
        [
            {"turn": 0, "role": "user", "kind": "chat", "text": "old question"},
            {"turn": 0, "role": "gm", "kind": "chat", "text": "old answer"},
        ]
    )
    keys = [
        *"check the east gate",
        "\x17",  # delete 'gate' -> 'check the east '
        *"door",
        "ENTER",
        "UP",  # recalls 'check the east door'
        "UP",  # recalls 'old question'
        "DOWN",  # back to 'check the east door'
        "\x17",  # delete 'door'
        *"arch",
        "ENTER",
        # PGUP/PGDN still scroll while buffer is non-empty
        *"draft",
        "PGUP",
        "PGDN",
        "ESC",  # clears draft
        "ESC",  # exits chat
    ]
    scr = BufferScreen(130, 35, keys=keys)
    hist: list[str] = []
    run_gm_chat(scr, state, rules, model="offline", input_history=hist)
    user_msgs = [m["text"] for m in state.gm_chat_history if m.get("role") == "user"]
    assert user_msgs == ["old question", "check the east door", "check the east arch"]
    assert hist == ["old question", "check the east door", "check the east arch"]

    # 3. Render check: mid-line cursor cell uses reverse video ("cursor") at 80x25 and 130x35.
    from udom.ui.views.gm_chat import compute_chat_layout

    for w, h in ((80, 25), (130, 35)):
        s = BufferScreen(w, h)
        render_gm_chat(
            s,
            state,
            rules,
            model="offline",
            input_buf="hello brave world",
            input_cursor=6,
            focused=True,
        )
        _, _, (cx, cy, cw, ch) = compute_chat_layout(w, h)
        input_y = cy + ch - 2
        row = s.row_text(input_y)
        assert "> hello brave world" in row[cx : cx + cw]
        assert s._cells[input_y][cx + 2 + 6].ch == "b"
        assert s._cells[input_y][cx + 2 + 6].color.startswith("cursor")
        assert "_" not in row[cx : cx + cw]

    # Long line pans horizontally on 80x25 without overflowing chat pane width.
    long_msg = "word " * 25 + "tail"
    s80 = BufferScreen(80, 25)
    render_gm_chat(
        s80,
        state,
        rules,
        model="offline",
        input_buf=long_msg,
        input_cursor=5,
        focused=True,
    )
    _, _, (cx, cy, cw, ch) = compute_chat_layout(80, 25)
    input_row = s80.row_text(cy + ch - 2)
    assert input_row.startswith("> word ")
    assert s80._cells[cy + ch - 2][cx + 2 + 5].color.startswith("cursor")


def test_world_unique_cursor_glitter_and_background_gm_generation(tmp_path: Path) -> None:
    import time

    from udom.ui.cursor_glitter import (
        CursorGlitterGenerator,
        cursor_glitter_frame,
        fallback_cursor_glitter,
        normalize_cursor_glitter,
        resolve_cursor_glitter,
    )
    from udom.ui.line_edit import visible_window
    from udom.ui.views.gm_chat import compute_chat_layout

    # 1. Dynamic viewport safety margin keeps lookahead & edge chars visible.
    long_text = "".join(f"{i:02d}." for i in range(40))  # 120 chars
    vis_m, rel_m = visible_window(long_text, 60, 20)
    assert len(vis_m) == 20
    assert 0 < rel_m < 19  # safety margin on right edge
    assert vis_m[rel_m] == long_text[60]
    vis_e, rel_e = visible_window(long_text, len(long_text), 20)
    assert rel_e == 19 and vis_e == long_text[-19:]

    # 2. Validation & uniqueness across seeds/eras.
    assert normalize_cursor_glitter({"name": "Bad", "glyphs": ["_"], "colors": ["red"]}) is None
    assert normalize_cursor_glitter(
        {"name": "Radium Ember", "glyphs": ["*", "+", ".", ":"], "colors": ["GREEN", "yellow"]}
    ) == {"name": "Radium Ember", "glyphs": ["*", "+", ".", ":"], "colors": ["green", "yellow"]}

    g_a = fallback_cursor_glitter(1, "Bronze Sea", "trireme", ["yellow", "cyan"], "ancient")
    g_b = fallback_cursor_glitter(2, "Neon Spire", "cyber", ["magenta", "cyan"], "scifi")
    assert g_a != g_b
    assert all(ch != "_" for ch in (*g_a["glyphs"], *g_b["glyphs"]))

    # 3. Rendering glitter frames at end-of-line and mid-line on 80x25 & 130x35.
    rules = InProcessRules()
    state = new_game(rules, seed=19, offline_mode=False)
    state.world_concept["cursor_glitter"] = {
        "name": "Test Spark",
        "glyphs": ["*", "+", ":", "."],
        "colors": ["cyan", "yellow"],
    }
    for w, h in ((80, 25), (130, 35)):
        _, _, (cx, cy, cw, ch) = compute_chat_layout(w, h)
        input_y = cy + ch - 2
        eol_cells = []
        mid_colors = set()
        for tick in range(4):
            s = BufferScreen(w, h)
            render_gm_chat(
                s, state, rules, input_buf="hi", input_cursor=2, glitter_tick=tick, focused=True
            )
            g_ch, g_col, _, _ = cursor_glitter_frame(resolve_cursor_glitter(state), tick)
            assert s._cells[input_y][cx + 4].ch == "_"
            assert s._cells[input_y][cx + 5].ch == g_ch
            assert s._cells[input_y][cx + 5].color == g_col
            eol_cells.append(g_ch)

            s_mid = BufferScreen(w, h)
            render_gm_chat(
                s_mid, state, rules, input_buf="hi", input_cursor=0, glitter_tick=tick, focused=True
            )
            mid_colors.add(s_mid._cells[input_y][cx + 2].color)
        assert len(set(eol_cells)) == 4
        assert mid_colors == {"cursor:cyan", "cursor:yellow"}

    # 4. Existing world missing cursor_glitter generates in background when GM chat opens.
    legacy_state = new_game(rules, seed=88, offline_mode=False)
    legacy_state.world_concept.pop("cursor_glitter", None)
    chat_before = len(legacy_state.gm_chat_history)
    provider = _FakeGMProvider(
        [
            AIResponse(
                data={
                    "name": "Cinder Pulse",
                    "glyphs": ["*", ":", "~", "^", "+"],
                    "colors": ["red", "yellow", "white"],
                },
                raw="{}",
                model="gemini-4-hydrogen-low",
                latency_s=0.05,
                usage={"total_tokens": 120},
            )
        ]
    )
    gen = CursorGlitterGenerator(provider)
    gen.ensure_started(legacy_state, rules.define(), model="gemini-4-hydrogen-low")
    deadline = time.monotonic() + 5.0
    while gen.pending and time.monotonic() < deadline:
        time.sleep(0.01)
    spec = gen.collect(legacy_state)
    assert spec is not None and spec["name"] == "Cinder Pulse"
    assert legacy_state.world_concept["cursor_glitter"] == spec
    assert len(legacy_state.gm_chat_history) == chat_before
    assert len(provider.seen_requests) == 1
    assert provider.seen_requests[0].schema_id == "cursor_glitter"

    # Persists through save_game / load_game.
    run_dir = save_game(legacy_state, saves_dir=tmp_path)
    loaded = load_game(run_dir)
    assert loaded.world_concept["cursor_glitter"] == spec


def test_gm_chat_deco_command_switches_themes(tmp_path: Path, monkeypatch) -> None:
    from udom.ui.deco import get_active_deco, set_active_deco

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    rules = InProcessRules()
    state = new_game(rules, seed=61, offline_mode=True)
    settings: dict = {"deco_theme": "auto"}
    try:
        scr = BufferScreen(
            130,
            35,
            keys=[
                *"/deco tech",
                "ENTER",
                *"/deco glitter",
                "ENTER",
                *"/deco auto",
                "ENTER",
                "ESC",
            ],
        )
        run_gm_chat(scr, state, rules, model="offline", settings=settings)
        assert settings["deco_theme"] == "auto"
        assert get_active_deco() is not None
        chat_txt = "\n".join(m["text"] for m in state.gm_chat_history)
        assert "Decoration theme set to tech" in chat_txt
        assert "Decoration theme set to glitter" in chat_txt
        assert "Decoration theme set to auto" in chat_txt
    finally:
        set_active_deco(None)


def test_the_wheel_scrolls_the_chat_while_the_map_has_focus() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=40, offline_mode=True)
    for i in range(60):
        state.gm_chat_history.append({"turn": 0, "role": "gm", "kind": "chat", "text": f"Line {i}"})
    screen = BufferScreen(130, 35)
    engine = GameEngine(state, rules, screen, settings={"gm_chat_pinned": True})
    engine.render()
    turn = state.turn

    screen.push_keys("SCROLL_UP", "SCROLL_UP", "SCROLL_DOWN", "5")
    assert engine._wait_for_key() == "5"
    assert "[+3]" in screen.render_text() and state.turn == turn
    # Look mode and the chat itself go on from there.
    screen.push_keys("SCROLL_UP", "ESC")
    engine._run_look()
    assert "[+6]" in screen.render_text()
    screen.push_keys("SCROLL_UP", "ESC")
    engine._run_gm_chat()
    assert "[+9]" in screen.render_text()

    state.gm_chat_history.append({"turn": 0, "role": "gm", "kind": "chat", "text": "News"})
    engine.render()
    assert "[+" not in screen.render_text() and "News" in screen.render_text()


def test_autopilot_help_command_and_static_multiword_examples() -> None:
    from udom.gm.autopilot import Autopilot, Order
    from udom.gm.chat import handle_chat_command

    rules = InProcessRules()
    state = new_game(rules, seed=41, offline_mode=True)
    rdef = rules.define()

    res = handle_chat_command(state, "/autopilot", rules)
    res_alias = handle_chat_command(state, "/help autopilot", rules)
    assert res is not None and res_alias is not None
    assert res["kind"] == "system" and res_alias["kind"] == "system"
    assert res["reply"] == res_alias["reply"]
    assert "Zero-LLM Autopilot" in res["reply"]
    assert "LLM-assisted Autopilot" in res["reply"]
    assert "scout the remaining rooms" in res["reply"]
    assert "sell all spare weapons and armor" in res["reply"]

    help_res = handle_chat_command(state, "/help", rules)
    assert help_res is not None
    assert "/autopilot" in help_res["reply"]

    pilot = Autopilot()
    static_examples = (
        "explore north",
        "scout the remaining rooms",
        "pick up everything here",
        "loot the whole floor",
        "go down",
        "enter the dungeon",
        "ascend the stairs",
        "leave this level",
        "sleep until rested",
        "wait 10 turns",
        "drink from waterskin",
    )
    for phrase in static_examples:
        assert phrase in res["reply"]
        parsed = pilot.parse(state, rdef, phrase)
        assert isinstance(parsed, Order), f"Failed to parse zero-LLM example: {phrase!r}"

    pilot.last = pilot.parse(state, rdef, "explore")
    assert pilot.last is not None
    for phrase in ("keep exploring", "carry on"):
        assert phrase in res["reply"]
        assert pilot.parse(state, rdef, phrase) == pilot.last


@pytest.mark.parametrize(
    ("typed", "message", "question"),
    [
        ("/LIB  share on", "/library  share on", ""),
        ("/god off", "/god off", ""),
        ("/co", "/co", "Did you mean /compact or /context or /comment?"),
        ("/cl", "/cl", "Did you mean /clear?"),
        ("/kill", "/kill", "Did you mean /killemall?"),
        ("/l", "/l", ""),
        ("/pin", "/pin", ""),
        ("lib", "lib", ""),
    ],
)
def test_short_commands_are_written_out(typed: str, message: str, question: str) -> None:
    assert complete_command(typed) == (message, question)
