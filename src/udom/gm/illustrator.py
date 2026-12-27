"""Background illustrations: one AI sprite sheet is sliced into many ASCII pictures."""

from __future__ import annotations

import base64
import json
import re
import threading
import time
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from udom.ai.budget import BudgetManager
from udom.ai.prompts import render_prompt
from udom.config import ROLE_DEFAULTS, data_dir
from udom.engine.items import item_stats_by_name
from udom.gm.chat import _append_chat
from udom.gm.picture_library import PictureLibrary, catalog, subject_key, write_json
from udom.ui.art import pillow_available, slice_sheet

if TYPE_CHECKING:
    from udom.engine.game import GameState

# agy drew 100 of 100 sprites correctly at 10x10 for the price of one (docs/spikes/agy.md).
SHEET_GRID = 10
GRAVE_GRID = 4
MAX_SUBJECT_CHARS = 300
_MIN_PAUSE_S = 60.0
_MAX_PAUSE_S = 8 * 86400.0
# A new world with this share of creatures and items in the library needs no sheet of its own.
_ENOUGH_IN_LIBRARY = 0.75

_COLOR_NAME_RGB: dict[str, tuple[int, int, int]] = {
    "white": (210, 210, 215),
    "grey": (145, 150, 160),
    "brown": (150, 105, 65),
    "yellow": (215, 190, 105),
    "green": (80, 160, 85),
    "cyan": (90, 190, 200),
    "blue": (75, 115, 205),
    "red": (185, 75, 65),
    "magenta": (175, 95, 180),
}

_GRAVE_TEMPLATES: tuple[str, ...] = (
    "Weathered stone headstone on a shallow mound",
    "Stacked cairn of rough stones",
    "Notched weapon driven into a fresh grave mound",
    "Cracked stone sarcophagus lid resting half-sunk",
    "Moss-flecked narrow obelisk marker",
    "Flat stone slab with a small flickering lantern",
    "Bone-ringed cairn memorial",
    "Carved runic stele leaning slightly",
    "Forged iron cross planted in packed earth",
    "Sunken arched niche grave marker",
    "Fresh mound topped with a shattered shield",
    "Tall funerary urn on a low plinth",
    "Simple headstone with pale resting blossoms",
    "Chained metal plaque bolted to a marker stone",
    "Ancient monolith slab scratched with epitaphs",
    "Small candlelit memorial plinth",
)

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


def _clock(timestamp: float) -> str:
    """Format a local time as ``13:05``, with the date if it is not today."""
    when = time.localtime(timestamp)
    today = when[:3] == time.localtime()[:3]
    return time.strftime("%H:%M" if today else "%H:%M on %d %b", when)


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


def grave_env_info(
    state: GameState,
    rules_def: dict[str, Any],
) -> tuple[str, str, tuple[int, int, int], tuple[int, int, int], tuple[int, int, int]]:
    """Return ``(env_key, env_desc, wall_rgb, floor_rgb, accent_rgb)`` for the current level."""
    lvl = state.current_level()
    kind = str(getattr(lvl, "kind", "dungeon") or "dungeon")
    tdefs = {str(t["id"]): t for t in rules_def.get("terrain", ())}
    if kind == "overworld_chunk":
        wall_tid, floor_tid = "mountain", "grass"
        lighting = "open twilight sky"
    elif kind == "town":
        wall_tid, floor_tid = "wall", "road"
        lighting = "warm lantern light"
    else:
        wall_tid = "cave_wall" if "cave_wall" in lvl.terrain else "wall"
        floor_tid = "cave_floor" if "cave_floor" in lvl.terrain else "floor"
        lighting = "dim torchlight and cold shadow"
    wall_col = str(tdefs.get(wall_tid, {}).get("color", "white")).lower()
    floor_col = str(tdefs.get(floor_tid, {}).get("color", "grey")).lower()
    wc = state.world_concept if isinstance(state.world_concept, dict) else {}
    aesthetic = wc.get("aesthetic", {}) if isinstance(wc.get("aesthetic"), dict) else {}
    palette = aesthetic.get("palette") or ()
    accent_col = str(palette[0]).lower() if palette else ("cyan" if kind != "town" else "yellow")
    wall_rgb = _COLOR_NAME_RGB.get(wall_col, (175, 175, 185))
    floor_rgb = _COLOR_NAME_RGB.get(floor_col, (110, 110, 120))
    accent_rgb = _COLOR_NAME_RGB.get(accent_col, (120, 185, 200))
    env_key = re.sub(r"[^a-z0-9_]+", "_", f"{kind}_{wall_col}_{floor_col}".lower())
    env_desc = f"{lvl.name} ({wall_col} walls, {floor_col} ground, {lighting})"
    return env_key, env_desc, wall_rgb, floor_rgb, accent_rgb


