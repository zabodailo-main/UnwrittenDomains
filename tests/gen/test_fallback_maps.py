"""Tests for map validators and all procedural fallback map generators."""

from __future__ import annotations

from udom.engine.actions import terrain_map
from udom.engine.entities import EntityStore
from udom.engine.level import Level
from udom.engine.rng import Rng
from udom.gen.fallback.bsp import generate_bsp
from udom.gen.fallback.caves import generate_caves
from udom.gen.fallback.overworld import generate_overworld_chunk
from udom.gen.fallback.town import generate_town
from udom.gen.fallback.tunnels import generate_tunnels
from udom.gen.validators.map import validate_level
from udom.rules.client import InProcessRules


def test_all_fallback_generators_pass_validator_many_seeds() -> None:
    rules = InProcessRules()
    rdef = rules.define()
    tdefs = terrain_map(rdef)

    for seed in range(1, 21):
        store = EntityStore()
        bsp, _, _ = generate_bsp(f"bsp:{seed}", "BSP", 2, rdef, store, Rng(seed))
        assert validate_level(bsp, tdefs, store.actors_on(bsp.id)).ok, f"bsp seed={seed}"

        cave, _, _ = generate_caves(f"cave:{seed}", "Cave", 2, rdef, store, Rng(seed + 100))
        assert validate_level(cave, tdefs, store.actors_on(cave.id)).ok, f"cave seed={seed}"

        tun, _, _ = generate_tunnels(f"tun:{seed}", "Tun", 2, rdef, store, Rng(seed + 200))
        assert validate_level(tun, tdefs, store.actors_on(tun.id)).ok, f"tun seed={seed}"

        town, _ = generate_town(f"town:{seed}", "Town", rdef, store, Rng(seed + 300))
        assert validate_level(town, tdefs, store.actors_on(town.id)).ok, f"town seed={seed}"

        ow = generate_overworld_chunk(seed, seed % 3 - 1, seed // 7 - 1, rdef)
        assert validate_level(ow, tdefs).ok, f"overworld seed={seed}"


def test_validator_rejects_broken_maps() -> None:
    tdefs = terrain_map(InProcessRules().define())
    # Disconnected stairs + unknown terrain + entity on wall.
    terrain = ["floor"] * (12 * 10)
    for y in range(10):
        terrain[y * 12 + 6] = "wall"
    terrain[0] = "lava_bogus"
    lvl = Level(
        id="bad",
        kind="dungeon",
        name="Bad",
        danger=1,
        width=12,
        height=10,
        terrain=terrain,
        exits=[{"pos": [2, 2], "kind": "up"}, {"pos": [9, 2], "kind": "down"}],
    )
    store = EntityStore()
    store.create("actor", "Stuck", "r", "red", pos=("bad", 6, 5))
    res = validate_level(lvl, tdefs, store.all())
    assert not res.ok
    joined = "\n".join(res.errors)
    assert "unknown terrain" in joined
    assert "unreachable" in joined
    assert "impassable" in joined

    oversized = Level(
        id="big", kind="dungeon", name="Big", danger=1, width=200, height=10, terrain=["floor"]
    )
    assert not validate_level(oversized, tdefs).ok
