"""What the messages and pictures of the GM chat are about."""

from __future__ import annotations

import re
from heapq import merge
from typing import TYPE_CHECKING, Any

from udom.gm.picture_files import subject_key

if TYPE_CHECKING:
    from udom.engine.game import GameState

ART_MARKER = "Illustration: "
GRAVE_MARKER = "Grave of "
_PICKED_UP_TURNS = 10
_GRAVE_TURNS = 2
_RECENT_MESSAGES = 40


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


def _characters(
    state: GameState, *, log: bool = False
) -> list[tuple[int, str, tuple[int, int]]]:
    """Return ``(id, name, rank)`` of the creatures a message can be about.

    These are the ones on this level and the ones with a picture or grave in the chat. For the
    ``log``, they are also the ones it just told about, because a dead creature is removed
    before its loot is. The lowest rank is the likeliest among creatures of the same name.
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
    just_told: dict[int, str] = {}
    if log:
        for i, msg in enumerate(state.messages[-_RECENT_MESSAGES:], len(state.gm_chat_history)):
            if msg.npc is not None:
                last_told[msg.npc] = i
                if msg.turn >= state.turn - 1:
                    just_told[msg.npc] = msg.about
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
        just_told.pop(actor.id, None)
    found += [(npc, name, (0, -last_told[npc])) for npc, name in just_told.items()]
    found += [
        (npc, name, (1, -last_told[npc])) for npc, name in pictured.items() if npc not in just_told
    ]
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


def npc_in_text(state: GameState, text: str, *, log: bool = False) -> int | None:
    """Return the id of the creature that ``text`` names first."""
    for item in state.entities.all():
        # "Orc Blade" is not about an orc.
        if item.kind == "item" and len(item.name) >= 3 and item.name.lower() in text.lower():
            text = re.sub(
                re.escape(item.name), lambda m: "." * len(m[0]), text, flags=re.IGNORECASE
            )
    best: tuple[Any, ...] | None = None
    for npc, name, rank in _characters(state, log=log):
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


def item_in_text(state: GameState, text: str) -> str:
    """Return the name of the item that ``text`` names first. Money doesn't count."""
    names = {e.name for e in state.entities.all() if e.kind == "item" and "gold" not in e.tags}
    # Used up or thrown away.
    names |= {m.about for m in state.messages[-_RECENT_MESSAGES:] if m.npc is None and m.about}
    low = text.lower()
    hits: list[tuple[int, int, str]] = []
    for name in names:
        if len(name) >= 3 and name.lower() in low:
            match = re.search(rf"\b{re.escape(name)}(?:es|s)?\b", text, re.IGNORECASE)
            if match is not None:
                hits.append((match.start(), -len(name), name))
    return min(hits)[2] if hits else ""


def find_item(state: GameState, entry: dict[str, Any]) -> str:
    """Return the key of the item that a new chat entry is about.

    An answer belongs to the item only if the question named it, as answers often list several.
    """
    if is_picture(entry):
        return subject_key(caption_name(entry))
    kind, role = entry.get("kind"), entry.get("role")
    if kind == "narrator" or (kind == "chat" and role == "user"):
        return subject_key(item_in_text(state, str(entry.get("text", ""))))
    if kind == "chat" and state.gm_chat_history:
        last = state.gm_chat_history[-1]
        if last.get("role") == "user":
            return str(last.get("item", ""))
    return ""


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


# --- The log ------------------------------------------------------------------------------


def message_subject(state: GameState, text: str, *, math: bool = False) -> tuple[int | None, str]:
    """Return the creature a new log message is about and its name, or ``None`` and an item.

    Fight ``math`` belongs to the message before it.
    """
    if math and state.messages and state.messages[-1].turn == state.turn:
        return state.messages[-1].npc, state.messages[-1].about
    npc = npc_in_text(state, text, log=True)
    if npc is None:
        return None, item_in_text(state, text)
    actor = state.entities.get(npc)
    if actor is not None:
        return npc, str(actor.name)
    told = (m.about for m in reversed(state.messages) if m.npc == npc)
    pictured = (
        caption_name(m).removeprefix(GRAVE_MARKER)
        for m in state.gm_chat_history
        if is_picture(m) and m.get("npc") == npc
    )
    return npc, next(told, "") or next(pictured, "")


def place_old_messages(state: GameState) -> None:
    """Give the messages and chat entries of a run saved by an older version order and subject."""
    if not state.messages or state.messages[-1].seq:
        return
    messages, chat = state.messages, state.gm_chat_history
    told: list[Any] = sorted([*messages, *chat], key=_turn_of)
    state.messages = []
    for seq, entry in enumerate(told, 1):
        if isinstance(entry, dict):
            entry["seq"] = seq
            continue
        turn, state.turn = state.turn, entry.turn
        entry.npc, entry.about = message_subject(state, entry.text, math=entry.importance == "math")
        state.turn = turn
        entry.seq = seq
        state.messages.append(entry)


def _turn_of(entry: Any) -> int:
    return int(entry.get("turn", 0) if isinstance(entry, dict) else entry.turn)


def subject_of(entry: dict[str, Any]) -> int | str | None:
    """Return what an entry is about: the id of a creature, or the key of an item or picture."""
    if entry.get("npc") is not None:
        return int(entry["npc"])
    if entry.get("item"):
        return str(entry["item"])
    return subject_key(caption_name(entry)) or None if is_picture(entry) else None


def timeline(state: GameState) -> list[dict[str, Any]]:
    """Return the chat with the log in it, in the order in which things were told.

    The chat already has some of the log as notes. Those messages are left out.
    """
    chat = list(state.gm_chat_history)  # The GM thread may add an entry meanwhile.
    notes = {(m.get("turn"), m.get("text")) for m in chat if m.get("kind") == "system"}
    log = [
        {
            "turn": m.turn,
            "role": "log",
            "kind": "log",
            "text": m.text,
            "seq": m.seq,
            "npc": m.npc,
            "item": subject_key(m.about) if m.npc is None else "",
            "message": m,
        }
        for m in state.messages
        if (m.turn, m.text) not in notes
    ]
    return list(merge(chat, log, key=lambda m: int(m.get("seq", 0))))
