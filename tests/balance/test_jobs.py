"""Tests for simulation caching and pauseable background job runner."""

from __future__ import annotations

from pathlib import Path

from udom.balance.jobs import SimCache, SimJobRunner, cache_key


def test_sim_cache_persistence_and_invalidation(tmp_path: Path) -> None:
    cache = SimCache()
    k1 = cache_key(1, "abc", "survivor", "d1")
    k2 = cache_key(2, "abc", "survivor", "d1")
    cache.put(k1, {"win_rate": 0.72})
    cache.put(k2, {"win_rate": 0.68})

    out = tmp_path / "sim_cache.json"
    cache.save(out)
    loaded = SimCache.load(out)
    assert loaded.get(k1) == {"win_rate": 0.72}
    assert loaded.invalidate_version(1) == 1
    assert loaded.get(k1) is None
    assert loaded.get(k2) == {"win_rate": 0.68}
    assert loaded.invalidate_all() == 1
    assert loaded.get(k2) is None


def test_job_runner_executes_caches_and_pauses() -> None:
    calls = 0

    def work() -> dict[str, int]:
        nonlocal calls
        calls += 1
        return {"ok": 1}

    runner = SimJobRunner(nice_level=0)
    try:
        key = cache_key(1, "m1", "brute", "d1")
        f1 = runner.submit(key, work)
        assert f1.result(timeout=2.0) == {"ok": 1}
        assert calls == 1

        # Second submit hits cache without calling work().
        f2 = runner.submit(key, work)
        assert f2.result(timeout=2.0) == {"ok": 1}
        assert calls == 1

        runner.pause()
        k2 = cache_key(1, "m2", "brute", "d1")
        f3 = runner.submit(k2, work)
        assert not f3.done()
        runner.resume()
        assert f3.result(timeout=2.0) == {"ok": 1}
        assert calls == 2
    finally:
        runner.shutdown()
