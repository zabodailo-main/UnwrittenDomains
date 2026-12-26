"""Background illustrations: one AI sprite sheet is sliced into many ASCII pictures."""

from __future__ import annotations

import json
import os
import re
import threading
import time
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from udom.ai.budget import BudgetManager
from udom.ai.prompts import render_prompt
from udom.config import ROLE_DEFAULTS, data_dir
from udom.gm.chat import _append_chat
from udom.ui.art import pillow_available, slice_sheet

if TYPE_CHECKING:
    from udom.engine.game import GameState

# agy drew 100 of 100 sprites correctly at 10x10 for the price of one (docs/spikes/agy.md).
SHEET_GRID = 10
MAX_SUBJECT_CHARS = 300

# Fills the cells left over in worlds whose content pack brings no ``sights`` of its own.
_COMMON_SUBJECTS = (
    "Town: walled frontier town with a gate",
    "Dungeon: dark stone dungeon entrance",
    "Cave: rocky cave mouth",
    "Altar: carved stone altar with candles",
    "Stairs: stone stairs leading down",
    "Forest: dense dark trees",
    "Mountain: snowy peak",
    "Swamp: murky swamp with reeds",
    "Lava: glowing lava pool",
    "Merchant: traveling merchant with a pack",
    "Innkeeper: cheerful innkeeper with a mug",
    "Guard: town guard with a spear",
    "Blacksmith: blacksmith at an anvil",
    "Tavern: cozy timber tavern",
    "Shrine: small roadside shrine",
    "Treasure Chest: open chest of gold",
    "Campfire: campfire at night",
    "Ruins: broken stone columns",
    "Graveyard: old crooked tombstones",
    "Bridge: stone bridge over a river",
    "Tower: lonely watchtower",
    "Vault: sealed iron vault door",
)


def subject_key(subject: str) -> str:
    """Return the gallery key: the name before any ``:``, without case or article."""
    name = " ".join(subject.split(":", 1)[0].lower().split())
    return re.sub(r"^(a|an|the) ", "", name)


def scene_subject(state: GameState) -> str:
    """Describe what the player can currently see, for ``/draw`` without a subject."""
    level = state.current_level()
    seen = [
        e.name
        for e in state.entities.on_level(level.id)
        if e.id != state.player_id
        and e.pos is not None
        and (e.pos[1], e.pos[2]) in level.visible
    ]
    hero = f"{state.player_race} {state.player_class}".strip() or "adventurer"
    where = f"{level.name}, turn {state.turn}: a {hero} hero standing in {level.name}"
    return f"{where}, facing {', '.join(seen[:3])}" if seen else where


def _template_subject(template: dict[str, Any]) -> str:
    if template.get("desc"):
        return f"{template['name']}: {template['desc']}"
    kind = str(template.get("category") or "creature")
    words = [str(template.get("color", "")), *map(str, template.get("tags", ())[:2]), kind]
    return f"{template['name']}: {' '.join(dict.fromkeys(w for w in words if w))}"


def library_subjects(
    rules_def: dict[str, Any], pantheon: Sequence[dict[str, Any]] = ()
) -> list[str]:
    """List one sheet of pictures for a new world: its own content, then common sights."""
    out = [
        _template_subject(t)
        for t in (*rules_def.get("monster_templates", ()), *rules_def.get("item_templates", ()))
        if t.get("name")
    ]
    out += [
        f"{g['name']}: higher power of {g.get('domain', 'mystery')}"
        for g in pantheon
        if g.get("name")
    ]
    out += [
        f"{p['name']}: {p.get('desc', 'adventurer')}"
        for p in (*rules_def.get("races", ()), *rules_def.get("classes", ()))
        if p.get("name")
    ]
    out += rules_def.get("places", {}).get("sights") or _COMMON_SUBJECTS
    unique = {subject_key(s): " ".join(s.split())[:MAX_SUBJECT_CHARS] for s in reversed(out)}
    return list(reversed(unique.values()))[: SHEET_GRID**2]


