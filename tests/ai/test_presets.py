"""Model presets, tasks that are switched off, and what they block."""

from __future__ import annotations

import asyncio
import json
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from udom.ai.budget import BudgetManager
from udom.ai.cache import CachedAIProvider
from udom.ai.cli_backend import ImageResult
from udom.ai.ollama_backend import OllamaBackend, RoutingAIProvider, is_local_model
from udom.ai.presets import (
    PRESET_IDS,
    apply_model_preset,
    compute_preset_models,
    match_model_preset,
)
from udom.ai.provider import ROLES, AIRequest, AIResponse
from udom.config import LOCAL_ROLES, load_settings, load_user_pinned_roles
from udom.engine.game import new_game
from udom.gen.pipeline import GenesisConfig, run_genesis
from udom.gm.illustrator import Illustrator
from udom.gods.prayer import pray_at_altar
from udom.rules.client import STOCK_DIR, InProcessRules
from udom.ui.screen import BufferScreen
from udom.ui.views.settings import run_settings_view

LOCAL = ["phi4-mini:latest"]


class _Agy:
    def __init__(self) -> None:
        self.calls: list[AIRequest] = []

    async def generate(self, req: AIRequest) -> AIResponse:
        self.calls.append(req)
        return AIResponse(data=None, raw="", model=req.model, latency_s=0.0, error="stub")

    def generate_image(self, prompt: str, **_: object) -> ImageResult:
        raise AssertionError("no picture may be drawn")


def _router(settings: dict, agy: _Agy) -> RoutingAIProvider:
    return RoutingAIProvider(
        agy_backend=agy,
        ollama_backend=OllamaBackend(role_config=settings["roles"]),
        role_config=settings["roles"],
        local_settings=settings["local_ai"],
    )


def _view(settings: dict, keys: list[str], tmp_path: Path, local: list[str]) -> BufferScreen:
    scr = BufferScreen(154, 41, keys=[*keys, "ESC"])
    run_settings_view(scr, settings, path=tmp_path / "s.json", local_models=local)
    return scr


