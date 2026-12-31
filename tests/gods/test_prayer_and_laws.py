"""Tests for pantheon, altars, piety tracker, declarative law patch guardrails, and prayer."""

from __future__ import annotations

from pathlib import Path

import pytest

from udom.ai.provider import AIRequest, AIResponse
from udom.engine.actions import handle_post_effects
from udom.engine.entities import Entity
from udom.engine.game import GameEngine, new_game
from udom.gen.validators.patch import MAX_ACTIVE_LAWS, validate_law_patch
from udom.gm.context import pack_gm_context
from udom.gods.pantheon import altar_god_for_pos, convert_altar, desecrate_altar
from udom.gods.piety import REACTION_COOLDOWN_TURNS, PietyTracker
from udom.gods.prayer import REFUSAL_MESSAGE, pray_at_altar
from udom.rules.client import STOCK_DIR, InProcessRules, RulesClient
from udom.rules.manifest import verify_manifest


class _FakeScreen:
    def __init__(self, keys: list[str]) -> None:
        self.width = 80
        self.height = 25
        self._keys = list(keys)

    def clear(self) -> None:
        pass

    def put(self, x: int, y: int, text: str, color: str = "white", bold: bool = False) -> None:
        pass

    def refresh(self) -> None:
        pass

    def get_key(self) -> str:
        return self._keys.pop(0) if self._keys else "ESC"


def _sample_pantheon() -> list[dict]:
    return [
        {
            "id": "solis",
            "name": "Solis the Stern",
            "likes": ["spare", "gift"],
            "dislikes": ["theft", "betray"],
            "rivals": ["nox"],
        },
        {
            "id": "nox",
            "name": "Nox the Veiled",
            "likes": ["theft"],
            "dislikes": ["pray"],
            "rivals": ["solis"],
        },
        {
            "id": "verda",
            "name": "Verda the Root",
            "likes": ["discover"],
            "dislikes": [],
            "rivals": [],
        },
    ]


_GOOD_RULES = [
    {
        "hook": "melee",
        "priority": 55,
        "when": {"result_has_op": "damage"},
        "effect": {"type": "damage", "who": "target", "amount": 1, "kind": "cold"},
    }
]


def test_pantheon_altar_conversion_and_desecration() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=3, pantheon=_sample_pantheon())
    g1 = altar_god_for_pos(state.pantheon, "d1", 5, 5)
    g2 = altar_god_for_pos(state.pantheon, "d1", 5, 5)
    assert g1 is not None and g1 == g2

    res = convert_altar(state, "solis", previous_god_id="nox")
    assert res.ok
    assert state.piety["solis"] == 12
    assert state.piety["nox"] == -10

    des = desecrate_altar(state, "solis")
    assert des.ok
    assert state.piety["solis"] == -13
    assert state.piety["nox"] > -10
    assert any(ev["type"] == "betray" for ev in state.chronicle)


def test_piety_tracker_bounds_tags_sacrifice_and_cooldown() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=5, pantheon=_sample_pantheon())
    pt = PietyTracker(rules.define())

    changes = pt.observe_chronicle_tags(state, ["spare", "theft"])
    assert changes["solis"] == -1
    assert changes["nox"] == 3

    item_id = state.player().inventory[0]
    ok, gain, _ = pt.sacrifice_item(state, "verda", item_id)
    assert ok and gain >= 3
    assert state.piety["verda"] == gain

    assert pt.can_pray(state, "verda")[0]
    pt.mark_prayed("verda", state.turn)
    assert not pt.can_pray(state, "verda")[0]
    state.turn += pt.default_cooldown
    assert pt.can_pray(state, "verda")[0]


