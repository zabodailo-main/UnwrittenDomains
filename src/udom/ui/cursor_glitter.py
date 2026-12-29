"""World-unique glittering cursor styles with Genesis and background GM-chat generation."""

from __future__ import annotations

import asyncio
import hashlib
import threading
import time
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from udom.ai.budget import BudgetManager
from udom.ai.prompts import render_prompt
from udom.ai.provider import AIProvider, AIRequest

if TYPE_CHECKING:
    from udom.engine.game import GameState

GLITTER_FRAME_MS = 250
_VALID_COLORS: frozenset[str] = frozenset(
    {"red", "green", "yellow", "blue", "magenta", "cyan", "white", "grey"}
)
_SAFE_GLITTER_CHARS: frozenset[str] = frozenset("*+.:;~^'=-|/!oOxX#@")

_ERA_GLYPH_POOLS: dict[str, tuple[str, ...]] = {
    "ancient": ("*", "+", ".", ":", "o", "O", "^", "~"),
    "medieval": ("*", "+", ".", ":", "x", "X", "'", "!"),
    "blackpowder": ("*", "+", ".", ":", "!", "~", "'", "o"),
    "modern": ("*", "+", ".", ":", "|", "/", "-", "="),
    "scifi": ("*", "+", ".", ":", "#", "=", "|", "X"),
    "mixed": ("*", "+", ".", ":", "~", "^", "x", "o"),
}

_ERA_DEFAULT_COLORS: dict[str, tuple[str, ...]] = {
    "ancient": ("yellow", "white", "cyan", "red"),
    "medieval": ("yellow", "cyan", "white", "magenta"),
    "blackpowder": ("yellow", "red", "white", "grey"),
    "modern": ("cyan", "yellow", "white", "green"),
    "scifi": ("cyan", "magenta", "white", "green"),
    "mixed": ("cyan", "yellow", "magenta", "white"),
}

_NAME_ADJS: tuple[str, ...] = (
    "Astral",
    "Gilded",
    "Hollow",
    "Radian",
    "Silver",
    "Cinder",
    "Veridian",
    "Opal",
    "Sunken",
    "Pale",
    "Frost",
    "Amber",
)
_NAME_NOUNS: tuple[str, ...] = (
    "Spark",
    "Mote",
    "Glint",
    "Ember",
    "Sigil",
    "Shiver",
    "Wisp",
    "Fleck",
    "Flare",
    "Twinkle",
    "Pulse",
    "Shard",
)


def normalize_cursor_glitter(raw: Any) -> dict[str, Any] | None:
    """Validate and normalize a ``cursor_glitter`` dict, or return ``None`` if invalid."""
    if not isinstance(raw, Mapping):
        return None
    raw_glyphs = raw.get("glyphs")
    raw_colors = raw.get("colors")
    if not isinstance(raw_glyphs, (list, tuple)) or not isinstance(raw_colors, (list, tuple)):
        return None
    glyphs: list[str] = []
    for item in raw_glyphs:
        if isinstance(item, str) and len(item) == 1 and item in _SAFE_GLITTER_CHARS:
            glyphs.append(item)
    if len(glyphs) < 4:
        return None
    colors: list[str] = []
    for item in raw_colors:
        if isinstance(item, str):
            col = item.strip().lower()
            if col in _VALID_COLORS:
                colors.append(col)
    if len(colors) < 2:
        return None
    raw_name = str(raw.get("name", "")).strip()
    name = " ".join(raw_name.split())[:40] or "World Spark"
    return {
        "name": name,
        "glyphs": glyphs[:8],
        "colors": colors[:6],
    }


def fallback_cursor_glitter(
    seed: int,
    world_name: str = "",
    motif: str = "",
    palette: Sequence[str] = (),
    tech_era: str = "",
) -> dict[str, Any]:
    """Deterministically build a unique glittering cursor spec for a world."""
    era = str(tech_era or "medieval").strip().lower()
    digest = hashlib.sha256(
        f"{seed}|{world_name}|{motif}|{era}".encode("utf-8", errors="ignore")
    ).digest()
    pool = list(_ERA_GLYPH_POOLS.get(era, _ERA_GLYPH_POOLS["medieval"]))
    target_glyphs = 5 + (digest[0] % 3)  # 5..7 glyphs
    glyphs: list[str] = []
    # Pick a lively primary/secondary rhythmic sequence unique to this digest.
    for i in range(target_glyphs):
        idx = digest[(i + 1) % len(digest)] % len(pool)
        ch = pool[idx]
        if i > 0 and ch == glyphs[-1]:
            ch = pool[(idx + 1) % len(pool)]
        glyphs.append(ch)
    if len(set(glyphs)) < 3:
        for ch in pool:
            if ch not in glyphs:
                glyphs[-1] = ch
                break

    pal_clean = [
        str(c).strip().lower()
        for c in palette
        if isinstance(c, str) and str(c).strip().lower() in _VALID_COLORS
    ]
    defaults = list(_ERA_DEFAULT_COLORS.get(era, _ERA_DEFAULT_COLORS["medieval"]))
    merged_colors: list[str] = []
    for c in (*pal_clean, *defaults):
        if c not in merged_colors:
            merged_colors.append(c)
    color_count = 3 + (digest[9] % 2)  # 3..4 colors
    colors: list[str] = []
    offset = digest[10] % len(merged_colors)
    for i in range(min(color_count, len(merged_colors))):
        colors.append(merged_colors[(offset + i) % len(merged_colors)])

    adj = _NAME_ADJS[digest[11] % len(_NAME_ADJS)]
    noun = _NAME_NOUNS[digest[12] % len(_NAME_NOUNS)]
    return {"name": f"{adj} {noun}", "glyphs": glyphs, "colors": colors}


