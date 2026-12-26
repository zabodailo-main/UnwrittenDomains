"""Prioritized background frontier generation queue with persistence (M5.5)."""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class GenTask:
    """One frontier generation request scheduled ahead of the player."""

    task_id: str
    kind: str  # overworld_chunk | level | entity_batch | flavor
    target_id: str
    distance: int = 1
    quest_relevant: bool = False
    story_relevant: bool = False
    status: str = "pending"  # pending | running | done | cancelled | failed
    payload: dict[str, Any] = field(default_factory=dict)
    result: dict[str, Any] | None = None
    error: str | None = None

    def priority_key(self) -> tuple[int, int, int, str]:
        return (
            self.distance,
            0 if self.quest_relevant else 1,
            0 if self.story_relevant else 1,
            self.task_id,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "kind": self.kind,
            "target_id": self.target_id,
            "distance": self.distance,
            "quest_relevant": self.quest_relevant,
            "story_relevant": self.story_relevant,
            "status": self.status,
            "payload": dict(self.payload),
            "result": dict(self.result) if self.result is not None else None,
            "error": self.error,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> GenTask:
        return cls(
            task_id=str(data["task_id"]),
            kind=str(data["kind"]),
            target_id=str(data["target_id"]),
            distance=int(data.get("distance", 1)),
            quest_relevant=bool(data.get("quest_relevant", False)),
            story_relevant=bool(data.get("story_relevant", False)),
            status=str(data.get("status", "pending")),
            payload=dict(data.get("payload", {})),
            result=dict(data["result"]) if isinstance(data.get("result"), dict) else None,
            error=data.get("error"),
        )


class FrontierQueue:
    """Thread-safe prioritized queue with optional background asyncio execution."""

    def __init__(
        self,
        worker_fn: Callable[[GenTask], Awaitable[dict[str, Any]]] | None = None,
    ) -> None:
        self._worker_fn = worker_fn
        self._lock = threading.Lock()
        self._tasks: dict[str, GenTask] = {}
        self._completed: list[GenTask] = []
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def enqueue(self, task: GenTask) -> None:
        with self._lock:
            existing = self._tasks.get(task.task_id)
            if existing is not None and existing.status in ("pending", "running", "done"):
                return
            self._tasks[task.task_id] = task

    def cancel(self, task_id: str) -> bool:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None or task.status not in ("pending",):
                return False
            task.status = "cancelled"
            return True

    def cancel_farther_than(self, max_distance: int) -> int:
        count = 0
        with self._lock:
            for task in self._tasks.values():
                if task.status == "pending" and task.distance > max_distance:
                    task.status = "cancelled"
                    count += 1
        return count

    def next_pending(self) -> GenTask | None:
        with self._lock:
            pending = [t for t in self._tasks.values() if t.status == "pending"]
            if not pending:
                return None
            pending.sort(key=lambda t: t.priority_key())
            return pending[0]

    def drain_completed(self) -> list[GenTask]:
        with self._lock:
            out = list(self._completed)
            self._completed.clear()
            return out

    def get(self, task_id: str) -> GenTask | None:
        with self._lock:
            return self._tasks.get(task_id)

    async def process_one(self) -> GenTask | None:
        if self._worker_fn is None:
            return None
        with self._lock:
            pending = [t for t in self._tasks.values() if t.status == "pending"]
            if not pending:
                return None
            pending.sort(key=lambda t: t.priority_key())
            task = pending[0]
            task.status = "running"

        try:
            res = await self._worker_fn(task)
            with self._lock:
                task.status = "done"
                task.result = res
                self._completed.append(task)
        except Exception as exc:
            with self._lock:
                task.status = "failed"
                task.error = f"{type(exc).__name__}: {exc}"
                self._completed.append(task)
        return task

    def start_background(self) -> None:
        if self._worker_fn is None or self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run_loop, name="udom-frontier", daemon=True)
        self._thread.start()

    def _run_loop(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            while not self._stop.is_set():
                task = loop.run_until_complete(self.process_one())
                if task is None:
                    self._stop.wait(timeout=0.05)
        finally:
            loop.close()

    def stop_background(self, timeout_s: float = 3.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout_s)
            self._thread = None

    def to_dict(self) -> dict[str, Any]:
        with self._lock:
            return {"tasks": [t.to_dict() for t in self._tasks.values()]}

    @classmethod
    def from_dict(
        cls,
        data: dict[str, Any],
        worker_fn: Callable[[GenTask], Awaitable[dict[str, Any]]] | None = None,
    ) -> FrontierQueue:
        q = cls(worker_fn=worker_fn)
        for raw in data.get("tasks", ()):
            task = GenTask.from_dict(raw)
            if task.status == "running":
                task.status = "pending"
            q._tasks[task.task_id] = task
        return q

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), indent=2) + "\n", encoding="utf-8")

    @classmethod
    def load(
        cls,
        path: Path,
        worker_fn: Callable[[GenTask], Awaitable[dict[str, Any]]] | None = None,
    ) -> FrontierQueue:
        if not path.is_file():
            return cls(worker_fn=worker_fn)
        return cls.from_dict(json.loads(path.read_text(encoding="utf-8")), worker_fn=worker_fn)
