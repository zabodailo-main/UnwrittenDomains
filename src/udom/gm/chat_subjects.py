"""What the messages and pictures of the GM chat are about."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from udom.gm.picture_files import subject_key

if TYPE_CHECKING:
    from udom.engine.game import GameState

ART_MARKER = "Illustration: "
GRAVE_MARKER = "Grave of "
_PICKED_UP_TURNS = 10
_GRAVE_TURNS = 2


def caption_name(entry: dict[str, Any]) -> str:
    """Return the name of what a picture entry shows, without its stats and source."""
    return str(entry.get("text", "")).removeprefix(ART_MARKER).split(" (", 1)[0].strip()


def is_picture(entry: dict[str, Any]) -> bool:
    """Return whether ``entry`` is a picture, or was one until it expired."""
    return entry.get("kind") == "art" or "art" in entry


def expire_graves(state: GameState) -> None:
    """Remove the pictures of graves after two turns. Their captions stay."""
    for entry in state.gm_chat_history:
        if "art" in entry and caption_name(entry).startswith(GRAVE_MARKER):
            since = int(entry.setdefault("grave_turn", entry.get("turn", state.turn)))
            if state.turn - since >= _GRAVE_TURNS:
                del entry["art"]


# --- Characters ---------------------------------------------------------------------------


def _characters(state: GameState) -> list[tuple[int, str, tuple[int, int]]]:
    """Return ``(id, name, rank)`` of the creatures a message can be about.

    These are the ones on this level and the ones with a picture or grave in the chat. The
    lowest rank is the likeliest among creatures of the same name.
    """
    last_told: dict[int, int] = {}
    pictured: dict[int, str] = {}
    for i, entry in enumerate(state.gm_chat_history):
        npc = entry.get("npc")
        if npc is None:
            continue
        last_told[npc] = i
        if "art" in entry:
            pictured[npc] = caption_name(entry).removeprefix(GRAVE_MARKER)
    level = state.levels.get(state.current_level_id)
    visible = level.visible if level is not None else ()
    found: list[tuple[int, str, tuple[int, int]]] = []
    for actor in state.entities.actors_on(state.current_level_id):
        if actor.id == state.player_id or actor.pos is None:
            continue
        seen = (actor.pos[1], actor.pos[2]) in visible
        rank = 0 if seen else 1 if actor.id in pictured else 2
        found.append((actor.id, str(actor.name), (rank, -last_told.get(actor.id, -1))))
        pictured.pop(actor.id, None)
    found += [(npc, name, (1, -last_told[npc])) for npc, name in pictured.items()]
    return [c for c in found if len(c[1].strip()) >= 3]


def _ways_to_say(name: str) -> list[str]:
    """Return patterns for a name: in full, "Nadia" and "the merchant" for a longer one."""
    ways = [rf"\b{re.escape(name)}(?:es|s)?\b"]
    given, the, _ = name.partition(" the ")
    if the and len(given) >= 3:
        ways.append(rf"\b{re.escape(given)}\b")
    words = name.split()
    if len(words) > 1:
        ways.append(rf"\bthe {re.escape(words[-1])}\b")
    return ways


def npc_in_text(state: GameState, text: str) -> int | None:
    """Return the id of the creature that ``text`` names first."""
    for item in state.entities.all():
        # "Orc Blade" is not about an orc.
        if item.kind == "item" and len(item.name) >= 3 and item.name.lower() in text.lower():
            text = re.sub(
                re.escape(item.name), lambda m: "." * len(m[0]), text, flags=re.IGNORECASE
            )
    best: tuple[Any, ...] | None = None
    for npc, name, rank in _characters(state):
        for way in _ways_to_say(name):
            match = re.search(way, text, re.IGNORECASE)
            if match is not None:
                hit = (match.start(), -len(match[0]), rank, npc)
                best = hit if best is None else min(best, hit)
    return best[-1] if best is not None else None


def npc_named(state: GameState, name: str) -> int | None:
    """Return the id of the creature called ``name``."""
    key = subject_key(name)
    same = [(rank, npc) for npc, called, rank in _characters(state) if subject_key(called) == key]
    return min(same)[1] if same else None


def has_picture(state: GameState, npc: int | None) -> bool:
    """Return whether the creature's picture or grave is in the chat."""
    return npc is not None and any(
        "art" in m and m.get("npc") == npc for m in state.gm_chat_history
    )


def find_npc(state: GameState, entry: dict[str, Any]) -> int | None:
    """Return the creature that a new chat entry is about.

    A question and its answer stay together, so each takes over what the other is about.
    """
    text = str(entry.get("text", ""))
    kind = entry.get("kind")
    if is_picture(entry):
        return npc_named(state, caption_name(entry))
    if kind not in ("chat", "narrator", "system") or (kind == "system" and "\n" in text):
        return None
    question = None
    if entry.get("role") == "gm" and kind != "narrator":
        spoken = (
            m
            for m in reversed(state.gm_chat_history)
            if not is_picture(m) and m.get("kind") != "system"
        )
        last = next(spoken, None)
        question = last if last is not None and last.get("role") == "user" else None
    if question is not None and question.get("npc") is not None:
        return int(question["npc"])
    npc = npc_in_text(state, text)
    if npc is not None and question is not None and kind == "chat":
        question["npc"] = npc
    return npc


# --- Items --------------------------------------------------------------------------------


def item_taken(state: GameState, name: str) -> None:
    """Remove the pictures of an item the hero picked up. Their captions stay."""
    key = subject_key(name)
    state.picked_up[key] = state.turn
    for entry in state.gm_chat_history:
        if "art" in entry and entry.get("npc") is None and subject_key(caption_name(entry)) == key:
            del entry["art"]


def just_taken(state: GameState, key: str, since: int | None = None) -> bool:
    """Return whether the hero picked the item up since turn ``since``, or a moment ago."""
    turn = state.picked_up.get(key)
    start = state.turn - _PICKED_UP_TURNS if since is None else since
    return turn is not None and turn >= start
