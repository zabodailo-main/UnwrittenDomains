"""Tests for Game Master ('agy' session) chat, lore canon, context bar, and God Mode."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from udom.ai.budget import BudgetManager
from udom.ai.cli_backend import _parse_agy_output, build_agy_cmd
from udom.ai.provider import AIRequest, AIResponse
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
from udom.ui.views.gm_chat import render_gm_chat, run_gm_chat, run_model_picker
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
    send_chat_message(state, "/xp 40", rules)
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

    # Focused chat renders active cyan divider and cursor; Tab returns focus to map while pinned.
    scr_focus = BufferScreen(130, 35, keys=["\t"])
    run_gm_chat(scr_focus, state, rules, model="offline", settings=settings)
    assert settings["gm_chat_pinned"] is True
    assert "> _" in scr_focus.render_text()
    assert scr_focus._cells[5][int(130 * 0.58)].color == "cyan"
    assert scr_focus._cells[5][int(130 * 0.58)].bold is True

    # '/pin off' unpins and persists; ESC returns to map and restores bottom GM section.
    scr_unpin = BufferScreen(130, 35, keys=[*"/pin off", "ENTER", "ESC"])
    run_gm_chat(scr_unpin, state, rules, model="offline", settings=settings)
    assert settings["gm_chat_pinned"] is False
    assert load_settings()["gm_chat_pinned"] is False

    eng.render()
    restored = scr.render_text()
    assert ".. Game Master" in restored
    assert "[/] chat" in restored

    # '/pin on' then '/close' unpins and exits chat immediately.
    scr_close = BufferScreen(130, 35, keys=[*"/pin on", "ENTER", *"/close", "ENTER"])
    run_gm_chat(scr_close, state, rules, model="offline", settings=settings)
    assert settings["gm_chat_pinned"] is False
    assert load_settings()["gm_chat_pinned"] is False


def test_vim_window_cmd_focus_switching_and_draft_preserved(
    tmp_path: Path, monkeypatch
) -> None:
    from udom.config import load_settings
    from udom.ui.views.gm_chat import resolve_vim_window_cmd

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))

    # Pure chord mapping for side and bottom layouts.
    assert resolve_vim_window_cmd("w", mode="side", in_chat=False) == "focus_chat"
    assert resolve_vim_window_cmd("w", mode="side", in_chat=True) == "focus_map"
    assert resolve_vim_window_cmd("\x17", mode="side", in_chat=False) == "focus_chat"
    assert resolve_vim_window_cmd("\x17", mode="side", in_chat=True) == "focus_map"
    assert resolve_vim_window_cmd("l", mode="side", in_chat=False) == "focus_chat"
    assert resolve_vim_window_cmd("h", mode="side", in_chat=True) == "focus_map"
    assert resolve_vim_window_cmd("j", mode="bottom", in_chat=False) == "focus_chat"
    assert resolve_vim_window_cmd("k", mode="bottom", in_chat=True) == "focus_map"
    assert resolve_vim_window_cmd("c", mode="side", in_chat=True) == "close_chat"
    assert resolve_vim_window_cmd("q", mode="bottom", in_chat=False) == "close_chat"
    assert resolve_vim_window_cmd("x", mode="side", in_chat=False) == "noop"

    km = Keymap(DEFAULT_KEYMAP)
    assert km.resolve("\x17") == "window_cmd"
    assert Keymap(DECK_KEYMAP).resolve("\x17") == "window_cmd"

    rules = InProcessRules()
    state = new_game(rules, seed=31, offline_mode=True)
    settings: dict = {"roles": {"gm": {"model": "offline"}}, "gm_chat_pinned": True}

    # Wide layout (130x35): C-w l enters chat, type draft 'hello', C-w h returns to map
    # with draft preserved and shown as '(draft) hello'.
    scr_wide = BufferScreen(130, 35, keys=["l", *"hello", "\x17", "h"])
    eng = GameEngine(state, rules, scr_wide, keymap=km, settings=settings)
    assert eng.handle_player_key("\x17") == 0
    assert "".join(eng._gm_chat_draft) == "hello"
    eng.render()
    assert "(draft) hello" in scr_wide.render_text()

    # Re-enter via C-w w, verify draft is still active, close & unpin via C-w c.
    scr_wide.push_keys("w", "\x17", "c")
    assert eng.handle_player_key("\x17") == 0
    assert settings["gm_chat_pinned"] is False
    assert load_settings()["gm_chat_pinned"] is False
    assert eng._gm_chat_draft == []

    # Narrow bottom layout (80x25): C-w j enters chat, C-w k returns to map.
    settings["gm_chat_pinned"] = True
    scr_narrow = BufferScreen(80, 25, keys=["j", *"hi", "\x17", "k"])
    eng_narrow = GameEngine(state, rules, scr_narrow, keymap=km, settings=settings)
    assert eng_narrow.handle_player_key("\x17") == 0
    assert "".join(eng_narrow._gm_chat_draft) == "hi"
    assert settings["gm_chat_pinned"] is True


def test_gm_chat_vim_scroll_keys_and_controls_guide() -> None:
    from udom.gm.chat import UI_CONTROLS_SUMMARY, handle_chat_command

    assert "Ctrl+U" in UI_CONTROLS_SUMMARY and "Ctrl+D" in UI_CONTROLS_SUMMARY
    rules = InProcessRules()
    state = new_game(rules, seed=33, offline_mode=True)
    help_res = handle_chat_command(state, "/help", rules)
    assert help_res is not None
    assert "Ctrl+U/D" in help_res["reply"]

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

    # Sequence on 80x25 (body_h = 8, half_page = 4, full_page = 7, max_scroll = 17):
    # start(0) -> C-u(4) -> C-d(0) -> C-b(7) -> C-f(0) -> C-y(1) -> C-e(0) -> HOME(17) -> END(0)
    scr = _RecordingScreen(
        80, 25, keys=["\x15", "\x04", "\x02", "\x06", "\x19", "\x05", "HOME", "END", "ESC"]
    )
    run_gm_chat(scr, state, rules, model="offline")
    f = scr.frames
    assert "[+" not in f[0]
    assert "[+4]" in f[1]
    assert "[+" not in f[2]
    assert "[+7]" in f[3]
    assert "[+" not in f[4]
    assert "[+1]" in f[5]
    assert "[+" not in f[6]
    assert "Entry line 01" in f[7]
    assert "[+17]" in f[7]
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

    # Auto-compact safety net triggers at >= 85% before the live AI call.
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
    for dx, dy in ((1, 0), (1, -1), (0, -1)):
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

    # Focusing pinned chat via Ctrl+W l and pressing '9' leaves chat and moves northeast.
    cur_x, cur_y = player.pos[1], player.pos[2]
    eng_win = GameEngine(
        state,
        rules,
        BufferScreen(130, 35, keys=["l", "9"]),
        keymap=Keymap(),
        settings=settings,
    )
    cost2 = eng_win.handle_player_key("\x17")
    assert cost2 > 0
    assert player.pos == (lid, cur_x + 1, cur_y - 1)

    # Digits typed mid-message remain in the chat prompt and do not leave chat.
    before_pos = player.pos
    scr_msg = BufferScreen(130, 35, keys=[*"buy 3 potions", "ENTER", "ESC"])
    res = run_gm_chat(scr_msg, state, rules, model="offline", settings=settings)
    assert res is None
    assert player.pos == before_pos
    assert any(m["role"] == "user" and m["text"] == "buy 3 potions" for m in state.gm_chat_history)