def pick_subjects(
    state: GameState,
    rules_def: dict[str, Any],
    subject: str,
    drawn: set[str],
) -> list[str]:
    """Return the requested subject, then undrawn world content, nearest first."""
    here = {subject_key(e.name) for e in state.entities.on_level(state.current_level_id)}
    skip = drawn | {subject_key(subject)}
    rest = [s for s in library_subjects(rules_def, state.pantheon) if subject_key(s) not in skip]
    # The sort is stable, so monsters stay ahead of items within each group.
    rest.sort(key=lambda s: subject_key(s) not in here)
    return [subject, *rest][: SHEET_GRID**2]


_OFFLINE_REASON = "Illustrations need live AI, and this game is running offline."


class Illustrator:
    """Draws one sheet at a time in the background and keeps the sliced pictures per run.

    Only the worker thread calls ``agy``. Game state and the gallery change only in
    ``request`` and ``collect``, which the UI thread calls. ``start_library`` may run
    before the game state exists; the first ``collect`` then stores its pictures.
    """

    def __init__(
        self,
        provider: Any = None,
        budget: BudgetManager | None = None,
        *,
        gallery_dir: Path | None = None,
    ) -> None:
        self._generate = getattr(provider, "generate_image", None)
        self._budget = budget
        if budget is not None:
            # Saves made before this role existed would otherwise treat it as unlimited.
            budget.caps.setdefault("illustration", int(ROLE_DEFAULTS["illustration"]["cap"]))
        self._gallery_dir = gallery_dir
        self._gallery: dict[str, Any] | None = None
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None
        self._result: dict[str, Any] = {}
        self._subject = ""
        self._library_keys: frozenset[str] = frozenset()
        self._started = 0.0
        self.unseen = False

    @property
    def pending(self) -> bool:
        """``True`` from the start of a drawing until ``collect`` has delivered it."""
        return self._thread is not None

    @property
    def elapsed_s(self) -> int:
        return int(time.monotonic() - self._started) if self.pending else 0

    def unavailable_reason(self, state: GameState) -> str:
        """Explain why no new picture can be drawn, or return an empty string."""
        if state.offline_mode:
            return _OFFLINE_REASON
        return self._blocked_reason()

    def _blocked_reason(self) -> str:
        if not callable(self._generate):
            return _OFFLINE_REASON
        if not pillow_available():
            return "Illustrations need the Pillow package. Quit and run 'make setup' to add it."
        if self._budget is not None and not self._budget.can_spend("illustration"):
            return "The illustration budget for this run is used up."
        return ""

    def request(
        self,
        state: GameState,
        rules_def: dict[str, Any],
        subject: str,
        *,
        fresh: bool = False,
    ) -> None:
        """Show ``subject`` from the gallery, or start drawing it, and say so in the chat."""
        subject = " ".join(subject.split())[:MAX_SUBJECT_CHARS]
        key = subject_key(subject)
        if not key:
            return
        gallery = self._load_gallery(state)
        if key in gallery and not fresh:
            self._show(state, subject, gallery[key])
            return
        if self.pending:
            if key in self._library_keys:
                self._subject = subject
                text = "Your world's pictures are still being drawn. This one will appear soon."
            else:
                text = "One drawing at a time, please wait."
            _append_chat(state, "gm", text, kind="system")
            return
        reason = self.unavailable_reason(state)
        if reason:
            _append_chat(state, "gm", reason, kind="system")
            return

        subjects = pick_subjects(state, rules_def, subject, set(gallery))
        self._subject = subject
        self._library_keys = frozenset()
        self._start(subjects, state.world_name, state.world_concept)
        name = subject.split(":", 1)[0]
        _append_chat(
            state, "gm", f"Drawing {name}... about 45 seconds. You can keep playing.", kind="system"
        )

    def start_library(
        self,
        rules_def: dict[str, Any],
        world_concept: dict[str, Any],
        pantheon: Sequence[dict[str, Any]] = (),
    ) -> bool:
        """Start drawing a new world's first pictures. Returns ``False`` if it cannot."""
        if self.pending or self._blocked_reason():
            return False
        subjects = library_subjects(rules_def, pantheon)
        self._subject = ""
        self._library_keys = frozenset(map(subject_key, subjects))
        self._start(subjects, str(world_concept.get("name", "")), world_concept)
        return True

    def _start(self, subjects: list[str], world_name: str, concept: dict[str, Any]) -> None:
        grid = next(n for n in range(1, SHEET_GRID + 1) if n * n >= len(subjects))
        lines = [f"{i}. {s}" for i, s in enumerate(subjects, 1)]
        lines += [f"{i}. (leave empty)" for i in range(len(subjects) + 1, grid * grid + 1)]
        mood = str(concept.get("premise") or concept.get("tone") or "")
        prompt = render_prompt(
            "illustration",
            grid=grid,
            cells=grid * grid,
            setting=" ".join(f"{world_name}. {mood}".split())[:200],
            subjects="\n".join(lines),
        )
        self._started = time.monotonic()
        self._result = {}
        self._thread = threading.Thread(
            target=self._work,
            args=(prompt, [subject_key(s) for s in subjects], grid),
            name="udom-illustrator",
            daemon=True,
        )
        self._thread.start()

    def _work(self, prompt: str, keys: list[str], grid: int) -> None:
        try:
            image = self._generate(prompt, cancel_event=self._cancel)
            self._result["usage"] = image.usage
            if image.data is None:
                self._result["error"] = image.error or "no image"
                return
            cells = slice_sheet(image.data, grid)
            self._result["thumbs"] = {
                key: cell for key, cell in zip(keys, cells, strict=False) if cell is not None
            }
        except Exception as exc:
            self._result["error"] = str(exc) or type(exc).__name__

    def collect(self, state: GameState) -> bool:
        """Store a finished sheet. Returns ``True`` if it put a requested picture in the chat."""
        if self._thread is None or self._thread.is_alive():
            return False
        self._thread = None
        result, self._result = self._result, {}
        if self._budget is not None:
            self._budget.record("illustration", result.get("usage"))
            state.budget = self._budget.to_dict()
        thumbs = result.get("thumbs", {})
        gallery = self._load_gallery(state)
        if thumbs:
            gallery.update(thumbs)
            self._save_gallery(state, gallery)
        self._library_keys = frozenset()
        if not self._subject:
            if thumbs:
                text = f"The GM's picture library is ready: {len(thumbs)} pictures of this world."
            else:
                text = "The picture library could not be drawn. The GM can still draw on request."
            _append_chat(state, "gm", text, kind="system")
            state.add_message(text)
            return False
        thumb = thumbs.get(subject_key(self._subject))
        if thumb is None:
            error = str(result.get("error") or "the picture came out unusable")[:160]
            _append_chat(
                state, "gm", f"The drawing failed ({error}). Try /draw again.", kind="system"
            )
            return False
        self._show(state, self._subject, thumb)
        return True

    def cancel(self) -> None:
        """Stop the running ``agy`` process, if any."""
        self._cancel.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def _show(self, state: GameState, subject: str, thumb: dict[str, Any]) -> None:
        name = subject.split(":", 1)[0]
        _append_chat(state, "gm", f"Illustration: {name}", kind="art", art=thumb)
        self.unseen = True

    def _gallery_path(self, state: GameState) -> Path:
        folder = self._gallery_dir or data_dir() / "gallery"
        return folder / f"{re.sub(r'[^0-9A-Za-z_-]', '_', state.run_id)}.json"

    def _load_gallery(self, state: GameState) -> dict[str, Any]:
        if self._gallery is None:
            try:
                raw = json.loads(self._gallery_path(state).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raw = {}
            same_run = isinstance(raw, dict) and raw.get("seed") == state.seed
            pictures = raw.get("pictures") if same_run else None
            self._gallery = pictures if isinstance(pictures, dict) else {}
        return self._gallery

    def _save_gallery(self, state: GameState, gallery: dict[str, Any]) -> None:
        # The gallery is only a cache: a full disk must not interrupt the game.
        path = self._gallery_path(state)
        tmp = path.with_suffix(".tmp")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(
                json.dumps({"seed": state.seed, "pictures": gallery}), encoding="utf-8"
            )
            os.replace(tmp, path)
        except OSError:
            pass
