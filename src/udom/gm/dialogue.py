"""NPC dialogue handler with StoryState memory, topic menu, and offline fallback."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from udom.ai.budget import BudgetManager
from udom.ai.ollama_backend import is_local_model
from udom.ai.prompts import render_prompt
from udom.ai.provider import AIProvider, AIRequest
from udom.engine.priests import is_priest
from udom.engine.trade import is_merchant
from udom.gm import directions, requests, rumors
from udom.gm.adjudicator import _call_provider, apply_gm_ops
from udom.gm.compact import fit, slim
from udom.gm.context import pack_gm_context
from udom.gm.quests import (
    announce_new,
    asks_for_work,
    completion_line,
    deliver,
    offer,
    quest_talk,
    waiting_line,
)
from udom.rules.client import RulesInterface
from udom.story.chronicle import append_event
from udom.story.state import StoryState

if TYPE_CHECKING:
    from udom.engine.entities import Entity
    from udom.engine.game import GameState

FAREWELL = "Farewell."
DEFAULT_TOPICS: tuple[str, ...] = (
    "Heard any rumors?",
    "Do you have any work for me?",
    "Who is watching over me?",
    "Are there dangers nearby?",
    FAREWELL,
)
# The screen has room for six.
_PRIEST_TOPICS: tuple[str, ...] = (
    requests.TRADE_TOPIC,
    requests.FAITH_TOPIC,
    *(t for t in DEFAULT_TOPICS if "dangers" not in t),
)
_TRADER_TOPICS: tuple[str, ...] = (requests.TRADE_TOPIC, *DEFAULT_TOPICS)
MAX_REPLY = 600
_MAX_TOPIC = 60
_MAX_SAID = 12  # Earlier lines of a conversation that the AI gets.
_GREETINGS = (
    "Well met, stranger. What do you want to know?",
    "Yes? Speak up, I am listening.",
    "A new face. What brings you to me?",
    "I have a moment. What is it?",
)
_GREETINGS_AGAIN = (
    "You again. What is it this time?",
    "Back already? Go on, then.",
    "I remember you. What do you need?",
)


@dataclass
class DialogueResponse:
    """Result of one NPC dialogue turn."""

    npc_id: str
    npc_name: str
    reply: str
    topics: list[str] = field(default_factory=list)
    memory_note: str = ""
    disposition_delta: int = 0
    end_dialogue: bool = False
    used_ai: bool = False
    # What the log told meanwhile, such as a new quest or a reward.
    notes: list[str] = field(default_factory=list)
    action: str = ""  # "trade" asks for the trade screen.


@dataclass(frozen=True)
class Line:
    """One line of a conversation. ``who`` is ``npc``, ``hero``, or ``note`` for game messages."""

    who: str
    text: str


def first_topics(npc: Entity | None) -> tuple[str, ...]:
    """Return what the hero can say at the start of a conversation."""
    if npc is not None and is_priest(npc):
        return _PRIEST_TOPICS
    return _TRADER_TOPICS if npc is not None and is_merchant(npc) else DEFAULT_TOPICS


def _is_farewell(text: str) -> bool:
    return text.strip().lower().rstrip(".!") in ("farewell", "bye", "goodbye", "leave", "quit")


def _spoken(npc_name: str, reply: str) -> str:
    """Return only the words of ``Name says, 'words'``, because the screen shows who speaks."""
    match = re.fullmatch(rf"(?:{re.escape(npc_name)} says, )?(['\"])(.*)\1", reply, re.DOTALL)
    return match[2] if match is not None else reply


def news(state: GameState, before: Sequence[Any]) -> list[str]:
    """Return the log lines added since ``before`` that belong to the story."""
    known = {id(m) for m in before}
    return [m.text for m in state.messages if id(m) not in known and m.is_story]


def greeting(state: GameState, npc: Entity, rules: RulesInterface) -> list[Line]:
    """Return what the person says first, without AI. Completes any ready quest turn-in."""
    before = list(state.messages)
    done = deliver(state, npc.id, rules)
    if done is not None:
        return [
            Line("npc", completion_line(done)),
            *(Line("note", n) for n in news(state, before)),
        ]
    wait = waiting_line(state, npc.id)
    if wait is not None:
        return [Line("npc", wait)]
    lines = _GREETINGS_AGAIN if npc.state.get("dialogue") else _GREETINGS
    return [Line("npc", lines[npc.id % len(lines)])]


def tell_chat(state: GameState, npc: Entity, lines: Sequence[Line]) -> None:
    """Add lines of a conversation to the history of the GM chat, beside the person's picture."""
    from udom.gm.chat import _append_chat

    names = {"npc": npc.name, "hero": state.player().name}
    for line in lines:
        if line.who in names:
            text = f"{names[line.who]}: {line.text}"
            _append_chat(state, line.who, text, kind="dialogue", npc=npc.id)
        else:
            _append_chat(state, "gm", line.text, kind="system", npc=npc.id)


