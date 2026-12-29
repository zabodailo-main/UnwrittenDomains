"""Tests for M7: GM context packer, outcome adjudicator, dialogue, and key bindings."""

from __future__ import annotations

from udom.ai.budget import BudgetManager
from udom.ai.provider import AIRequest, AIResponse
from udom.engine.game import GameEngine, new_game
from udom.gm.adjudicator import (
    MAX_GM_OPS,
    GMRateLimiter,
    adjudicate_action,
    apply_gm_ops,
    classify_action_skill,
)
from udom.gm.context import pack_gm_context
from udom.gm.dialogue import run_dialogue_turn
from udom.rules.client import InProcessRules
from udom.story.state import StoryState
from udom.ui.keymap import DEFAULT_KEYMAP, Keymap


class _FakeProvider:
    def __init__(self, data: dict) -> None:
        self.data = data
        self.calls: list[AIRequest] = []

    async def generate(self, req: AIRequest) -> AIResponse:
        self.calls.append(req)
        return AIResponse(
            data=self.data,
            raw="{}",
            model="fake",
            latency_s=0.1,
            usage={"total_tokens": 120},
        )


class _FakeScreen:
    def __init__(self, keys: list[str]) -> None:
        self.width = 80
        self.height = 25
        self._keys = list(keys)
        self.lines: dict[int, str] = {}

    def clear(self) -> None:
        self.lines.clear()

    def put(
        self,
        x: int,
        y: int,
        text: str,
        color: str = "white",
        bold: bool = False,
        dim: bool = False,
    ) -> None:
        self.lines[y] = text

    def refresh(self) -> None:
        pass

    def get_key(self) -> str:
        return self._keys.pop(0) if self._keys else "ESC"


def test_pack_gm_context_includes_tiles_laws_and_inventory() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=7)
    story = StoryState(
        threads=[{"id": "t1", "title": "Ash Gate", "status": "active", "tension": 0.4}]
    )
    ctx = pack_gm_context(state, rules, radius=3, story=story)
    assert ctx["world_name"] == state.world_name
    assert len(ctx["visible_tiles"]) > 1
    assert ctx["inventory"]
    assert ctx["active_laws"]
    assert ctx["active_threads"][0]["id"] == "t1"
    assert "floor" in ctx["known_terrain_ids"]


def test_apply_gm_ops_enforces_limits_bounds_and_engine_check() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=11)
    story = StoryState(threads=[{"id": "t1", "title": "Sunken Bell", "status": "active"}])
    player = state.player()
    start_hp = player.stats["hp"]
    px, py = player.pos[1], player.pos[2]

    ops = [
        {"op": "damage", "target": player.id, "amount": 9999},  # clamped to danger bound (16)
        {"op": "heal", "target": player.id, "amount": 9999},  # clamped to danger bound (13)
        {
            "op": "check",
            "stat_or_skill": "str",
            "difficulty": 1,
            "on_success": [{"op": "message", "text": "Engine rolled success."}],
            "on_failure": [{"op": "message", "text": "Engine rolled failure."}],
        },
        {"op": "transform_terrain", "pos": [px, py], "terrain": "lava_fake"},  # rejected
        {"op": "transform_terrain", "pos": [px, py], "terrain": "floor"},  # accepted
        {"op": "thread_touch", "thread_id": "t1", "tension_delta": 0.25},
        {"op": "faction", "faction_id": "wardens", "delta": 10},
        {"op": "quest_update", "quest_id": "q1", "quest_status": "done"},
        {"op": "impossible", "reason": "The stone refuses to part."},
        {"op": "evil_exec"},  # rejected
        {"op": "noop"},  # 11th op -> truncated
    ]
    res = apply_gm_ops(state, ops, rules, story=story)
    assert len(res.checks_run) == 1
    assert res.checks_run[0]["stat_or_skill"] == "str"
    assert player.stats["hp"] >= start_hp - 16.0
    assert player.state["quests"]["q1"] == "done"
    assert story.factions[0] == {"id": "wardens", "rep": 10}
    assert any("disallowed gm op" in r for r in res.ops_rejected)
    assert any("unknown terrain id" in r for r in res.ops_rejected)
    assert any(f"max {MAX_GM_OPS}" in r for r in res.ops_rejected)