@pytest.mark.parametrize("ollama_on", [True, False])
def test_local_only_never_goes_online(
    ollama_on: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _down(*_: object, **__: object) -> None:
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(urllib.request, "urlopen", _down)
    settings = load_settings(tmp_path / "none.json")
    settings["local_ai"]["enabled"] = ollama_on
    apply_model_preset(settings, "local_only")
    agy = _Agy()
    router = _router(settings, agy)
    for role in ROLES:
        req = AIRequest(role=role, kind=role, schema_id="gm_chat", prompt="hi")
        assert asyncio.run(router.generate(req)).data is None
    assert router.generate_image("goblin").data is None
    assert router.handover_model("gm") == ""

    cached = CachedAIProvider(router, tmp_path / "cache")
    problems: list[str] = []
    out = asyncio.run(
        run_genesis(
            cached,
            BudgetManager(),
            GenesisConfig(theme="Salt marsh", seed=3),
            tmp_path / "rules",
            mode="layered",
            on_progress=lambda e, p: problems.append(p["text"]) if e == "problem" else None,
            themed=True,
            scene_size=(60, 12),
        )
    )
    assert out.pantheon and out.rules_dir.is_dir()
    assert (agy.calls, problems) == ([], [])


def test_switched_off_drawing_is_explained(tmp_path: Path) -> None:
    from tests.ui.gallery import sample_world

    _, state, budget = sample_world()
    state.offline_mode = False
    settings = load_settings(tmp_path / "none.json")
    illustrator = Illustrator(_router(settings, _Agy()), budget, gallery_dir=tmp_path)
    assert "Drawing is off" not in illustrator.unavailable_reason(state)
    apply_model_preset(settings, "mostly_local", LOCAL)
    assert "Drawing is off" in illustrator.unavailable_reason(state)


def test_every_preset_is_recognized_and_leaving_local_only_restores_fallbacks(
    tmp_path: Path,
) -> None:
    settings = load_settings(tmp_path / "none.json")
    settings["roles"]["genesis"]["fallback_model"] = "gemini-4-carbon-high"
    before = {r: c["fallback_model"] for r, c in settings["roles"].items()}
    for preset in PRESET_IDS:
        apply_model_preset(settings, preset, LOCAL)
        settings["model_preset"] = ""
        assert match_model_preset(settings, LOCAL) == preset
    assert {r: c["fallback_model"] for r, c in settings["roles"].items()} == before
    settings["roles"]["gm"]["model"] = "ollama:qwen3.5:4b"
    assert match_model_preset(settings, LOCAL) == "custom"


def test_settings_cycle_presets_and_keep_a_custom_choice(tmp_path: Path) -> None:
    settings = load_settings(tmp_path / "none.json")
    apply_model_preset(settings, "balanced", LOCAL)
    scr = _view(settings, ["RIGHT", "s"], tmp_path, LOCAL)
    assert "[o] AI Models     : Online light 4/6" in scr.render_text()
    assert settings["model_preset"] == "online_light"
    assert load_settings(tmp_path / "s.json")["model_preset"] == "online_light"
    _view(settings, ["o", "o", "o"], tmp_path, LOCAL)
    assert settings["model_preset"] == "local_only", "it wraps around"

    settings["roles"]["genesis"]["model"] = "gemini-4-neon-low"
    own = json.dumps(settings["roles"])
    _view(settings, ["o"], tmp_path, LOCAL)
    assert settings["model_preset"] == "local_only"
    settings["roles"] = json.loads(own)
    _view(settings, ["d", "LEFT", "LEFT", "LEFT"], tmp_path, LOCAL)
    assert settings["model_preset"] == "custom"
    assert json.dumps(settings["roles"]) == own


def test_local_switch_reapplies_the_current_preset(tmp_path: Path) -> None:
    settings = load_settings(tmp_path / "none.json")
    apply_model_preset(settings, "local_only", LOCAL)
    _view(settings, ["l"], tmp_path, LOCAL)
    assert {settings["roles"][r]["model"] for r in LOCAL_ROLES} == {"off"}
    _view(settings, ["l"], tmp_path, LOCAL)
    assert all(is_local_model(settings["roles"][r]["model"]) for r in LOCAL_ROLES)
    assert settings["model_preset"] == "local_only"


def test_the_local_model_can_be_changed_for_all_its_tasks(tmp_path: Path) -> None:
    pulled = ["qwen3.5:4b", "phi4-mini:latest"]
    settings = load_settings(tmp_path / "none.json")
    settings["local_ai"]["model"] = pulled[0]
    apply_model_preset(settings, "mostly_local", pulled)
    online = settings["roles"]["genesis"]["model"]
    scr = _view(settings, ["L", "s"], tmp_path, pulled)
    assert "[l/L] Local Ollama: ON (phi4-mini:latest" in scr.render_text()
    saved = load_settings(tmp_path / "s.json")
    for cfg in (settings, saved):
        assert cfg["local_ai"]["model"] == pulled[1] and cfg["model_preset"] == "mostly_local"
        assert {cfg["roles"][r]["model"] for r in ("gm", "flavor")} == {f"ollama:{pulled[1]}"}
        assert cfg["roles"]["genesis"]["model"] == online
    _view(settings, ["o", "LEFT"], tmp_path, pulled)
    assert settings["roles"]["gm"]["model"] == f"ollama:{pulled[1]}", "presets keep it"

    # A Custom choice changes too, also while a preset is tried out.
    settings["roles"]["genesis"]["model"] = "gemini-4-neon-low"
    _view(settings, ["d", "L", "LEFT", "LEFT", "LEFT"], tmp_path, pulled)
    assert settings["model_preset"] == "custom"
    assert settings["roles"]["gm"]["model"] == f"ollama:{pulled[0]}"
    assert settings["roles"]["genesis"]["model"] == "gemini-4-neon-low"


def test_a_capable_local_model_builds_worlds_and_answers_prayers(tmp_path: Path) -> None:
    pulled = ["gemma4:12b", "phi4-mini:latest"]
    settings = load_settings(tmp_path / "none.json")
    settings["local_ai"]["model"] = pulled[0]

    def rare() -> list[tuple[str, str | None]]:
        roles = settings["roles"]
        return [(roles[r]["model"], roles[r]["fallback_model"]) for r in ("genesis", "law_patch")]

    apply_model_preset(settings, "local_only", pulled)
    able = [("ollama:gemma4:12b", None)] * 2
    assert rare() == able
    assert settings["roles"]["illustration"]["model"] == "off"

    _view(settings, ["L"], tmp_path, pulled)
    assert [model for model, _ in rare()] == ["off", "off"]
    _view(settings, ["L"], tmp_path, pulled)
    assert rare() == able and settings["model_preset"] == "local_only"

    # Local only had these tasks off, whatever the model. A choice of one's own stays.
    path = tmp_path / "old.json"
    for role in ("genesis", "law_patch"):
        settings["roles"][role]["model"] = "off"
    path.write_text(json.dumps(settings), encoding="utf-8")
    own = {**settings, "model_preset": "custom"}
    settings = load_settings(path)
    assert rare() == able
    path.write_text(json.dumps(own), encoding="utf-8")
    assert load_settings(path)["roles"]["genesis"]["model"] == "off"


@pytest.mark.parametrize(
    ("enabled", "pulled", "note"),
    [
        (True, ["qwen3.5:4b"], "is the only local model"),
        (True, [], "has no model yet"),
        (False, ["qwen3.5:4b", "phi4-mini"], "Press l to switch it on"),
        (True, ["qwen3.5:4b", "phi4-mini"], "No task uses it now"),
    ],
)
def test_changing_the_local_model_explains_itself(
    enabled: bool, pulled: list[str], note: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("udom.ui.views.settings._probe_local_models", lambda _: [])
    settings = load_settings(tmp_path / "none.json")
    settings["local_ai"].update(enabled=enabled, model="qwen3.5:4b")
    apply_model_preset(settings, "online_strong", pulled)
    roles = json.dumps(settings["roles"])
    assert note in _view(settings, ["L"], tmp_path, pulled).render_text()
    assert json.dumps(settings["roles"]) == roles


@pytest.mark.parametrize(
    ("saved", "preset"),
    [({"smart_model_defaults": False}, "custom"), ({"smart_model_defaults": True}, "balanced")],
)
def test_settings_of_older_versions_migrate(saved: dict, preset: str, tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text(json.dumps(saved), encoding="utf-8")
    assert load_settings(path)["model_preset"] == preset


def test_prayers_use_the_model_from_the_settings(tmp_path: Path) -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=5, pantheon=[{"id": "ash", "name": "Ash"}])
    state.offline_mode = False
    settings = load_settings(tmp_path / "none.json")
    settings["roles"]["law_patch"]["model"] = "gemini-4-neon-high"
    agy = _Agy()
    god = "ash"
    state.piety[god] = 100

    def pray() -> None:
        pray_at_altar(
            state,
            god,
            "Let fire heal me",
            rules,
            source_rules_dir=STOCK_DIR,
            versions_root=tmp_path / "v",
            provider=_router(settings, agy),
        )

    pray()
    # An empty model means the one configured for the role.
    assert [(c.model, c.max_latency_s) for c in agy.calls] == [("", 60.0)]
    assert compute_preset_models(settings, "full_throttle")["law_patch"] == "gemini-4-neon-high"


def _older_file(path: Path, preset: str, **models: str) -> dict:
    """Settings as the game wrote them when there were still ten tasks."""
    local = "ollama:gemma4:12b"
    roles = {
        **dict.fromkeys(("gm", "flavor", "content", "map", "summarize"), local),
        **dict.fromkeys(("genesis", "law_patch", "arc"), "gemini-4-neon-medium"),
        **dict.fromkeys(("illustration", "loading_art"), "gemini-4-hydrogen-low"),
        **models,
    }
    raw = {
        "model_preset": preset,
        "local_ai": {"model": "gemma4:12b", "default_roles": ["gm", "flavor"]},
        "roles": {r: {"model": m, "fallback_model": None, "cap": 7} for r, m in roles.items()},
    }
    path.write_text(json.dumps(raw), encoding="utf-8")
    return load_settings(path)


@pytest.mark.parametrize("preset", PRESET_IDS)
def test_older_settings_keep_their_preset(preset: str, tmp_path: Path) -> None:
    online = {} if preset in ("local_only", "mostly_local", "balanced") else {
        role: "gemini-helium-low" for role in ("gm", "flavor", "content", "map", "summarize")
    }
    settings = _older_file(tmp_path / "old.json", preset, **online)
    assert set(settings["roles"]) == set(ROLES)
    assert match_model_preset(settings) == preset
    assert settings["roles"]["genesis"]["cap"] == 7, "limits set by hand stay"
    assert is_local_model(settings["roles"]["autopilot"]["model"]) is not bool(online)


def test_older_custom_choice_is_split_and_not_replaced(tmp_path: Path) -> None:
    settings = _older_file(tmp_path / "old.json", "custom", gm="gemini-4-neon-high")
    models = {role: cfg["model"] for role, cfg in settings["roles"].items()}
    assert models["gm"] == models["autopilot"] == "gemini-4-neon-high"
    assert models["flavor"] == models["minor"] == models["content"] == "ollama:gemma4:12b"
    assert settings["local_ai"]["default_roles"] == ["gm", "flavor", "autopilot"]
    pinned = load_user_pinned_roles(tmp_path / "old.json")
    assert {"autopilot", "minor"} <= pinned

    by_hand = tmp_path / "hand.json"
    by_hand.write_text(
        '{"model_preset": "balanced", "roles": {"gm": {"model": "gemini-4-neon-low"}}}',
        encoding="utf-8",
    )
    roles = load_settings(by_hand)["roles"]
    assert roles["gm"]["model"] == roles["autopilot"]["model"] == "gemini-4-neon-low"


def test_old_saves_count_only_the_tasks_that_exist() -> None:
    old = BudgetManager.from_dict(
        {"caps": {"gm": 0, "flavor": 600, "arc": 60, "map": 400}, "used": {"flavor": 600}}
    )
    assert set(old.caps) == set(ROLES)
    assert old.used["flavor"] == 600 and not old.can_spend("flavor") and old.can_spend("minor")