def _spec_inputs(state: GameState, rules_def: Mapping[str, Any] | None = None) -> dict[str, Any]:
    wc = state.world_concept if isinstance(state.world_concept, Mapping) else {}
    aes = wc.get("aesthetic") if isinstance(wc.get("aesthetic"), Mapping) else {}
    palette = aes.get("palette") if isinstance(aes.get("palette"), (list, tuple)) else ()
    motif = str(aes.get("motif", "") or "")
    era = str(wc.get("tech_era") or (rules_def or {}).get("tech_era") or "")
    return {
        "world_name": str(wc.get("name") or state.world_name or "Unwritten World"),
        "premise": str(wc.get("premise", "") or ""),
        "tone": str(wc.get("tone", "") or ""),
        "tech_era": era,
        "motif": motif,
        "palette": list(palette),
    }


def resolve_cursor_glitter(state: GameState) -> dict[str, Any]:
    """Return the active world's glittering cursor spec (non-mutating fallback if absent)."""
    wc = state.world_concept if isinstance(state.world_concept, Mapping) else {}
    norm = normalize_cursor_glitter(wc.get("cursor_glitter"))
    if norm is not None:
        return norm
    info = _spec_inputs(state)
    return fallback_cursor_glitter(
        state.seed,
        world_name=info["world_name"],
        motif=info["motif"],
        palette=info["palette"],
        tech_era=info["tech_era"],
    )


def cursor_glitter_frame(spec: Mapping[str, Any], frame: int) -> tuple[str, str, bool, bool]:
    """Return ``(glyph, color, bold, dim)`` for animation ``frame``."""
    glyphs = spec.get("glyphs") or ("*", "+", ".", ":")
    colors = spec.get("colors") or ("cyan", "yellow", "white")
    idx = max(0, int(frame))
    glyph = str(glyphs[idx % len(glyphs)])
    color = str(colors[idx % len(colors)])
    return glyph, color, (idx % 2 == 0), (idx % 4 == 3)


def glitter_frame_index(screen: Any) -> int:
    """Return current monotonic glitter frame index, or ``0`` on non-animated screens."""
    if not getattr(screen, "supports_animation", False):
        return 0
    return int(time.monotonic() * 1000 / GLITTER_FRAME_MS)


class CursorGlitterGenerator:
    """Background generator for ``state.world_concept['cursor_glitter']`` on older worlds."""

    def __init__(
        self,
        provider: AIProvider | None = None,
        budget: BudgetManager | None = None,
    ) -> None:
        self.provider = provider
        self.budget = budget
        self._lock = threading.Lock()
        self._pending = False
        self._started_runs: set[str] = set()
        self._result: tuple[str, dict[str, Any]] | None = None
        self._thread: threading.Thread | None = None

    @property
    def pending(self) -> bool:
        with self._lock:
            return self._pending

    def ensure_started(
        self,
        state: GameState,
        rules_def: Mapping[str, Any] | None = None,
        *,
        model: str | None = None,
    ) -> None:
        """Start background generation once if this world lacks a valid glittering cursor."""
        if not isinstance(state.world_concept, dict):
            state.world_concept = {}
        if normalize_cursor_glitter(state.world_concept.get("cursor_glitter")) is not None:
            return
        run_id = state.run_id
        with self._lock:
            if run_id in self._started_runs or self._pending:
                return
            self._started_runs.add(run_id)

        info = _spec_inputs(state, rules_def)
        fallback = fallback_cursor_glitter(
            state.seed,
            world_name=info["world_name"],
            motif=info["motif"],
            palette=info["palette"],
            tech_era=info["tech_era"],
        )
        can_call_ai = (
            not state.offline_mode
            and self.provider is not None
            and (self.budget is None or self.budget.can_spend("flavor"))
        )
        if not can_call_ai:
            state.world_concept["cursor_glitter"] = fallback
            return

        provider = self.provider
        assert provider is not None
        budget = self.budget
        prompt = render_prompt(
            "cursor_glitter",
            world_name=info["world_name"],
            premise=info["premise"] or "(unspecified)",
            tone=info["tone"] or "(unspecified)",
            tech_era=info["tech_era"] or "medieval",
            motif=info["motif"] or info["world_name"],
            palette=", ".join(str(c) for c in info["palette"]) or "cyan, yellow, white",
        )
        req = AIRequest(
            role="flavor",
            kind="cursor_glitter",
            schema_id="cursor_glitter",
            prompt=prompt,
            model=model,
            max_latency_s=30.0,
        )

        with self._lock:
            self._pending = True

        def _worker() -> None:
            chosen = fallback
            try:
                resp = asyncio.run(provider.generate(req))
                if budget is not None:
                    budget.record("flavor", resp.usage)
                if resp.error is None:
                    norm = normalize_cursor_glitter(resp.data)
                    if norm is not None:
                        chosen = norm
            except Exception:
                chosen = fallback
            finally:
                with self._lock:
                    self._result = (run_id, chosen)
                    self._pending = False

        self._thread = threading.Thread(target=_worker, name="udom-cursor-glitter", daemon=True)
        self._thread.start()

    def collect(self, state: GameState) -> dict[str, Any] | None:
        """Apply a finished background cursor spec to ``state.world_concept`` without chat spam."""
        with self._lock:
            if self._result is None:
                return None
            run_id, spec = self._result
            if run_id != state.run_id:
                return None
            self._result = None
        if not isinstance(state.world_concept, dict):
            state.world_concept = {}
        state.world_concept["cursor_glitter"] = spec
        return spec