def pick_grave_subjects(state: GameState, rules_def: dict[str, Any]) -> list[str]:
    """Return 16 varied environment-matched grave descriptions for one 4x4 canvas."""
    _, env_desc, _, _, _ = grave_env_info(state, rules_def)
    return [f"Grave {i}: {tpl} in {env_desc}" for i, tpl in enumerate(_GRAVE_TEMPLATES, 1)]


def _procedural_grave_thumb(
    wall_rgb: tuple[int, int, int],
    floor_rgb: tuple[int, int, int],
    accent_rgb: tuple[int, int, int],
    variant: int = 0,
) -> dict[str, Any]:
    """Create an instant 32x32 environment-tinted grave pixel-art thumbnail."""
    w, h = 32, 32
    raw = bytearray(w * h * 3)

    def _scale(rgb: tuple[int, int, int], factor: float) -> tuple[int, int, int]:
        return (
            max(0, min(255, int(rgb[0] * factor))),
            max(0, min(255, int(rgb[1] * factor))),
            max(0, min(255, int(rgb[2] * factor))),
        )

    def _set(x: int, y: int, rgb: tuple[int, int, int]) -> None:
        if 0 <= x < w and 0 <= y < h:
            idx = (y * w + x) * 3
            raw[idx], raw[idx + 1], raw[idx + 2] = rgb

    stone = _scale(wall_rgb, 0.92)
    stone_hi = _scale(wall_rgb, 1.15)
    stone_dk = _scale(wall_rgb, 0.55)
    ground = _scale(floor_rgb, 0.72)
    ground_dk = _scale(floor_rgb, 0.45)
    glow = _scale(accent_rgb, 0.95)
    shape = variant % 4

    # Ground base + rounded grave mound.
    for y in range(22, 30):
        for x in range(4, 28):
            dist = abs(x - 16)
            if y >= 25 or dist < (y - 20) * 3:
                _set(x, y, ground if (x + y) % 3 else ground_dk)

    if shape == 0:  # Classic arched headstone
        for y in range(9, 23):
            for x in range(10, 22):
                if y == 9 and (x < 12 or x > 19):
                    continue
                if y == 10 and (x < 11 or x > 20):
                    continue
                col = stone_hi if x == 10 or y == 9 else (stone_dk if x == 21 else stone)
                _set(x, y, col)
        for y in range(13, 18):
            _set(15, y, glow)
            _set(16, y, glow)
        for x in range(13, 19):
            _set(x, 14, glow)
    elif shape == 1:  # Stacked stone cairn
        for row_y, half_w in ((21, 7), (19, 6), (17, 5), (15, 4), (13, 3), (11, 2)):
            for y in range(row_y - 1, row_y + 1):
                for x in range(16 - half_w, 16 + half_w):
                    col = stone_hi if y == row_y - 1 and x < 16 else (
                        stone_dk if x >= 16 + half_w - 2 else stone
                    )
                    _set(x, y, col)
        _set(15, 10, glow)
        _set(16, 10, glow)
    elif shape == 2:  # Iron cross / sword planted in mound
        for y in range(7, 23):
            _set(15, y, stone_hi)
            _set(16, y, stone_dk)
        for x in range(11, 21):
            _set(x, 12, stone_hi)
            _set(x, 13, stone)
        _set(15, 7, glow)
        _set(16, 7, glow)
    else:  # Tall tapered obelisk
        for y in range(7, 23):
            half = 2 if y < 10 else (3 if y < 16 else 4)
            for x in range(16 - half, 16 + half):
                col = stone_hi if x == 16 - half else (stone_dk if x == 16 + half - 1 else stone)
                _set(x, y, col)
        for y in range(10, 20, 3):
            _set(15, y, glow)

    # Soft ambient accent motes near the grave.
    for mx, my in ((7, 13), (24, 15), (9, 8), (22, 10)):
        _set(mx, my, glow)
    return {
        "w": w,
        "h": h,
        "pixel_aspect": 1,
        "rgb": base64.b64encode(bytes(raw)).decode("ascii"),
    }