def _whole_sentences(text: str) -> str:
    """Shorten ``text`` to ``MAX_REPLY`` after a sentence, or after a word if it has none."""
    cut = text[:MAX_REPLY]
    ends = [m.end() for m in re.finditer(r"[.!?][\"'”’]*(?=\s)", cut)]
    return cut[: ends[-1]] if ends else cut[: MAX_REPLY - 3].rsplit(" ", 1)[0] + "..."


def get_npc_record(
    story: StoryState | None, npc_id: str, npc_name: str, npc: Entity | None = None
) -> dict[str, Any]:
    """Fetch or initialize an NPC record in ``story.npcs``, or else on the ``npc`` itself."""
    if story is None:
        rec = npc.state.setdefault("dialogue", {}) if npc is not None else {}
        rec.setdefault("persona", f"{npc_name}, a watchful local.")
        rec.setdefault("memory", [])
        return rec
    rec = story.npcs.setdefault(
        npc_id,
        {
            "id": npc_id,
            "name": npc_name,
            "persona": f"{npc_name}, a cautious witness to the changing laws.",
            "disposition": 0,
            "memory": [],
        },
    )
    rec.setdefault("name", npc_name)
    rec.setdefault("persona", f"{npc_name}, a cautious witness to the changing laws.")
    rec.setdefault("disposition", 0)
    rec.setdefault("memory", [])
    return rec


def fallback_dialogue_turn(
    npc_name: str,
    player_input: str,
    *,
    world_name: str = "The Old Law",
    memories: list[str] | None = None,
) -> dict[str, Any]:
    """Deterministic offline dialogue response referencing NPC memory and world laws."""
    low = player_input.strip().lower()
    if _is_farewell(low):
        return {
            "reply": f"{npc_name} nods quietly. 'Walk carefully beneath {world_name}.'",
            "topics": [],
            "memory_note": "",
            "disposition_delta": 0,
            "ops": [],
            "end_dialogue": True,
        }
    if "law" in low or "altar" in low or "god" in low:
        reply = (
            f"{npc_name} murmurs, 'Only an altar prayer can bend the laws of {world_name}. "
            "Bring offering or conviction.'"
        )
    elif "danger" in low or "dungeon" in low or "monster" in low:
        reply = (
            f"{npc_name} lowers their voice. 'Something stirs in the depths nearby. "
            "Watch your footing.'"
        )
    elif "rumor" in low or "news" in low or "story" in low:
        if memories:
            reply = f"{npc_name} recalls: '{memories[-1]}' Then adds, 'The frontier shifts fast.'"
        else:
            reply = f"{npc_name} says, 'Travelers whisper of unwritten places beyond the mist.'"
    else:
        reply = (
            f"{npc_name} considers your words about '{player_input.strip()[:40]}'. "
            "'Few speak plainly out here.'"
        )
    return {
        "reply": reply,
        "topics": list(DEFAULT_TOPICS),
        "memory_note": (
            f"Player spoke about: {player_input.strip()[:60]}" if player_input.strip() else ""
        ),
        "disposition_delta": 0,
        "ops": [],
        "end_dialogue": False,
    }


def _transcript(npc_name: str, said: Sequence[Line]) -> str:
    names = {"npc": npc_name, "hero": "Player"}
    lines = [f"{names[s.who]}: {s.text}" for s in said if s.who in names]
    return "\n".join(lines[-_MAX_SAID:]) or "(it starts now)"


