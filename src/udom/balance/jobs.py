"""Simulation result cache and pauseable single-core background job runner."""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Callable
from concurrent.futures import Future
from pathlib import Path
from queue import Empty, Queue
from typing import Any


def cache_key(rules_version: int, entity_hash: str, bot: str, band_id: str) -> str:
    """Build a canonical cache key string."""
    return f"v{rules_version}:{entity_hash}:{bot}:{band_id}"


class SimCache:
    """JSON-serializable cache keyed by ``(rules_version, entity_hash, bot, band_id)``."""

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}

    def get(self, key: str) -> Any | None:
        return self._data.get(key)

    def put(self, key: str, value: Any) -> None:
        self._data[key] = value

    def invalidate_version(self, rules_version: int) -> int:
        """Drop all cached entries belonging to ``rules_version``."""
        prefix = f"v{rules_version}:"
        stale = [k for k in self._data if k.startswith(prefix)]
        for k in stale:
            del self._data[k]
        return len(stale)

    def invalidate_all(self) -> int:
        """Drop all entries (e.g. after a law patch in v1)."""
        count = len(self._data)
        self._data.clear()
        return count

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self._data, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> SimCache:
        cache = cls()
        if path.is_file():
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cache._data = raw
        return cache


class SimJobRunner:
    """Single-worker background simulation runner with pause/resume for input bursts."""

    def __init__(self, cache: SimCache | None = None, *, nice_level: int = 10) -> None:
        self.cache = cache if cache is not None else SimCache()
        self._nice_level = nice_level
        self._queue: Queue[tuple[str, Callable[[], Any], Future[Any]] | None] = Queue()
        self._paused = threading.Event()  # set = running, cleared = paused
        self._paused.set()
        self._stopped = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="udom-sim", daemon=True)
        self._thread.start()

    def pause(self) -> None:
        """Pause dequeuing new background jobs (e.g. during player input burst)."""
        self._paused.clear()

    def resume(self) -> None:
        """Resume dequeuing background jobs."""
        self._paused.set()

    def submit(self, key: str, fn: Callable[[], Any]) -> Future[Any]:
        """Submit ``fn`` under cache ``key``; returns immediately if already cached."""
        fut: Future[Any] = Future()
        cached = self.cache.get(key)
        if cached is not None:
            fut.set_result(cached)
            return fut
        self._queue.put((key, fn, fut))
        return fut

    def _loop(self) -> None:
        if self._nice_level > 0:
            try:
                os.nice(self._nice_level)
            except OSError:
                pass
        while not self._stopped.is_set():
            self._paused.wait(timeout=0.05)
            if not self._paused.is_set():
                continue
            try:
                item = self._queue.get(timeout=0.05)
            except Empty:
                continue
            if item is None:
                break
            key, fn, fut = item
            if fut.cancelled():
                continue
            cached = self.cache.get(key)
            if cached is not None:
                fut.set_result(cached)
                continue
            try:
                res = fn()
                self.cache.put(key, res)
                fut.set_result(res)
            except Exception as exc:
                fut.set_exception(exc)

    def shutdown(self, timeout_s: float = 5.0) -> None:
        """Stop the background worker cleanly."""
        self._stopped.set()
        self._paused.set()
        self._queue.put(None)
        self._thread.join(timeout=timeout_s)
