"""Pantheon helpers, altar alignment, conversion, and desecration."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from udom.story.chronicle import append_event

if TYPE_CHECKING:
    from udom.engine.game import GameState


@dataclass(frozen=True)
class AltarActionResult:
    """Outcome of converting or desecrating an altar."""

    ok: bool
    god_id: str
    message: str
    piety_delta: int = 0
    rival_wrath: dict[str, int] | None = None


def get_god(pantheon: list[dict[str, Any]], god_id: str) -> dict[str, Any] | None:
    """Return god dict matching ``god_id``, or ``None``."""
    for g in pantheon:
        if str(g.get("id", "")) == god_id:
            return g
    return None


def altar_god_for_pos(
    pantheon: list[dict[str, Any]],
    level_id: str,
    x: int,
    y: int,
) -> dict[str, Any] | None:
    """Deterministically assign an altar tile ``(level_id, x, y)`` to a god in ``pantheon``."""
    if not pantheon:
        return None
    digest = hashlib.sha256(f"{level_id}:{x}:{y}".encode()).digest()
    idx = int.from_bytes(digest[:4], "big") % len(pantheon)
    return pantheon[idx]


def rival_gods(pantheon: list[dict[str, Any]], god_id: str) -> list[str]:
    """Return IDs of rival gods for ``god_id`` (explicit ``rivals`` or all others)."""
    god = get_god(pantheon, god_id)
    if god is None:
        return []
    explicit = god.get("rivals")
    if isinstance(explicit, list) and explicit:
        return [str(r) for r in explicit if str(r) != god_id]
    return [str(g["id"]) for g in pantheon if str(g.get("id", "")) != god_id]


def convert_altar(
    state: GameState,
    god_id: str,
    *,
    previous_god_id: str | None = None,
    piety_gain: int = 12,
    wrath_penalty: int = 10,
) -> AltarActionResult:
    """Consecrate an altar to ``god_id``, angering the former owner if any."""
    god = get_god(state.pantheon, god_id)
    if god is None:
        return AltarActionResult(False, god_id, "No such deity answers.")
    state.piety[god_id] = max(-100, min(100, int(state.piety.get(god_id, 0)) + piety_gain))
    wrath: dict[str, int] = {}
    if previous_god_id and previous_god_id != god_id:
        cur = int(state.piety.get(previous_god_id, 0))
        state.piety[previous_god_id] = max(-100, min(100, cur - wrath_penalty))
        wrath[previous_god_id] = -wrath_penalty
    msg = f"The altar flares as it is consecrated to {god.get('name', god_id)}."
    state.add_message(msg, importance="high")
    append_event(
        state,
        "pray",
        msg,
        actors=[f"e:{state.player_id}", f"god:{god_id}"],
        weight=0.80,
        tags=["altar", "convert", god_id],
    )
    return AltarActionResult(True, god_id, msg, piety_delta=piety_gain, rival_wrath=wrath)


def desecrate_altar(
    state: GameState,
    god_id: str,
    *,
    piety_loss: int = 25,
    rival_gain: int = 6,
) -> AltarActionResult:
    """Desecrate an altar, incurring severe piety loss and wrath from ``god_id``."""
    god = get_god(state.pantheon, god_id)
    gname = str(god.get("name", god_id)) if god else god_id
    state.piety[god_id] = max(-100, min(100, int(state.piety.get(god_id, 0)) - piety_loss))
    wrath: dict[str, int] = {god_id: -piety_loss}
    for rid in rival_gods(state.pantheon, god_id):
        state.piety[rid] = max(-100, min(100, int(state.piety.get(rid, 0)) + rival_gain))
        wrath[rid] = rival_gain
    msg = f"You shatter the offerings! The wrath of {gname} weighs upon you."
    state.add_message(msg, importance="high")
    append_event(
        state,
        "betray",
        f"Desecrated the altar of {gname}.",
        actors=[f"e:{state.player_id}", f"god:{god_id}"],
        weight=0.90,
        tags=["altar", "desecrate", god_id],
    )
    return AltarActionResult(True, god_id, msg, piety_delta=-piety_loss, rival_wrath=wrath)
