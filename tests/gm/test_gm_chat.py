"""Tests for Game Master ('agy' session) chat, lore canon, context bar, and God Mode."""

from __future__ import annotations

import json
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
