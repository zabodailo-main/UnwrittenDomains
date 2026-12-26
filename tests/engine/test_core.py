"""Property and unit tests for engine core (Rng, EntityStore, scheduler)."""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from udom.engine.entities import EntityStore
from udom.engine.game import GameState
from udom.engine.rng import Rng, RngManager
from udom.engine.scheduler import ACTION_COST, advance_until_ready, spend_energy


@given(seed=st.integers(min_value=0, max_value=(1 << 63) - 1))
def test_rng_determinism_and_roundtrip(seed: int) -> None:
    a = Rng(seed)
    b = Rng(seed)
    seq_a = [a.randint(1, 100) for _ in range(15)]
    seq_b = [b.randint(1, 100) for _ in range(15)]
    assert seq_a == seq_b

    snap = a.to_dict()
    c = Rng.from_dict(snap)
    assert [a.random() for _ in range(10)] == [c.random() for _ in range(10)]


@given(seed=st.integers(min_value=0, max_value=(1 << 63) - 1))
def test_rng_manager_named_substreams_isolated(seed: int) -> None:
    mgr = RngManager(seed)
    first = [mgr.stream("combat").randint(1, 20) for _ in range(5)]
    _ = [mgr.stream("loot").randint(1, 20) for _ in range(10)]
    restored = RngManager.from_dict(mgr.to_dict())
    assert mgr.stream("combat").next_u64() == restored.stream("combat").next_u64()

    fresh = RngManager(seed)
    assert first == [fresh.stream("combat").randint(1, 20) for _ in range(5)]


@given(
    n_actors=st.integers(min_value=2, max_value=6),
    speed=st.integers(min_value=25, max_value=200),
    ticks=st.integers(min_value=20, max_value=120),
)
@settings(max_examples=40)
def test_scheduler_fair_for_equal_speed(n_actors: int, speed: int, ticks: int) -> None:
    store = EntityStore()
    actors = [
        store.create("actor", f"a{i}", "@", "white", pos=("lvl:0", i, 0))
        for i in range(n_actors)
    ]
    speeds = {a.id: speed for a in actors}
    counts = {a.id: 0 for a in actors}
    for _ in range(ticks):
        actor = advance_until_ready(actors, speeds)
        assert actor is not None
        spend_energy(actor, ACTION_COST)
        counts[actor.id] += 1
    assert max(counts.values()) - min(counts.values()) <= 1


def test_scheduler_proportional_to_speed() -> None:
    store = EntityStore()
    fast = store.create("actor", "fast", "f", "yellow", pos=("lvl:0", 0, 0))
    slow = store.create("actor", "slow", "s", "grey", pos=("lvl:0", 1, 0))
    actors = [fast, slow]
    speeds = {fast.id: 200, slow.id: 100}
    counts = {fast.id: 0, slow.id: 0}
    for _ in range(300):
        actor = advance_until_ready(actors, speeds)
        assert actor is not None
        spend_energy(actor, ACTION_COST)
        counts[actor.id] += 1
    assert counts[fast.id] == 200
    assert counts[slow.id] == 100


def test_entity_store_roundtrip_and_queries() -> None:
    store = EntityStore()
    hero = store.create("actor", "Hero", "@", "white", pos=("lvl:1", 2, 3), tags={"player"})
    sword = store.create("item", "Sword", "/", "cyan", pos=("lvl:1", 2, 3))
    altar = store.create("feature", "Altar", "_", "magenta", pos=("lvl:1", 4, 5))
    assert store.actor_at("lvl:1", 2, 3) is hero
    assert store.items_on("lvl:1") == [sword]
    assert store.features_on("lvl:1") == [altar]

    rebuilt = EntityStore.from_dict(store.to_dict())
    assert len(rebuilt) == 3
    assert rebuilt.require(hero.id).to_dict() == hero.to_dict()
    state = GameState(run_id="r1", seed=42, player_id=hero.id, entities=rebuilt, rng=RngManager(42))
    state.add_message("Welcome.")
    assert state.messages[0].text == "Welcome."
