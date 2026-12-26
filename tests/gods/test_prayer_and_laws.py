"""Tests for M8: pantheon, altars, piety tracker, law patch guardrails, and prayer flow."""

from __future__ import annotations

from pathlib import Path

import pytest

from udom.engine.game import GameEngine, new_game
from udom.gen.validators.patch import MAX_ACTIVE_LAWS, validate_law_patch
from udom.gods.pantheon import altar_god_for_pos, convert_altar, desecrate_altar
from udom.gods.piety import PietyTracker
from udom.gods.prayer import REFUSAL_MESSAGE, pray_at_altar, pray_stock_blessing
from udom.rules.client import STOCK_DIR, InProcessRules, RulesClient
from udom.rules.manifest import verify_manifest
from udom.sandbox.bwrap import is_bwrap_available
from udom.ui.keymap import DEFAULT_KEYMAP, Keymap

BWRAP_OK, BWRAP_REASON = is_bwrap_available()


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
    assert changes["solis"] == -1  # +3 like, -4 dislike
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
        {"action": "remove", "law_id": "great_oath", "code": ""}, laws, god_id="solis"
    ).ok
    assert not validate_law_patch(
        {"action": "replace", "law_id": "minor_ash", "code": "LAW={}"}, laws, god_id="solis"
    ).ok
    assert not validate_law_patch(
        {"action": "add", "law_id": "core.py", "code": "LAW={}"}, laws, god_id="solis"
    ).ok
    full = [{"id": f"l{i}", "great": False} for i in range(MAX_ACTIVE_LAWS)]
    assert not validate_law_patch(
        {"action": "add", "law_id": "one_more", "code": "LAW={}"}, full
    ).ok
    assert validate_law_patch(
        {"action": "add", "law_id": "good_law", "code": "LAW = {'id': 'good_law'}"}, laws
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
        require_sandbox=False,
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

    # Reject a malformed AI patch: staging deleted, zero piety cost, cooldown halved.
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
                    "code": "import os\nLAW = {'id': 'bad_escape'}\n",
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
        require_sandbox=False,
    )
    assert not bad.accepted
    assert bad.message == REFUSAL_MESSAGE
    assert state.piety["solis"] == before_piety
    assert not (versions_root / "v2").exists()
    rem = pt.cooldown_remaining("solis", state.turn)
    assert 0 < rem < pt.default_cooldown


@pytest.mark.skipif(not BWRAP_OK, reason=BWRAP_REASON)
def test_pray_patched_ruleset_executes_in_live_bwrap(tmp_path: Path) -> None:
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
        require_sandbox=True,
    )
    assert res.accepted and res.new_rules_dir is not None
    client = RulesClient(res.new_rules_dir)
    try:
        law_ids = [lw["id"] for lw in client.laws_metadata()]
        assert "pilgrim_pace" in law_ids
    finally:
        client.close()


def test_keymap_pray_binding() -> None:
    km = Keymap(DEFAULT_KEYMAP)
    assert km.resolve("P") == "pray"
    rules = InProcessRules()
    state = new_game(rules, seed=1)
    engine = GameEngine(state, rules, _FakeScreen([]), keymap=km)
    assert engine.handle_player_key("P") == 0
    assert any("altar" in m.text.lower() for m in state.messages)


def test_pray_stock_blessing_and_engine_without_bwrap(monkeypatch: pytest.MonkeyPatch) -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=21, pantheon=_sample_pantheon(), offline_mode=False)
    state.piety["solis"] = 20
    player = state.player()
    player.stats["hp"] = 5.0
    player.stats["pp"] = 1.0
    pt = PietyTracker(rules.define())

    res = pray_stock_blessing(state, "solis", "Heal my wounds", rules, tracker=pt)
    assert res.accepted
    assert res.new_rules_dir is None
    assert state.rules_dir is None
    assert player.stats["hp"] > 5.0
    assert player.stats["pp"] > 1.0
    assert state.piety["solis"] < 20
    assert state.piety["nox"] < 0
    assert any(ev["type"] == "pray" for ev in state.chronicle)

    # Engine._run_pray falls back to pray_stock_blessing when bwrap is missing.
    monkeypatch.setattr("udom.sandbox.bwrap.is_bwrap_available", lambda: (False, "no bwrap"))
    lvl = state.current_level()
    px, py = player.pos[1], player.pos[2]
    lvl.terrain[lvl.index(px, py)] = "altar"
    state.turn += pt.default_cooldown + 1
    player.stats["hp"] = 5.0
    screen = _FakeScreen(["b", "l", "e", "s", "s", "ENTER"])
    engine = GameEngine(state, rules, screen, keymap=Keymap(DEFAULT_KEYMAP))
    assert engine.handle_player_key("P") > 0
    assert player.stats["hp"] > 5.0
    assert state.rules_dir is None
