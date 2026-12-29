"""NPC dialogue handler with StoryState memory, topic menu, and offline fallback."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from udom.ai.budget import BudgetManager
from udom.ai.prompts import render_prompt
from udom.ai.provider import AIProvider, AIRequest
from udom.gm.adjudicator import _call_provider, apply_gm_ops
from udom.gm.context import pack_gm_context
from udom.gm.quests import announce_new, offer, quest_talk
from udom.rules.client import RulesInterface
from udom.story.chronicle import append_event
from udom.story.state import StoryState

if TYPE_CHECKING:
    from udom.engine.game import GameState

DEFAULT_TOPICS: tuple[str, ...] = ("rumors", "world laws", "nearby dangers", "farewell")
MAX_REPLY = 600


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


def _whole_sentences(text: str) -> str:
    """Shorten ``text`` to ``MAX_REPLY`` after a sentence, or after a word if it has none."""
    cut = text[:MAX_REPLY]
    ends = [m.end() for m in re.finditer(r"[.!?][\"'”’]*(?=\s)", cut)]
    return cut[: ends[-1]] if ends else cut[: MAX_REPLY - 3].rsplit(" ", 1)[0] + "..."


def get_npc_record(story: StoryState | None, npc_id: str, npc_name: str) -> dict[str, Any]:
    """Fetch or initialize an NPC record in ``story.npcs``."""
    if story is None:
        return {"id": npc_id, "name": npc_name, "persona": "A watchful local.", "memory": []}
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
    if low in ("farewell", "bye", "leave", "quit"):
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
            f"{npc_name} lowers their voice. 'Something stirs in the depths to the east. "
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
) -> DialogueResponse:
    """Execute one turn of dialogue with an NPC, recording memory and chronicle event."""
    rec = get_npc_record(story, npc_id, npc_name)
    memories: list[str] = [str(m) for m in rec.get("memory", ())]
    cleaned = player_input.strip() or "rumors"
    payload: dict[str, Any] | None = None
    used_ai = False
    ref = npc_id.removeprefix("e:")
    npc = state.entities.get(int(ref)) if ref.isdigit() else None
    facts, line, may_offer = ("You have no work for the hero.", "", False)
    if npc is not None and npc.faction == "peaceful":
        facts, line, may_offer = quest_talk(state, npc, cleaned, rules)

    can_call_ai = (
        provider is not None
        and not state.offline_mode
        and (budget is None or budget.can_spend("gm"))
    )
    if can_call_ai and provider is not None:
        ctx = pack_gm_context(state, rules, radius=3, story=story, chronicle_limit=5)
        prompt = render_prompt(
            "dialogue_turn",
            npc_persona=str(rec.get("persona", npc_name)),
            memories="\n".join(f"- {m}" for m in memories[-6:]) or "(none yet)",
            player_input=cleaned,
            quest=facts,
            context=json.dumps(ctx, sort_keys=True),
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

    reply = str(payload.get("reply", "")).strip()
    if len(reply) > MAX_REPLY:
        reply = _whole_sentences(reply)
    topics = [str(t)[:40] for t in payload.get("topics", DEFAULT_TOPICS)][:6]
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

    state.add_message(reply)
    if npc is not None and may_offer and payload.get("wants_work") is True:
        quest = offer(state, npc, rules.define())
        if quest is not None:
            announce_new(state, quest)
        else:
            state.add_message(f"{npc_name} has no work for you after all.")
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
    )
