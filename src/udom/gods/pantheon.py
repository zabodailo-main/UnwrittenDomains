"""Pantheon helpers, altar alignment, conversion, desecration, and patron oaths."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from udom.engine.rng import Rng, derive_seed
from udom.gods.religion import (
    PATRON_MIN_PIETY,
    SHATTERED_ALTAR,
    altar_key,
    piety_tier,
    short_god_name,
    sync_player_divine_state,
)
from udom.story.chronicle import append_event
from udom.ui.keymap import ROW_LETTERS

if TYPE_CHECKING:
    from udom.engine.game import GameState

CONVERT_GAIN, CONVERT_WRATH = 12, 10
DESECRATE_LOSS, DESECRATE_RIVAL_GAIN = 25, 6
PATRON_GAIN, PATRON_LEFT_LOSS = 5, 15


@dataclass(frozen=True)
class AltarActionResult:
    """Outcome of converting, desecrating, or swearing an oath at an altar."""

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


def is_altar_shattered(
    overrides: Mapping[str, str] | None,
    level_id: str,
    x: int,
    y: int,
) -> bool:
    """Return whether the altar at ``(level_id, x, y)`` has been desecrated."""
    if not overrides:
        return False
    return overrides.get(altar_key(level_id, x, y)) == SHATTERED_ALTAR


def altar_god_for_pos(
    pantheon: list[dict[str, Any]],
    level_id: str,
    x: int,
    y: int,
    *,
    overrides: Mapping[str, str] | None = None,
) -> dict[str, Any] | None:
    """Deterministically assign an altar tile ``(level_id, x, y)`` to a god in ``pantheon``.

    Respects persisted ``overrides`` from ``convert_altar`` and ``desecrate_altar``.
    """
    if not pantheon:
        return None
    if overrides:
        key = altar_key(level_id, x, y)
        if key in overrides:
            assigned = overrides[key]
            if assigned == SHATTERED_ALTAR:
                return None
            found = get_god(pantheon, assigned)
            if found is not None:
                return found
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


def _leaning(god: dict[str, Any]) -> tuple[int, int]:
    """Return where a god stands between evil and good, and between chaos and law."""
    words = re.findall(r"[a-z]+", str(god.get("alignment", "")).lower())
    return (
        ("good" in words) - ("evil" in words),
        ("lawful" in words) - ("chaotic" in words),
    )


def opposed_gods(pantheon: list[dict[str, Any]], god_id: str) -> list[str]:
    """Return IDs of the enemies of ``god_id``: explicit ``rivals``, or those of opposite alignment.

    Unlike with ``rival_gods``, a god can have none.
    """
    god = get_god(pantheon, god_id)
    if god is None:
        return []
    if isinstance(god.get("rivals"), list) and god["rivals"]:
        return rival_gods(pantheon, god_id)
    morals, order = _leaning(god)
    out = []
    for other in pantheon:
        other_morals, other_order = _leaning(other)
        both = morals * other_morals
        if both < 0 or (both == 0 and order * other_order < 0):
            out.append(str(other["id"]))
    return out


def priest_god(
    pantheon: list[dict[str, Any]], seed: int, level_id: str, x: int, y: int
) -> dict[str, Any]:
    """Pick the god that the priest beside an altar serves: often its owner, or else any."""
    rng = Rng(derive_seed(seed, f"{level_id}:affinity:{x},{y}"))
    owner = altar_god_for_pos(pantheon, level_id, x, y)
    return owner if owner is not None and rng.randint(1, 2) == 1 else rng.choice(pantheon)


def gods_to_choose(
    pantheon: list[dict[str, Any]], owner_id: str = ""
) -> list[tuple[str, dict[str, Any]]]:
    """Return who an altar can be consecrated to, each with the key in the altar menu."""
    others = [g for g in pantheon if str(g.get("id", "")) != owner_id or not owner_id]
    return list(zip(ROW_LETTERS, others, strict=False))


def convert_altar(
    state: GameState,
    god_id: str,
    *,
    previous_god_id: str | None = None,
    piety_gain: int = CONVERT_GAIN,
    wrath_penalty: int = CONVERT_WRATH,
    altar_pos: tuple[str, int, int] | None = None,
) -> AltarActionResult:
    """Consecrate an altar to ``god_id``, angering the former owner if any."""
    god = get_god(state.pantheon, god_id)
    if god is None:
        return AltarActionResult(False, god_id, "No such deity answers.")
    before = int(state.piety.get(god_id, 0))
    after = max(-100, min(100, before + piety_gain))
    state.piety[god_id] = after
    wrath: dict[str, int] = {}
    math_parts = [
        f"Altar consecrated: {short_god_name(god)} {before:+d}->{after:+d} "
        f"({piety_tier(after).label}, {piety_gain:+d})"
    ]
    if previous_god_id and previous_god_id != god_id:
        p_before = int(state.piety.get(previous_god_id, 0))
        p_after = max(-100, min(100, p_before - wrath_penalty))
        state.piety[previous_god_id] = p_after
        wrath[previous_god_id] = -wrath_penalty
        prev_god = get_god(state.pantheon, previous_god_id) or previous_god_id
        math_parts.append(
            f"{short_god_name(prev_god)} {p_before:+d}->{p_after:+d} ({-wrath_penalty:+d})"
        )
    if altar_pos is not None:
        state.altar_overrides[altar_key(*altar_pos)] = god_id
    sync_player_divine_state(state)
    msg = f"The altar flares as it is consecrated to {god.get('name', god_id)}."
    state.add_message(msg, importance="high")
    state.add_message(" | ".join(math_parts), importance="math")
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
    piety_loss: int = DESECRATE_LOSS,
    rival_gain: int = DESECRATE_RIVAL_GAIN,
    altar_pos: tuple[str, int, int] | None = None,
) -> AltarActionResult:
    """Desecrate an altar, incurring severe piety loss and wrath from ``god_id``."""
    god = get_god(state.pantheon, god_id)
    gname = str(god.get("name", god_id)) if god else god_id
    before = int(state.piety.get(god_id, 0))
    after = max(-100, min(100, before - piety_loss))
    state.piety[god_id] = after
    wrath: dict[str, int] = {god_id: -piety_loss}
    math_parts = [
        f"Altar desecrated: {short_god_name(god or gname)} {before:+d}->{after:+d} "
        f"({piety_tier(after).label}, {-piety_loss:+d})"
    ]
    for rid in rival_gods(state.pantheon, god_id):
        r_before = int(state.piety.get(rid, 0))
        r_after = max(-100, min(100, r_before + rival_gain))
        state.piety[rid] = r_after
        wrath[rid] = rival_gain
        rgod = get_god(state.pantheon, rid) or rid
        math_parts.append(f"{short_god_name(rgod)} {r_before:+d}->{r_after:+d} ({rival_gain:+d})")
    if altar_pos is not None:
        state.altar_overrides[altar_key(*altar_pos)] = SHATTERED_ALTAR
    if state.patron_god_id == god_id:
        state.patron_god_id = None
    sync_player_divine_state(state)
    msg = f"You shatter the offerings! The wrath of {gname} weighs upon you."
    state.add_message(msg, importance="high")
    state.add_message(" | ".join(math_parts), importance="math")
    append_event(
        state,
        "betray",
        f"Desecrated the altar of {gname}.",
        actors=[f"e:{state.player_id}", f"god:{god_id}"],
        weight=0.90,
        tags=["altar", "desecrate", god_id],
    )
    return AltarActionResult(True, god_id, msg, piety_delta=-piety_loss, rival_wrath=wrath)


def swear_patron(state: GameState, god_id: str) -> AltarActionResult:
    """Swear an oath making ``god_id`` the hero's primary patron deity."""
    god = get_god(state.pantheon, god_id)
    if god is None:
        return AltarActionResult(False, god_id, "No such deity answers.")
    gname = str(god.get("name", god_id))
    cur = int(state.piety.get(god_id, 0))
    if state.patron_god_id == god_id:
        return AltarActionResult(False, god_id, f"You are already sworn to {gname}.")
    if cur < PATRON_MIN_PIETY:
        return AltarActionResult(
            False,
            god_id,
            f"{gname} demands at least {PATRON_MIN_PIETY} favor "
            f"for a patron oath ({cur}/{PATRON_MIN_PIETY}).",
        )
    old_id = state.patron_god_id
    wrath: dict[str, int] = {}
    after = max(-100, min(100, cur + PATRON_GAIN))
    state.piety[god_id] = after
    math_parts = [
        f"Patron oath: {short_god_name(god)} {cur:+d}->{after:+d} "
        f"({piety_tier(after).label}, +{PATRON_GAIN}, +1 rank boost)"
    ]
    if old_id and old_id != god_id:
        o_before = int(state.piety.get(old_id, 0))
        o_after = max(-100, min(100, o_before - PATRON_LEFT_LOSS))
        state.piety[old_id] = o_after
        wrath[old_id] = -PATRON_LEFT_LOSS
        ogod = get_god(state.pantheon, old_id) or old_id
        math_parts.append(
            f"forsaken {short_god_name(ogod)} {o_before:+d}->{o_after:+d} (-{PATRON_LEFT_LOSS})"
        )
    state.patron_god_id = god_id
    sync_player_divine_state(state)
    msg = f"You swear yourself to {gname}! Their favor now burns stronger."
    state.add_message(msg, importance="high")
    state.add_message(" | ".join(math_parts), importance="math")
    append_event(
        state,
        "oath",
        f"Swore patron oath to {gname}.",
        actors=[f"e:{state.player_id}", f"god:{god_id}"],
        weight=0.90,
        tags=["altar", "oath", "patron", god_id],
    )
    return AltarActionResult(True, god_id, msg, piety_delta=PATRON_GAIN, rival_wrath=wrath)
