"""Tests for frozen Rules API v1 public surface and IPC serialization."""

from __future__ import annotations

import ast
from pathlib import Path

from udom.rules import api


def test_api_version_and_exports() -> None:
    assert api.API_VERSION == 1
    expected = {
        "API_VERSION",
        "HOOK_NAMES",
        "VALUE_HOOKS",
        "Rng",
        "Snapshot",
        "Ctx",
        "ops",
        "clamp",
        "chebyshev",
        "manhattan",
        "dice",
        "safe_floor",
    }
    assert set(api.__all__) == expected
    for name in expected:
        assert hasattr(api, name)


def test_api_module_has_zero_udom_imports() -> None:
    src = Path(api.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("udom")
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            assert not mod.startswith("udom")


def test_snapshot_and_ctx_roundtrip() -> None:
    actor = api.Snapshot(
        id=1,
        kind="actor",
        name="Hero",
        tags=("player",),
        stats={"hp": 25.0, "str": 12.0},
        statuses={"blessed": {"turns_left": 5, "data": {}}},
        state={"kills": 2},
        equipment={"main_hand": {"id": 9, "name": "Sword"}},
        inventory=({"id": 10, "name": "Potion"},),
        faction="player",
        pos=("lvl:1", 3, 4),
    )
    target = api.Snapshot(id=2, kind="actor", name="Rat", stats={"hp": 7.0})
    ctx = api.Ctx(
        rng=api.Rng(123),
        turn=42,
        actor=actor,
        target=target,
        targets=(target,),
        weapon={"id": 9, "name": "Sword"},
        item={"id": 10, "name": "Potion"},
        ability_id="power_strike",
        terrain_id="floor",
        stat_or_skill="athletics",
        difficulty=12,
        extra={"note": "ok"},
    )
    restored = api.Ctx.from_dict(ctx.to_dict(), api.Rng(123))
    assert restored.to_dict() == ctx.to_dict()
    assert restored.rng.randint(1, 100) == api.Rng(123).randint(1, 100)