def run_dialogue_turn(
    state: GameState,
    npc_id: str,
    npc_name: str,
    player_input: str,
    rules: RulesInterface,
    *,
    story: StoryState | None = None,
    provider: AIProvider | None = None,
    budget: BudgetManager | None = None,
    model: str = "gemini-helium-low",
    said: Sequence[Line] = (),
) -> DialogueResponse:
    """Execute one turn of dialogue with an NPC, recording memory and chronicle event.

    ``said`` is the conversation so far, without ``player_input``.
    """
    before = list(state.messages)
    ref = npc_id.removeprefix("e:")
    npc = state.entities.get(int(ref)) if ref.isdigit() else None
    rec = get_npc_record(story, npc_id, npc_name, npc)
    memories: list[str] = [str(m) for m in rec.get("memory", ())]
    cleaned = player_input.strip() or "rumors"
    payload: dict[str, Any] | None = None
    used_ai = False
    facts, line, may_offer = ("You have no work for the hero.", "", False)
    leaving = _is_farewell(cleaned)
    if npc is not None and npc.faction == "peaceful" and not leaving:
        # "Where is my quest?" is no wish for another one.
        about_own = requests.asks_about_own_quest(cleaned)
        facts, line, may_offer = quest_talk(state, npc, "" if about_own else cleaned, rules)
    # A freed prisoner is off the map already, but still has something to tell.
    rumor = None
    wish: requests.Answer | None = None
    friendly = ref.isdigit() and not leaving and (npc is None or npc.faction == "peaceful")
    if (
        friendly
        and rumors.asks_for_rumors(cleaned)
        and not asks_for_work(cleaned)
    ):
        rumor, told, line = rumors.talk(state, npc_name, int(ref), rules.define())
        facts, may_offer = f"{facts}\n{told}", False
    elif friendly and (requests.asks_about_own_quest(cleaned) or not asks_for_work(cleaned)):
        wish = requests.answer(state, npc, npc_name, int(ref), cleaned, rules)
        if wish is not None:
            facts, line, may_offer = f"{facts}\n{wish.facts}", wish.line, False
    trading = wish is not None and wish.action == "trade"

    can_call_ai = (
        provider is not None
        and not trading
        and not leaving
        and not state.offline_mode
        and (budget is None or budget.can_spend("gm"))
    )
    if can_call_ai and provider is not None:
        if friendly:
            facts = f"{facts}\n{requests.background(state, npc, rules)}"
        parts = {
            "npc_persona": str(rec.get("persona", npc_name)),
            "memories": "\n".join(f"- {m}" for m in memories[-6:]) or "(none yet)",
            "conversation": _transcript(npc_name, said),
            "player_input": cleaned,
            "quest": facts,
        }
        if is_local_model(model):
            # The full context is longer than a small model can read in time, or at all.
            place = state.current_level().name
            prompt = render_prompt("dialogue_local", world=state.world_name, place=place, **parts)
        else:
            ctx = pack_gm_context(state, rules, radius=3, story=story, chronicle_limit=5)
            prompt = fit(
                slim(state, ctx),
                cleaned,
                lambda facts, _talk: render_prompt("dialogue_turn", context=facts, **parts),
            )
        req = AIRequest(
            role="gm",
            kind="dialogue_turn",
            schema_id="dialogue_turn",
            prompt=prompt,
            model=model,
        )
        try:
            resp = _call_provider(provider, req)
            if budget is not None:
                budget.record("gm", resp.usage)
            if isinstance(resp.data, dict) and isinstance(resp.data.get("reply"), str):
                payload = resp.data
                used_ai = True
        except Exception:
            payload = None

    if payload is None:
        payload = fallback_dialogue_turn(
            npc_name,
            cleaned,
            world_name=state.world_name,
            memories=memories,
        )
        if line:
            payload["reply"] = f"{npc_name} says, {line}"

    reply = _spoken(npc_name, str(payload.get("reply", "")).strip())
    if len(reply) > MAX_REPLY:
        reply = _whole_sentences(reply)
    if rumor is not None and used_ai and not rumors.keep_wording(rumor, reply):
        reply = rumor["story"]  # The AI mixed up the names.
    topics = [str(t)[:_MAX_TOPIC] for t in payload.get("topics", DEFAULT_TOPICS)][:6]
    if npc is not None and is_merchant(npc) and not any(map(requests.asks_to_trade, topics)):
        topics.insert(0, requests.TRADE_TOPIC)
    mem_note = str(payload.get("memory_note", "")).strip()[:120]
    disp_delta = max(-10, min(10, int(payload.get("disposition_delta", 0) or 0)))
    end_dialogue = bool(payload.get("end_dialogue", False))

    if mem_note and mem_note not in rec["memory"]:
        rec["memory"].append(mem_note)
        if len(rec["memory"]) > 12:
            rec["memory"] = rec["memory"][-12:]
    if disp_delta:
        rec["disposition"] = max(-100, min(100, int(rec.get("disposition", 0)) + disp_delta))

    ops = payload.get("ops")
    if isinstance(ops, list) and ops:
        apply_gm_ops(state, ops[:5], rules, story=story)

    if npc is not None and may_offer and payload.get("wants_work") is True:
        quest = offer(state, npc, rules.define())
        if quest is not None:
            announce_new(state, quest)
        else:
            state.add_message(f"{npc_name} has no work for you after all.")
    action = wish.action if wish is not None else ""
    if friendly and used_ai and wish is None and rumor is None:
        # The AI may have understood a wish that the game did not.
        asked = str(payload.get("wish", ""))
        if asked == "trade" and npc is not None and is_merchant(npc):
            action = "trade"
        elif asked == "rumor":
            rumor, _, told = rumors.talk(state, npc_name, int(ref), rules.define())
            reply = _spoken(npc_name, told)
        elif asked == "directions" and (goal := str(payload.get("destination", "")).strip()):
            place, _ = directions.find(state, goal, rules.define(), but=int(ref))
            if place is not None:
                directions.mark(state, place, npc_name, int(ref))
    append_event(
        state,
        "talk",
        f"Spoke with {npc_name}: {cleaned[:100]}",
        actors=[f"e:{state.player_id}", npc_id],
        weight=0.40,
        tags=["dialogue", "ai" if used_ai else "offline"],
    )
    return DialogueResponse(
        npc_id=npc_id,
        npc_name=npc_name,
        reply=reply,
        topics=topics,
        memory_note=mem_note,
        disposition_delta=disp_delta,
        end_dialogue=end_dialogue,
        used_ai=used_ai,
        notes=news(state, before),
        action=action,
    )
