"""The color of the moving border glyphs, which shows how healthy the hero is.

Soft terminal colors have only a few shades between red and green, so neighboring shades are
mixed cell by cell. That makes nearly every percent look a little different.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

#: A border color that ``Screen.put`` replaces with the hero's health color.
HEALTH = "health"

#: From nearly dead to nearly healthy. The last one is only for full health.
SHADES = ("x167", "x173", "x179", "x143", "x107", "x71", "x77")
CALM = "x65"
FAINT = {
    "x167": "x95",
    "x173": "x130",
    "x179": "x136",
    "x143": "x100",
    "x107": "x64",
    "x71": "x65",
    "x77": "x71",
    "x65": "x22",
}
BRIGHT_TURNS = 5

_ALMOST_FULL = len(SHADES) - 2
_CALM_SHARE = 0.5
_SHADES_PER_SECOND = 2.5
_LONGEST_FRAME = 0.35
_SHORTEST_FRAME = 0.05


def basic_color(shade: str) -> str:
    """Return the plain color name closest in meaning to ``shade``."""
    if shade == CALM:
        return "green"
    return ("red", "red", "yellow", "yellow", "green", "green", "green")[SHADES.index(shade)]


class HealthGlow:
    """Follows one hero's health and moves the border color softly after it."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._state: Any = None
        self._full = False
        self._full_since: int | None = None
        self._shown = (0.0, 0.0)
        self._at = 0.0

    def follow(self, state: Any) -> None:
        """Show the health of the hero in ``state``; ``None`` gives the theme its color back."""
        if state is self._state:
            return
        self._state = state
        self._full_since = None
        self._full = self._health() >= 1.0
        self._shown = self._target()
        self._at = self._clock()

    def _health(self) -> float:
        state = self._state
        player = state.entities.get(state.player_id) if state is not None else None
        if player is None or not state.alive:
            return 0.0
        most = float(player.stats.get("hp_max", 0) or 0)
        hp = float(player.stats.get("hp", 0) or 0)
        return max(0.0, min(1.0, hp / most)) if most > 0 else 0.0

    @property
    def active(self) -> bool:
        return self._health() > 0.0

    def _target(self) -> tuple[float, float]:
        """Return the place in ``SHADES``, and the share of cells in the calm green."""
        health = self._health()
        full = health >= 1.0
        if full and not self._full:
            self._full_since = self._state.turn
        self._full = full
        if not full:
            return max(0.0, (health - 0.01) / 0.99) * _ALMOST_FULL, 0.0
        if self._full_since is not None:
            if self._state.turn - self._full_since < BRIGHT_TURNS:
                return float(_ALMOST_FULL + 1), 0.0
            self._full_since = None
        return float(_ALMOST_FULL), _CALM_SHARE

    @property
    def moving(self) -> bool:
        """Whether the color is still on its way to the current health."""
        return self.active and self._shown != self._target()

    def _step(self) -> tuple[float, float]:
        target = self._target()
        now = self._clock()
        passed = now - self._at
        if passed >= _SHORTEST_FRAME:
            self._at = now
            # After a pause the change still has to begin slowly.
            reach = min(passed, _LONGEST_FRAME) * _SHADES_PER_SECOND
            place, calm = (
                was + max(-reach, min(reach, to - was))
                for was, to in zip(self._shown, target, strict=True)
            )
            self._shown = place, calm
        return self._shown

    def color_at(self, x: int, y: int, *, soft: bool = True) -> str:
        """Return the shade for one cell. Without ``soft``, skip the gradual change."""
        place, calm = self._step() if soft else self._target()
        # Spreads the two shades evenly along rows and columns, and never flickers.
        rank = (x * 0.6180339887 + y * 0.7548776662) % 1.0
        low = int(place)
        shade = SHADES[low + (rank < place - low)]
        return CALM if shade == SHADES[_ALMOST_FULL] and rank < calm else shade


GLOW = HealthGlow()