def _template_subject(template: dict[str, Any]) -> str:
    if template.get("desc"):
        return f"{template['name']}: {template['desc']}"
    kind = str(template.get("category") or "creature")
    words = [str(template.get("color", "")), *map(str, template.get("tags", ())[:2]), kind]
    return f"{template['name']}: {' '.join(dict.fromkeys(w for w in words if w))}"


def find_mentioned_subjects(
    text: str,
    state: GameState,
    rules_def: dict[str, Any],
) -> list[tuple[str, str]]:
    """Return deduplicated ``(gallery_key, subject)`` pairs mentioned in ``text``.

    Matches monster/item templates and non-player world entities case-insensitively,
    preferring longer multi-word names over shorter prefixes and ordered by first mention.
    """
    if not text:
        return []
    candidates: dict[str, tuple[str, str]] = {}
    for tpl in (*rules_def.get("monster_templates", ()), *rules_def.get("item_templates", ())):
        name = str(tpl.get("name", "")).strip()
        if len(name) < 3:
            continue
        key = subject_key(name)
        if key and key not in candidates:
            candidates[key] = (name, _template_subject(tpl))
    for ent in state.entities.all():
        if ent.kind not in ("actor", "item") or ent.id == state.player_id:
            continue
        name = str(ent.name or "").strip()
        if len(name) < 3:
            continue
        key = subject_key(name)
        if key and key not in candidates:
            candidates[key] = (name, f"{name}: {ent.kind}")

    ranked = sorted(candidates.items(), key=lambda item: len(item[1][0]), reverse=True)
    matched: list[tuple[int, str, str]] = []
    covered: list[tuple[int, int]] = []
    for key, (name, subject) in ranked:
        pat = re.compile(rf"\b{re.escape(name)}(?:es|s)?\b", re.IGNORECASE)
        for m in pat.finditer(text):
            s0, s1 = m.span()
            if any(s0 < e1 and s1 > e0 for e0, e1 in covered):
                continue
            covered.append((s0, s1))
            matched.append((s0, key, subject))
            break
    matched.sort(key=lambda item: item[0])
    return [(key, subject) for _, key, subject in matched]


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

    Pictures from earlier worlds come first: a sheet is drawn only when none of them fits. A
    borrowed picture is remembered but not copied, so a later sheet can still replace it.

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
        self._about: dict[str, Any] = {}
        self._borrowed: dict[str, list[Any]] = {}
        self._file_in_use = False
        self._library = PictureLibrary(gallery_dir or data_dir() / "gallery")
        self._notice = ""
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None
        self._result: dict[str, Any] = {}
        self._subject = ""
        self._library_keys: frozenset[str] = frozenset()
        self._started = 0.0
        self.unseen = False
        self._auto_attempted: set[str] = set()
        self._silent_auto = False
        self._grave_attempted: set[str] = set()
        self._pause_until: float | None = None
        self._pending_grave_env = ""
        self._pending_grave_entry: dict[str, Any] | None = None
        self._last_grave_idx = -1
        self._rules_def: dict[str, Any] | None = None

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

    def can_show(self, state: GameState) -> bool:
        """Return whether a picture request has any chance of being answered."""
        return not self.unavailable_reason(state) or bool(self._library.pictures())

    def library_summary(self) -> str:
        # A new instance also counts the pictures drawn since this game started.
        return PictureLibrary(self._gallery_dir or data_dir() / "gallery").summary()

    def _blocked_reason(self) -> str:
        if not callable(self._generate):
            return _OFFLINE_REASON
        if not pillow_available():
            return "Illustrations need the Pillow package. Quit and run 'make setup' to add it."
        if self._budget is not None and not self._budget.can_spend("illustration"):
            return "The illustration budget for this run is used up."
        until = self._paused_until()
        if until:
            return (
                "Google's picture quota is used up, and AI credits don't cover pictures. "
                f"Drawing is paused until {_clock(until)}. Pictures you already have still work."
            )
        return ""

    def _pause_path(self) -> Path:
        # The quota belongs to the account, so every run shares one pause.
        return (self._gallery_dir or data_dir()) / "picture_pause.json"

    def _paused_until(self) -> float:
        """Return when drawing may resume, or 0 if it is not paused."""
        if self._pause_until is None:
            try:
                raw = json.loads(self._pause_path().read_text(encoding="utf-8"))
                self._pause_until = float(raw["until"])
            except (OSError, ValueError, TypeError, KeyError):
                self._pause_until = 0.0
        left = self._pause_until - time.time()
        return self._pause_until if 0 < left <= _MAX_PAUSE_S else 0.0

    def _pause(self, seconds: float) -> None:
        self._pause_until = time.time() + min(max(seconds, _MIN_PAUSE_S), _MAX_PAUSE_S)
        path = self._pause_path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"until": self._pause_until}), encoding="utf-8")
        except OSError:
            pass

    def request(
        self,
        state: GameState,
        rules_def: dict[str, Any],
        subject: str,
        *,
        fresh: bool = False,
        explain: bool = True,
    ) -> None:
        """Show ``subject`` from the gallery or library, or start drawing it.

        ``fresh`` always draws. Without ``explain``, a picture that cannot be had is skipped
        silently.
        """
        self._rules_def = rules_def
        subject = " ".join(subject.split())[:MAX_SUBJECT_CHARS]
        key = subject_key(subject)
        if not key:
            return
        gallery = self._load_gallery(state)
        if key in gallery and not fresh:
            self._show(state, subject, gallery[key])
            return
        coming = self.pending and key in self._library_keys
        if not fresh and not coming and self._show_borrowed(state, subject):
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
            if fresh or not self._show_borrowed(state, subject, loose=True):
                if explain:
                    _append_chat(state, "gm", reason, kind="system")
            return

        subjects = pick_subjects(state, rules_def, subject, set(gallery))
        self._subject = subject
        self._library_keys = frozenset()
        self._silent_auto = False
        self._pending_grave_env = ""
        self._pending_grave_entry = None
        self._start(subjects, state.world_name, state.world_concept)
        name = subject.split(":", 1)[0]
        _append_chat(
            state, "gm", f"Drawing {name}... about 45 seconds. You can keep playing.", kind="system"
        )

    def _replace_or_show_grave(
        self,
        state: GameState,
        slain_name: str,
        thumb: dict[str, Any],
    ) -> dict[str, Any]:
        """Update the slain monster's recent portrait in-place, or append a new grave entry."""
        slain_key = subject_key(slain_name)
        caption = f"Illustration: Grave of {slain_name}"
        for entry in reversed(state.gm_chat_history[-8:]):
            if entry.get("kind") != "art" and "art" not in entry:
                continue
            raw_name = (
                str(entry.get("text", ""))
                .removeprefix("Illustration: ")
                .split(" (", 1)[0]
                .strip()
            )
            if subject_key(raw_name) == slain_key:
                entry["text"] = caption
                entry["art"] = thumb
                return entry
        self._show(state, f"Grave of {slain_name}", thumb, mark_unseen=False)
        return state.gm_chat_history[-1]

    def illustrate_grave(
        self,
        state: GameState,
        rules_def: dict[str, Any],
        slain_name: str,
    ) -> bool:
        """Show an environment-matched grave portrait, upgrading via a cached 4x4 AI canvas."""
        clean_name = slain_name.strip() or "Fallen Foe"
        env_key, env_desc, wall_rgb, floor_rgb, accent_rgb = grave_env_info(state, rules_def)
        gallery = self._load_gallery(state)
        prefix = f"grave:{env_key}:"
        cached = [gallery[k] for k in sorted(gallery) if k.startswith(prefix)]
        if not cached:
            cached = self._library_graves(state, prefix)
        if not cached and self.unavailable_reason(state):
            cached = self._library_graves(state, f"grave:{env_key.split('_', 1)[0]}_")
        rng = state.rng.stream("graves")
        if cached:
            candidates = (
                [i for i in range(len(cached)) if i != self._last_grave_idx]
                if len(cached) > 1
                else [0]
            )
            chosen_idx = rng.choice(candidates)
            self._last_grave_idx = chosen_idx
            self._replace_or_show_grave(state, clean_name, cached[chosen_idx])
            return True

        proc_choices = [i for i in range(4) if i != self._last_grave_idx]
        variant = rng.choice(proc_choices)
        self._last_grave_idx = variant
        fallback = _procedural_grave_thumb(wall_rgb, floor_rgb, accent_rgb, variant)
        entry = self._replace_or_show_grave(state, clean_name, fallback)
        if (
            not self.pending
            and not self.unavailable_reason(state)
            and env_key not in self._grave_attempted
        ):
            self._grave_attempted.add(env_key)
            subjects = pick_grave_subjects(state, rules_def)
            keys = [f"{prefix}{i}" for i in range(len(subjects))]
            self._subject = f"Grave of {clean_name}"
            self._library_keys = frozenset()
            self._silent_auto = True
            self._pending_grave_env = env_key
            self._pending_grave_entry = entry
            self._start(
                subjects,
                state.world_name,
                {**state.world_concept, "premise": env_desc},
                keys=keys,
                grid=GRAVE_GRID,
            )
        return True

    def illustrate_mentions(
        self,
        state: GameState,
        rules_def: dict[str, Any],
        text: str,
        *,
        max_shown: int = 2,
        allow_draw: bool = True,
        exclude_keys: set[str] | None = None,
    ) -> list[str]:
        """Auto-show gallery pictures (or trigger one silent sheet draw) for mentions."""
        self._rules_def = rules_def
        matches = find_mentioned_subjects(text, state, rules_def)
        if not matches:
            return []
        excluded = set(exclude_keys or ())
        recent_art_keys = {
            subject_key(
                str(m.get("text", "")).removeprefix("Illustration: ").split(" (", 1)[0]
            )
            for m in state.gm_chat_history[-8:]
            if m.get("kind") == "art" or "art" in m
        }
        gallery = self._load_gallery(state)
        shown: list[str] = []
        started_draw = False
        for key, subject in matches:
            if key in excluded or key in recent_art_keys:
                continue
            if key in gallery:
                if len(shown) < max_shown:
                    self._show(state, subject, gallery[key], mark_unseen=False)
                    shown.append(key)
                    recent_art_keys.add(key)
                continue
            if self.pending and key in self._library_keys:
                continue
            can_draw = key not in self._auto_attempted and not self.unavailable_reason(state)
            if len(shown) < max_shown and self._show_borrowed(
                state, subject, loose=not can_draw and not self.pending, mark_unseen=False
            ):
                shown.append(key)
                recent_art_keys.add(key)
                continue
            if allow_draw and not started_draw and not self.pending and can_draw:
                self._auto_attempted.add(key)
                subjects = pick_subjects(state, rules_def, subject, set(gallery))
                self._subject = subject
                self._library_keys = frozenset()
                self._silent_auto = True
                self._pending_grave_env = ""
                self._pending_grave_entry = None
                self._start(subjects, state.world_name, state.world_concept)
                started_draw = True
        return shown

    def start_library(
        self,
        rules_def: dict[str, Any],
        world_concept: dict[str, Any],
        pantheon: Sequence[dict[str, Any]] = (),
    ) -> bool:
        """Start drawing a new world's first pictures.

        Returns ``False`` if it cannot, or if the library already covers most of the world.
        """
        self._rules_def = rules_def
        if self.pending or self._blocked_reason():
            return False
        if self._library_covers(rules_def):
            self._notice = (
                "This world reuses pictures from earlier games. /draw new <subject> draws one."
            )
            return False
        subjects = library_subjects(rules_def, pantheon)
        self._subject = ""
        self._library_keys = frozenset(map(subject_key, subjects))
        self._start(subjects, str(world_concept.get("name", "")), world_concept)
        return True

    def _start(
        self,
        subjects: list[str],
        world_name: str,
        concept: dict[str, Any],
        *,
        keys: list[str] | None = None,
        grid: int | None = None,
    ) -> None:
        sheet_grid = grid or next(n for n in range(1, SHEET_GRID + 1) if n * n >= len(subjects))
        lines = [f"{i}. {s}" for i, s in enumerate(subjects, 1)]
        total_cells = sheet_grid * sheet_grid
        lines += [f"{i}. (leave empty)" for i in range(len(subjects) + 1, total_cells + 1)]
        mood = str(concept.get("premise") or concept.get("tone") or "")
        prompt = render_prompt(
            "illustration",
            grid=sheet_grid,
            cells=sheet_grid * sheet_grid,
            setting=" ".join(f"{world_name}. {mood}".split())[:200],
            subjects="\n".join(lines),
        )
        self._started = time.monotonic()
        self._result = {}
        key_list = keys if keys is not None else [subject_key(s) for s in subjects]
        self._thread = threading.Thread(
            target=self._work,
            args=(prompt, key_list, sheet_grid),
            name="udom-illustrator",
            daemon=True,
        )
        self._thread.start()

    def _work(self, prompt: str, keys: list[str], grid: int) -> None:
        try:
            image = self._generate(prompt, cancel_event=self._cancel)
            self._result["usage"] = image.usage
            self._result["quota_reset_s"] = image.quota_reset_s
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
        if self._notice:
            _append_chat(state, "gm", self._notice, kind="system")
            self._notice = ""
        if self._thread is None or self._thread.is_alive():
            return False
        self._thread = None
        result, self._result = self._result, {}
        if self._budget is not None:
            self._budget.record("illustration", result.get("usage"))
            state.budget = self._budget.to_dict()
        if result.get("quota_reset_s") is not None:
            self._pause(float(result["quota_reset_s"]))
            # These were never drawn, so they may be tried again after the pause.
            waiting = "" if self._pending_grave_env else self._subject
            silent = self._silent_auto
            self._auto_attempted.discard(subject_key(self._subject))
            self._grave_attempted.discard(self._pending_grave_env)
            self._library_keys = frozenset()
            self._pending_grave_env = ""
            self._pending_grave_entry = None
            self._silent_auto = False
            _append_chat(state, "gm", self._blocked_reason(), kind="system")
            return bool(waiting) and self._show_borrowed(
                state, waiting, loose=True, mark_unseen=not silent
            )
        thumbs = result.get("thumbs", {})
        gallery = self._load_gallery(state)
        if thumbs:
            self._add_pictures(gallery, thumbs)
            self._save_gallery(state, gallery)
        self._library_keys = frozenset()
        if self._pending_grave_env:
            grave_entry = self._pending_grave_entry
            self._pending_grave_env = ""
            self._pending_grave_entry = None
            self._silent_auto = False
            if thumbs and grave_entry is not None:
                grave_vals = list(thumbs.values())
                grave_idx = state.rng.stream("graves").randrange(len(grave_vals))
                self._last_grave_idx = grave_idx
                grave_entry["art"] = grave_vals[grave_idx]
            return False
        if not self._subject:
            if thumbs:
                text = f"The GM's picture library is ready: {len(thumbs)} pictures of this world."
            else:
                text = "The picture library could not be drawn. The GM can still draw on request."
            _append_chat(state, "gm", text, kind="system")
            state.add_message(text)
            return False
        thumb = thumbs.get(subject_key(self._subject))
        silent_auto = self._silent_auto
        self._silent_auto = False
        if thumb is None:
            if not silent_auto:
                error = str(result.get("error") or "the picture came out unusable")[:160]
                _append_chat(
                    state, "gm", f"The drawing failed ({error}). Try /draw again.", kind="system"
                )
            return self._show_borrowed(
                state, self._subject, loose=True, mark_unseen=not silent_auto
            )
        self._show(state, self._subject, thumb, mark_unseen=not silent_auto)
        return True

    def cancel(self) -> None:
        """Stop the running ``agy`` process, if any."""
        self._cancel.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def _show(
        self,
        state: GameState,
        subject: str,
        thumb: dict[str, Any],
        *,
        mark_unseen: bool = True,
        source: str = "",
    ) -> None:
        name = subject.split(":", 1)[0].strip()
        stats_map = item_stats_by_name(state, self._rules_def)
        item_stats = stats_map.get(name.lower())
        caption = f"Illustration: {name} ({item_stats})" if item_stats else f"Illustration: {name}"
        if source:
            same = subject_key(source) == subject_key(name)
            caption += " (library)" if same else f" (library: {source})"
        _append_chat(state, "gm", caption, kind="art", art=thumb)
        if mark_unseen:
            self.unseen = True

    def _gallery_path(self, state: GameState) -> Path:
        folder = self._gallery_dir or data_dir() / "gallery"
        return folder / f"{re.sub(r'[^0-9A-Za-z_-]', '_', state.run_id)}.json"

    def _show_borrowed(
        self,
        state: GameState,
        subject: str,
        *,
        loose: bool = False,
        mark_unseen: bool = True,
    ) -> bool:
        """Show a fitting picture from an earlier world. ``loose`` accepts another color."""
        key = subject_key(subject)
        gallery = self._load_gallery(state)
        known = self._borrowed.get(key)
        if known is not None and (known[3] or loose):
            thumb = self._library.thumb((known[0], known[1]))
            if thumb is not None:
                self._show(state, subject, thumb, mark_unseen=mark_unseen, source=known[2])
                return True
        want = catalog(self._rules_def or {}).get(key)
        search: dict[str, Any] = {
            "used": {(b[0], b[1]) for k, b in self._borrowed.items() if k != key},
            "skip_file": self._gallery_path(state).name,
            "salt": state.run_id,
        }
        found = self._library.find(subject, want, **search)
        good = found is not None
        if found is None and loose:
            found = self._library.find(subject, want, loose=True, **search)
        thumb = self._library.thumb(found.ref) if found is not None else None
        if found is None or thumb is None:
            return False
        source = found.name if found.name != found.key else found.name.title()
        self._borrowed[key] = [found.file, found.key, source, good]
        self._save_gallery(state, gallery)
        self._show(state, subject, thumb, mark_unseen=mark_unseen, source=source)
        return True

    def _library_covers(self, rules_def: dict[str, Any]) -> bool:
        wanted = catalog(rules_def)
        used: set[tuple[str, str]] = set()
        for key, want in wanted.items():
            found = self._library.find(key, want, used=used)
            if found is not None:
                used.add(found.ref)
        return bool(wanted) and len(used) >= _ENOUGH_IN_LIBRARY * len(wanted)

    def _library_graves(self, state: GameState, prefix: str) -> list[dict[str, Any]]:
        found = self._library.graves(prefix, skip_file=self._gallery_path(state).name)
        thumbs = (self._library.thumb(p.ref) for p in found[: GRAVE_GRID**2])
        return [t for t in thumbs if t is not None]

    def _add_pictures(self, gallery: dict[str, Any], thumbs: dict[str, Any]) -> None:
        """Add new pictures and keep the ones they replace under a numbered key."""
        known = catalog(self._rules_def or {})
        for key, thumb in thumbs.items():
            if key in gallery:
                n = next(n for n in range(1, len(gallery) + 2) if f"{key}~{n}" not in gallery)
                gallery[f"{key}~{n}"] = gallery[key]
                if key in self._about:
                    self._about[f"{key}~{n}"] = self._about[key]
            gallery[key] = thumb
            if key in known:
                self._about[key] = known[key]
            self._borrowed.pop(key, None)

    def _load_gallery(self, state: GameState) -> dict[str, Any]:
        if self._gallery is None:
            path = self._gallery_path(state)
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raw = {}
            same_run = isinstance(raw, dict) and raw.get("seed") == state.seed
            pictures = raw.get("pictures") if same_run else None
            self._gallery = pictures if isinstance(pictures, dict) else {}
            self._file_in_use = path.exists() and not isinstance(pictures, dict)
            if same_run:
                about, borrowed = raw.get("about"), raw.get("borrowed")
                if isinstance(about, dict):
                    self._about = about
                if isinstance(borrowed, dict):
                    self._borrowed = {
                        k: v for k, v in borrowed.items() if isinstance(v, list) and len(v) == 4
                    }
            known = catalog(self._rules_def or {})
            for key in self._gallery:
                if key in known:
                    self._about.setdefault(key, known[key])
        return self._gallery

    def _save_gallery(self, state: GameState, gallery: dict[str, Any]) -> None:
        path = self._gallery_path(state)
        if self._file_in_use:
            # Another world's pictures, or a file we could not read. Never overwrite those.
            n = next(n for n in range(1, 10_000) if not path.with_stem(f"{path.stem}_{n}").exists())
            try:
                path.rename(path.with_stem(f"{path.stem}_{n}"))
            except OSError:
                return
            self._file_in_use = False
        write_json(
            path,
            {
                "seed": state.seed,
                "pictures": gallery,
                "about": self._about,
                "borrowed": self._borrowed,
            },
        )