def test_law_patch_guardrails() -> None:
    laws = [
        {"id": "great_oath", "great": True, "god": "solis"},
        {"id": "minor_ash", "great": False, "god": "nox"},
    ]
    assert not validate_law_patch(
        {"action": "remove", "law_id": "great_oath", "rules": []}, laws, god_id="solis"
    ).ok
    assert not validate_law_patch(
        {"action": "replace", "law_id": "minor_ash", "rules": _GOOD_RULES}, laws, god_id="solis"
    ).ok
    assert not validate_law_patch(
        {"action": "add", "law_id": "core.py", "rules": _GOOD_RULES}, laws, god_id="solis"
    ).ok
    full = [{"id": f"l{i}", "great": False} for i in range(MAX_ACTIVE_LAWS)]
    assert not validate_law_patch(
        {"action": "add", "law_id": "one_more", "rules": _GOOD_RULES}, full
    ).ok
    assert validate_law_patch(
        {
            "action": "add",
            "law_id": "good_law",
            "title": "Good",
            "text": "Good.",
            "mechanics": "Adds +1 cold.",
            "rules": _GOOD_RULES,
        },
        laws,
    ).ok


def test_pray_at_altar_commits_manifest_codex_and_rejects_bad_patch(tmp_path: Path) -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=9, pantheon=_sample_pantheon(), offline_mode=True)
    state.piety["solis"] = 20
    pt = PietyTracker(rules.define())

    versions_root = tmp_path / "rules"
    res = pray_at_altar(
        state,
        "solis",
        "Bless my blade with keen strength",
        rules,
        source_rules_dir=STOCK_DIR,
        versions_root=versions_root,
        tracker=pt,
    )
    assert res.accepted, res.errors
    assert res.new_version == 1
    assert res.new_rules_dir is not None
    assert verify_manifest(res.new_rules_dir).ok
    assert state.rules_version == 1
    assert state.piety["solis"] < 20
    assert state.piety["nox"] < 0
    assert any(e["action"] == "add" and e["law_id"] == "keen_steel" for e in state.codex_history)
    assert any(ev["type"] == "pray" for ev in state.chronicle)
    assert any(ev["type"] == "law_change" for ev in state.chronicle)

    # Reject a malformed AI patch (unknown hook): staging not committed, cooldown halved.
    class _BadProvider:
        async def generate(self, req):
            from udom.ai.provider import AIResponse

            return AIResponse(
                data={
                    "action": "add",
                    "law_id": "bad_escape",
                    "title": "Bad",
                    "text": "Bad",
                    "mechanics": "Bad",
                    "god_reply": "Never.",
                    "piety_cost": 50,
                    "rules": [
                        {"hook": "evil_hook", "effect": {"type": "message", "text": "nope"}}
                    ],
                },
                raw="{}",
                model="fake",
                latency_s=0.05,
            )

    state.offline_mode = False
    state.turn += pt.default_cooldown + 1
    before_piety = state.piety["solis"]
    bad = pray_at_altar(
        state,
        "solis",
        "Break the world",
        rules,
        source_rules_dir=STOCK_DIR,
        versions_root=versions_root,
        tracker=pt,
        provider=_BadProvider(),
    )
    assert not bad.accepted
    assert bad.message == REFUSAL_MESSAGE
    assert state.piety["solis"] == before_piety
    assert not (versions_root / "v2").exists()
    rem = pt.cooldown_remaining("solis", state.turn)
    assert 0 < rem < pt.default_cooldown