def test_adjudicate_action_offline_and_live_budget_and_rate_limit() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=19, offline_mode=True)
    assert classify_action_skill("bribe the gatekeeper") == ("persuasion", 12)
    assert classify_action_skill("pry open the iron grate") == ("athletics", 12)

    limiter = GMRateLimiter(max_per_turn=1)
    r1 = adjudicate_action(state, "pry open the chest", rules, limiter=limiter)
    assert not r1.used_ai
    assert len(r1.checks_run) == 1
    assert r1.checks_run[0]["stat_or_skill"] == "athletics"

    r2 = adjudicate_action(state, "kick it again", rules, limiter=limiter)
    assert r2.rate_limited

    # Live provider respects budget.
    state.offline_mode = False
    budget = BudgetManager(caps={"gm": 1})
    provider = _FakeProvider(
        {
            "narration": "A hidden seam clicks open.",
            "ops": [{"op": "grant_xp", "target": state.player_id, "amount": 5}],
        }
    )
    r3 = adjudicate_action(state, "inspect the wall", rules, provider=provider, budget=budget)
    assert r3.used_ai
    assert budget.remaining("gm") == 0
    assert len(provider.calls) == 1
    # Budget exhausted -> falls back offline without calling provider again.
    r4 = adjudicate_action(state, "climb the ledge", rules, provider=provider, budget=budget)
    assert not r4.used_ai
    assert len(provider.calls) == 1


def test_dialogue_turn_persists_memory_and_supports_ai_and_offline() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=23, offline_mode=True)
    story = StoryState()

    d1 = run_dialogue_turn(state, "npc_elder", "Elder Mira", "world laws", rules, story=story)
    assert not d1.used_ai
    assert "altar prayer" in d1.reply.lower()
    assert story.npcs["npc_elder"]["memory"]

    d2 = run_dialogue_turn(state, "npc_elder", "Elder Mira", "rumors", rules, story=story)
    assert "recalls" in d2.reply.lower()

    d3 = run_dialogue_turn(state, "npc_elder", "Elder Mira", "farewell", rules, story=story)
    assert d3.end_dialogue

    state.offline_mode = False
    provider = _FakeProvider(
        {
            "reply": "I remember you, stranger.",
            "topics": ["altar", "bye"],
            "memory_note": "Asked about the iron gate.",
            "disposition_delta": 3,
            "ops": [],
            "end_dialogue": False,
        }
    )
    d4 = run_dialogue_turn(
        state, "npc_elder", "Elder Mira", "gate", rules, story=story, provider=provider
    )
    assert d4.used_ai
    assert story.npcs["npc_elder"]["disposition"] == 3
    assert "Asked about the iron gate." in story.npcs["npc_elder"]["memory"]


def test_keymap_and_engine_gm_and_talk_bindings() -> None:
    km = Keymap(DEFAULT_KEYMAP)
    assert km.resolve("&") == "gm_action"
    assert km.resolve("T") == "talk"

    rules = InProcessRules()
    state = new_game(rules, seed=5)
    # Type "pray" + ENTER for GM action.
    screen = _FakeScreen(["p", "r", "a", "y", "ENTER"])
    engine = GameEngine(state, rules, screen, keymap=km)
    cost = engine.handle_player_key("&")
    assert cost > 0
    assert any("attempt to pray" in m.text.lower() for m in state.messages)

    # No adjacent actor -> talk is free.
    cost_talk = engine.handle_player_key("T")
    assert cost_talk == 0
    assert any("no one nearby" in m.text.lower() for m in state.messages)


def test_long_npc_replies_end_with_a_whole_sentence() -> None:
    class _Talker:
        async def generate(self, req: AIRequest) -> AIResponse:
            data = {"reply": "The relay hums under a yellow sky. " * 30, "topics": []}
            return AIResponse(data=data, raw="", model="m", latency_s=0.0)

    rules = InProcessRules()
    state = new_game(rules, seed=3, offline_mode=False)
    said = run_dialogue_turn(state, "npc_x", "Caleb", "any work?", rules, provider=_Talker())
    assert said.used_ai and 500 < len(said.reply) <= 600
    assert said.reply.endswith("yellow sky.")


def test_checks_count_trained_skills_by_id_or_world_name() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=19, world_concept={"name": "Rust", "tech_era": "scifi"})
    state.player().state["skills"] = {"persuasion": 7}

    def _check(key: str) -> dict:
        ops = [{"op": "check", "stat_or_skill": key, "difficulty": 12}]
        return apply_gm_ops(state, ops, rules).checks_run[0]

    for key in ("persuasion", "Barter", "Bargaining"):
        math = _check(key)["math"]
        assert math.startswith("Check Barter:")
        assert "+7(rank)" in math
    assert "(WIL)" in _check("reactor_splicing")["math"]
    assert "(STR)" in _check("Strength")["math"]


def test_help_is_not_cut_off() -> None:
    from udom.gm.chat import MAX_CHAT_CHARS, UI_CONTROLS_SUMMARY, handle_chat_command

    rules = InProcessRules()
    reply = handle_chat_command(new_game(rules, seed=19), "/help", rules)["reply"]
    assert reply.endswith(UI_CONTROLS_SUMMARY)
    assert len(reply) <= MAX_CHAT_CHARS
