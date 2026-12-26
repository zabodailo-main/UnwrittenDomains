"""Tests for FrontierQueue priority ordering, cancellation, background worker, and persistence."""

from __future__ import annotations

from pathlib import Path

from udom.gen.queue import FrontierQueue, GenTask


def test_priority_cancellation_and_persistence(tmp_path: Path) -> None:
    q = FrontierQueue()
    q.enqueue(GenTask("far", "overworld_chunk", "ow:3,0", distance=3))
    q.enqueue(GenTask("story", "level", "dng:1:2", distance=1, story_relevant=True))
    q.enqueue(GenTask("quest", "level", "dng:2:1", distance=1, quest_relevant=True))

    # Quest-relevant at distance 1 beats story-relevant and farther tasks.
    assert q.next_pending().task_id == "quest"  # type: ignore[union-attr]
    assert q.cancel_farther_than(2) == 1
    assert q.get("far").status == "cancelled"  # type: ignore[union-attr]

    path = tmp_path / "queue.json"
    q.save(path)
    loaded = FrontierQueue.load(path)
    assert loaded.next_pending().task_id == "quest"  # type: ignore[union-attr]
    assert loaded.get("far").status == "cancelled"  # type: ignore[union-attr]


def test_background_worker_completes_tasks() -> None:
    import time

    async def worker(task: GenTask) -> dict[str, str]:
        return {"generated": task.target_id}

    q = FrontierQueue(worker_fn=worker)
    q.enqueue(GenTask("t1", "flavor", "ow:0,1", distance=1))
    q.start_background()
    try:
        deadline = time.monotonic() + 2.0
        drained: list[GenTask] = []
        while time.monotonic() < deadline and not drained:
            drained = q.drain_completed()
            if not drained:
                time.sleep(0.02)
        assert len(drained) == 1
        assert drained[0].status == "done"
        assert drained[0].result == {"generated": "ow:0,1"}
    finally:
        q.stop_background()
