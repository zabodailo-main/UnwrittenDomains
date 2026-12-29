"""Ask the model once whether a picture borrowed from the library shows the right thing."""

from __future__ import annotations

import asyncio
import threading
import time
from typing import TYPE_CHECKING

from udom.ai.budget import BudgetManager
from udom.ai.ollama_backend import is_local_model
from udom.ai.prompts import render_prompt
from udom.ai.provider import MODEL_OFF, AIProvider, AIRequest
from udom.gm.picture_files import subject_key

if TYPE_CHECKING:
    from udom.engine.game import GameState
    from udom.gm.picture_library import PictureLibrary

KIND = "picture_check"
_PER_REQUEST = 40
_PAUSE_S = 30.0  # Pictures borrowed shortly after each other share a request.
_MAX_FAILURES = 2


class PictureChecks:
    """Background requests about borrowed pictures. The library remembers the answers.

    The model compares names and descriptions, not pixels. That needs one short text request for
    many pictures and found more mistakes than a small local model that looks at them.
    """

    def __init__(
        self,
        library: PictureLibrary,
        provider: AIProvider | None = None,
        budget: BudgetManager | None = None,
    ) -> None:
        self._library = library
        self._provider = provider
        self._budget = budget
        self._open: dict[tuple[str, str], str] = {}
        self._asked: set[tuple[str, str]] = set()
        self._failures = 0
        self._next = 0.0
        self.thread: threading.Thread | None = None

    def add(self, picture_id: str, subject: str, desc: str = "") -> None:
        """Note a borrowed picture, unless its name or an earlier answer settles it."""
        pair = (picture_id, subject_key(subject))
        if pair in self._asked or pair in self._open:
            return
        name = self._library.name_of(picture_id)
        if not name or subject_key(name) == pair[1] or self._library.verdict(*pair) is not None:
            return
        self._open[pair] = f"{pair[1]} ({desc[:120]})" if desc else pair[1]

    def _model(self, model: str) -> str:
        if is_local_model(model):  # Small models guess here.
            handover = getattr(self._provider, "handover_model", None)
            return str(handover("flavor")) if callable(handover) else ""
        return "" if model in (MODEL_OFF, "offline") else model

    def ensure_started(self, state: GameState, model: str) -> None:
        """Ask about the noted pictures, if there are any and no request is running."""
        provider, budget = self._provider, self._budget
        if (
            not self._open
            or provider is None
            or state.offline_mode
            or self._failures >= _MAX_FAILURES
            or time.monotonic() < self._next
            or (self.thread is not None and self.thread.is_alive())
            or (budget is not None and not budget.can_spend("flavor"))
            or not (model := self._model(model))
        ):
            return
        self._next = time.monotonic() + _PAUSE_S
        pairs = list(self._open)[:_PER_REQUEST]
        wanted = [self._open.pop(p) for p in pairs]
        self._asked.update(pairs)  # What stays unanswered is asked again in the next session.

        def _worker() -> None:
            lines = [
                f"{n}. wanted: {want} | picture: {self._library.caption(pair[0])}"
                for n, (pair, want) in enumerate(zip(pairs, wanted, strict=True), 1)
            ]
            req = AIRequest(
                role="flavor",
                kind=KIND,
                schema_id=KIND,
                prompt=render_prompt(KIND, pairs="\n".join(lines)),
                model=model,
                max_latency_s=90.0,
            )
            try:
                resp = asyncio.run(provider.generate(req))
                if budget is not None:
                    budget.record("flavor", resp.usage)
            except Exception:
                self._failures += 1
                return
            entries = resp.data.get("pairs") if isinstance(resp.data, dict) else None
            if resp.error is not None or not isinstance(entries, list):
                self._failures += 1
                return
            said = {}
            for entry in entries:
                n = entry.get("n") if isinstance(entry, dict) else None
                if isinstance(n, int) and 1 <= n <= len(pairs) and isinstance(
                    entry.get("fits"), bool
                ):
                    said[pairs[n - 1]] = entry["fits"]
            self._library.remember(said)

        self.thread = threading.Thread(target=_worker, name="udom-picture-check", daemon=True)
        self.thread.start()