@pytest.mark.parametrize(
    ("effect", "law_id", "calls", "accepted"),
    [
        ({"type": "heal", "who": "actor", "stat": "pp"}, "soul_sip", 2, True),
        ({"type": "heal", "who": "actor", "stat": "pp", "amount": 2}, "core", 1, False),
    ],
)
def test_only_a_malformed_law_gets_a_second_try(
    effect: dict, law_id: str, calls: int, accepted: bool, tmp_path: Path
) -> None:
    prompts: list[str] = []

    class _Provider:
        async def generate(self, req: AIRequest) -> AIResponse:
            prompts.append(req.prompt)
            law = {
                "action": "add",
                "law_id": law_id,
                "title": "Soul sip",
                "text": "Kills give mana.",
                "mechanics": "Each kill gives 2 mana.",
                "god_reply": "Drink.",
                "rules": [
                    {"hook": "on_kill", "effect": effect | ({"amount": 2} if prompts[1:] else {})}
                ],
            }
            return AIResponse(data=law, raw="", model="fake", latency_s=0.0)

    rules = InProcessRules()
    state = new_game(rules, seed=9, pantheon=_sample_pantheon())
    state.offline_mode = False
    state.piety["solis"] = 50
    res = pray_at_altar(
        state,
        "solis",
        "Let killing give me mana",
        rules,
        source_rules_dir=STOCK_DIR,
        versions_root=tmp_path / "rules",
        provider=_Provider(),
    )
    assert (len(prompts), res.accepted) == (calls, accepted), res.errors
    if calls == 2:
        assert "effect.amount" in prompts[1]


def test_pray_patched_declarative_ruleset_loads_inprocess(tmp_path: Path) -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=13, pantheon=_sample_pantheon(), offline_mode=True)
    versions_root = tmp_path / "rules"
    res = pray_at_altar(
        state,
        "solis",
        "Grant me swift step and haste",
        rules,
        source_rules_dir=STOCK_DIR,
        versions_root=versions_root,
    )
    assert res.accepted and res.new_rules_dir is not None
    with RulesClient(res.new_rules_dir, require_manifest=True) as client:
        law_ids = [lw["id"] for lw in client.laws_metadata()]
        assert "pilgrim_pace" in law_ids


def _slay(state, rules, killer_id: int, tag: str) -> None:
    victim = Entity(
        id=state.entities.alloc_id(),
        name="Foe",
        kind="actor",
        glyph="f",
        color="red",
        stats={"hp": 0, "danger": 1},
        tags={tag, "a", "b"},
    )
    state.entities.add(victim)
    handle_post_effects(state, rules, killer_id, [victim.id])


def test_gods_judge_the_players_deeds_once_per_cooldown() -> None:
    rules = InProcessRules()
    gods = [
        {"id": "hunt", "name": "Hunt", "likes": ["beast"], "dislikes": []},
        {"id": "law", "name": "Law", "likes": ["paperwork"], "dislikes": ["person"]},
    ]
    state = new_game(rules, seed=5, pantheon=gods)
    player = state.player_id
    _slay(state, rules, player, "beast")
    tracker = GameEngine(state, rules, _FakeScreen([])).piety_tracker
    tracker.observe_new_events(state)
    assert not any(state.piety.values()), "events from before loading must not count"

    other = Entity(
        id=state.entities.alloc_id(), name="Wolf", kind="actor", glyph="w", color="red"
    )
    state.entities.add(other)
    _slay(state, rules, other.id, "beast")
    tracker.observe_new_events(state)
    assert not any(state.piety.values()), "a monster's kill is not the player's deed"

    _slay(state, rules, player, "beast")
    _slay(state, rules, player, "beast")
    _slay(state, rules, player, "humanoid")
    tracker.observe_new_events(state)
    assert (state.piety["hunt"], state.piety["law"]) == (3, -4)
    assert any("Hunt approves (+3 favor)" in str(m) for m in state.messages)

    state.turn += REACTION_COOLDOWN_TURNS
    _slay(state, rules, player, "beast")
    tracker.observe_new_events(state)
    assert state.piety["hunt"] == 6


def test_gm_is_only_asked_to_judge_what_the_engine_cannot() -> None:
    rules = InProcessRules()
    god = {"id": "g", "name": "G", "likes": ["kill", "rad_sipping"], "dislikes": ["discover"]}
    ctx = pack_gm_context(new_game(rules, seed=5, pantheon=[god]), rules)
    assert ctx["gods"] == [{"id": "g", "name": "G", "likes": ["rad sipping"], "dislikes": []}]
