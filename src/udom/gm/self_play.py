"""The full autopilot: the GM model plays the hero toward a goal, one decision at a time.

The model only picks orders. ``gm/autopilot.py`` checks them and carries them out turn by turn.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from udom.ai.budget import BudgetManager
from udom.ai.ollama_backend import is_local_model
from udom.ai.prompts import render_prompt
from udom.ai.provider import AIProvider, AIRequest
from udom.engine.items import format_item_stats
from udom.engine.needs import NEEDS, SKIN_SIPS, sips, water_beside
from udom.engine.needs import levels as needs_levels
from udom.engine.needs import tier as need_tier
from udom.engine.skills import ability_cost, pending_points
from udom.gm import quests
from udom.gm.adjudicator import _call_provider
from udom.gm.autopilot import (
    fully_explored,
    nearby_merchants,
    nearest_water,
    order_context,
    without_question,
)
from udom.rules.client import RulesInterface
from udom.rules.content import stat_name

if TYPE_CHECKING:
    from udom.engine.game import GameState

GOAL_HELP = (
    "level 10 | level up | quest | quests | gold 500 | depth 3 | explore | surface | "
    "turns 300 | survive | or any goal in your own words"
)
_MAX_FAILED_CALLS = 2
_MAX_IDLE = 3  # Decisions in a row that change nothing at all, not even the turn.
_MAX_FRUITLESS = 12  # Decisions in a row that take turns and gain nothing.
_LOG_LINES = 15
_PAST_DECISIONS = 8
_MAX_PLACES = 8


@dataclass
class Goal:
    """What the hero plays for. ``number`` is a level, an amount, a depth or a last turn."""

    kind: str
    text: str
    number: int = 0
    level_id: str = ""
    quest_id: int | None = None
    done_before: int = 0


@dataclass
class Decision:
    """The GM's answer: what it thinks, the unchecked orders, and whether the goal is reached."""

    thought: str = ""
    steps: list[Any] = field(default_factory=list)
    goal_reached: bool = False
    error: str = ""


def _quests_done(state: GameState) -> int:
    return sum(q["status"] == "done" for q in state.quests)


def parse_goal(state: GameState, rules_def: dict[str, Any], text: str) -> Goal:
    """Turn the words after ``/autopilot go`` into a goal. Unknown words are for the GM to judge."""
    text = " ".join(text.split())
    low = text.lower().strip(" .!\"'")
    low = re.sub(r"^(?:until|to|reach|get|find|do|the|my|finish|complete)\s+", "", low)
    low = re.sub(r"^(?:to|the|my|reach)\s+", "", low)
    money = stat_name(rules_def, "gold")
    coin = rf"(?:gold|coins?|{re.escape(money.lower())})"
    if low in ("", "survive", "play", "on"):
        return Goal("survive", "survive and grow stronger")
    if low in ("level up", "next level", "level"):
        want = int(state.player().stats.get("level", 1)) + 1
        return Goal("level", f"reach level {want}", want)
    if m := re.fullmatch(r"(?:level|lvl)\s*(\d+)", low):
        return Goal("level", f"reach level {int(m[1])}", int(m[1]))
    if m := re.fullmatch(rf"{coin}\s*(\d+)|(\d+)\s*{coin}", low):
        want = int(m[1] or m[2])
        return Goal("gold", f"have {want} {money}", want)
    if m := re.fullmatch(r"(?:depth|floor)\s*(\d+)", low):
        return Goal("depth", f"reach floor {int(m[1])} of a dungeon", int(m[1]))
    if m := re.fullmatch(r"(?:turns?\s*(\d+)|(\d+)\s*turns?)", low):
        want = int(m[1] or m[2])
        return Goal("turns", f"survive {want} turns", state.turn + want)
    if low in ("explore", "explore floor", "explore this floor", "explore level", "floor"):
        name = state.current_level().name
        return Goal("explore", f"explore all of {name}", level_id=state.current_level_id)
    if low in ("surface", "outside", "climb to surface", "leave the dungeon"):
        return Goal("surface", "get out of the dungeon")
    if low in ("quests", "all quests"):
        return Goal("quests", "finish all open quests")
    if low in ("quest", "current quest", "a quest"):
        quest = quests.current_quest(state)
        if quest is None:
            words = "find a quest and finish it"
            return Goal("quest", words, done_before=_quests_done(state))
        quests.choose(state, quest)  # New quests must not lead the hero away from it.
        return Goal("quest", f"finish the quest: {quests.goal(quest)}", quest_id=quest["id"])
    return Goal("free", text)


def closing_words(state: GameState, rules_def: dict[str, Any], goal: Goal) -> str:
    """Return why the goal is over, reached or lost, or an empty string while it is open."""
    reached = f"Goal reached: {goal.text}."
    stats = state.player().stats
    level = state.current_level()
    if goal.kind == "level":
        return reached if int(stats.get("level", 1)) >= goal.number else ""
    if goal.kind == "gold":
        return reached if int(stats.get("gold", 0)) >= goal.number else ""
    if goal.kind == "depth":
        return reached if level.kind == "dungeon" and level.depth >= goal.number else ""
    if goal.kind == "turns":
        return reached if state.turn >= goal.number else ""
    if goal.kind == "surface":
        return reached if level.kind != "dungeon" else ""
    if goal.kind == "explore":
        here = level.id == goal.level_id
        return reached if here and fully_explored(state, rules_def) else ""
    if goal.kind == "quests":
        return "" if quests.open_quests(state) else reached
    if goal.kind == "quest" and goal.quest_id is None:
        return reached if _quests_done(state) > goal.done_before else ""
    if goal.kind == "quest":
        quests.open_quests(state)  # This closes a quest that can't be finished any more.
        status = next((q["status"] for q in state.quests if q["id"] == goal.quest_id), "gone")
        if status in ("done", "reached"):
            return reached
        return "" if status == "open" else f"That quest can't be finished ({status})."
    return ""


def _life(state: GameState, rules_def: dict[str, Any]) -> tuple[str, int, int]:
    stat = str(rules_def.get("life_stat", "hp"))
    stats = state.player().stats
    life = int(stats.get(stat, 0))
    return stat_name(rules_def, stat), life, int(stats.get(f"{stat}_max", life))


def situation(state: GameState, rules: RulesInterface) -> str:
    """Describe the hero, his gear and his surroundings for the next decision."""
    rdef, hero, level = rules.define(), state.player(), state.current_level()
    name, life, top = _life(state, rdef)
    stats = hero.stats
    lines = [f"Turn {state.turn}. {name} {life}/{top} ({life * 100 // max(1, top)}%)."]
    if state.god_mode:
        lines.append("God Mode: no food, water or sleep is needed.")
    else:
        tiers = ("fine", "low", "critical", "empty")
        now = needs_levels(hero)
        meters = [f"{n.id} {now[n.id]:.0f} ({tiers[need_tier(now[n.id])]})" for n in NEEDS]
        lines.append(f"Needs, 100 is full: {', '.join(meters)}.")
        lines.append(f"Waterskin: {sips(hero)} of {SKIN_SIPS} drinks.")
    beside = water_beside(state, rdef)
    known = "right here" if beside else "seen" if nearest_water(state, rdef) else "none seen yet"
    lines.append(f"Water on this map: {known}.")

    xp_table, rank = rdef.get("xp_table", ()), int(stats.get("level", 1))
    xp = f"Level {rank}, {int(stats.get('xp', 0))} XP"
    xp += f" of {xp_table[rank]} for the next level" if rank < len(xp_table) else ", the highest"
    money = f"{stat_name(rdef, 'gold')} {int(stats.get('gold', 0))}"
    lines.append(f"{xp}. {money}.")
    stat_points, skill_points = pending_points(hero)
    if stat_points or skill_points:
        lines.append(f"Unspent points: {stat_points} for stats, {skill_points} for skills.")
    names = {s["id"]: str(s["name"]) for s in rdef.get("statuses", ())}
    if hero.statuses:
        lines.append(f"Effects: {', '.join(names.get(s, s) for s in hero.statuses)}.")
    where = f"Place: {level.name} ({level.kind.replace('_', ' ')}"
    where += f", floor {level.depth}" if level.kind == "dungeon" else ""
    lines.append(f"{where}), danger {level.danger}.")

    worn = set(hero.equipment.values())
    pack = (e for i in hero.inventory if (e := state.entities.get(i)) is not None)
    gear = {
        f"- {e.name}{' (worn)' if e.id in worn else ''}: "
        f"{format_item_stats(e, rules_def=rdef, include_slot=True)}": None
        for e in pack
    }
    lines += ["Pack in detail:", *gear] if gear else ["The pack is empty."]
    skills = [
        f"- {a.get('name', a['id'])}: target {a.get('targeting', 'self')}, "
        f"range {int(a.get('range', 0) or 0)}, costs {_cost(state, a)} "
        f"{a.get('cost', {}).get('stat', '')} of {_left(stats, a)}"
        for a in rdef.get("abilities", ())
        if a["id"] in hero.state.get("abilities", ())
    ]
    lines += ["Abilities in detail:", *skills] if skills else []
    for shop in nearby_merchants(state, rules):
        lines.append(f"{shop['name']} sells ({shop['steps']} steps away):")
        lines += [f"- {i['name']} for {i['price']}: {i['stats_text']}" for i in shop["stock"]]

    todo = quests.open_quests(state)
    current = quests.current_quest(state)
    for quest in todo:
        mark = " (current)" if quest is current else ""
        lines.append(f"Quest{mark}: {quests.goal(quest)}. Next: {quests.next_step(state, quest)}")
    if not todo:
        lines.append("No open quest.")
    places = []
    for place in quests.known_places(state, _MAX_PLACES):
        been = "" if place["entered"] else ", not entered yet"
        places.append(f"- {place['name']} ({place['kind']}{been}): {place['way']}")
    lines += ["Known places:", *places] if places else []
    lines.append(order_context(state, rules))
    events = [m for m in state.messages if m.importance != "content"]
    lines += ["Latest events:", *(f"- {m.text}" for m in events[-_LOG_LINES:])]
    return "\n".join(lines)


def _cost(state: GameState, ability: dict[str, Any]) -> int:
    hero = state.player()
    return int(ability_cost(ability, hero.state, equipment=hero.equipment, store=state.entities))


def _left(stats: dict[str, Any], ability: dict[str, Any]) -> int:
    return int(stats.get(str(ability.get("cost", {}).get("stat", "")), 0))


class SelfPlay:
    """One run of the full autopilot: its goal, what was decided, and when to give up."""

    def __init__(self, state: GameState, rules: RulesInterface, words: str) -> None:
        self.state, self.rules = state, rules
        self.goal = parse_goal(state, rules.define(), words)
        self.past: list[str] = []
        self.decisions = 0
        self._began = state.turn
        self._failed = self._idle = self._fruitless = 0
        self._was = self._gains()
        self._turn = state.turn

    def finished(self) -> str:
        return closing_words(self.state, self.rules.define(), self.goal)

    def request(self, model: str) -> AIRequest:
        local = is_local_model(model)
        return AIRequest(
            role="autopilot",
            kind="gm_order",
            schema_id="gm_self_play" if local else "gm_self_play_flat",
            prompt=render_prompt(
                "gm_self_play",
                goal=self.goal.text,
                past="\n".join(self.past[-_PAST_DECISIONS:]) or "(none, this is the first)",
                situation=situation(self.state, self.rules),
            ),
            model=model,
            max_latency_s=60.0,
        )

    def decide(
        self, provider: AIProvider, budget: BudgetManager | None, model: str
    ) -> dict[str, Any]:
        """Ask the model what to do next. The result holds a ``Decision``."""
        try:
            resp = _call_provider(provider, self.request(model))
        except Exception as exc:  # a failed call must not end the game
            return {"decision": Decision(error=str(exc) or type(exc).__name__)}
        if budget is not None:
            budget.record("autopilot", resp.usage)
            self.state.budget = budget.to_dict()
        data = resp.data
        if resp.error is not None or not isinstance(data, dict):
            return {"decision": Decision(error=str(resp.error or "no usable answer"))}
        steps = data.get("steps")
        return {
            "decision": Decision(
                thought=" ".join(str(data.get("thought") or "").split())[:300],
                steps=steps if isinstance(steps, list) else [],
                goal_reached=data.get("goal_reached") is True,
            )
        }

    def call_failed(self, error: str) -> str:
        """Count a failed call. Return why to stop, or an empty string to try again."""
        self._failed += 1
        if self._failed < _MAX_FAILED_CALLS:
            return ""
        return f"The GM model doesn't answer ({error[:120]})."

    def record(self, decision: Decision, outcome: str) -> str:
        """Remember how a decision turned out. Return why to stop, or an empty string."""
        self._failed = 0
        self.decisions += 1
        orders = "; ".join(_short(step) for step in decision.steps) or "nothing"
        self.past.append(f"- {orders} -> {without_question(outcome)[:240] or 'done'}")
        now, turn = self._gains(), self.state.turn
        gained = now != self._was
        self._fruitless = 0 if gained else self._fruitless + 1
        self._idle = 0 if gained or turn != self._turn else self._idle + 1
        self._was, self._turn = now, turn
        if self._idle >= _MAX_IDLE or self._fruitless >= _MAX_FRUITLESS:
            return "I'm getting nowhere."
        return ""

    def summary(self, reason: str) -> str:
        turns = self.state.turn - self._began
        return (
            f"Autopilot off. {reason} "
            f"[{turns} turn{'s' * (turns != 1)}, "
            f"{self.decisions} decision{'s' * (self.decisions != 1)}]"
        )

    def _gains(self) -> tuple[Any, ...]:
        """Return all that a useful decision changes, apart from the turn."""
        state, hero = self.state, self.state.player()
        level = state.current_level()
        _, life, _ = _life(state, self.rules.define())
        return (
            level.id,
            len(level.memory),
            life,
            int(hero.stats.get("xp", 0)),
            int(hero.stats.get("gold", 0)),
            tuple(hero.inventory),
            tuple(sorted(hero.equipment.items())),
            pending_points(hero),
            tuple((q["id"], q["status"]) for q in state.quests),
        )


def _short(step: Any) -> str:
    if not isinstance(step, dict):
        return str(step)[:60]
    rest = " ".join(str(v) for k, v in step.items() if k != "action")
    return f"{step.get('action', '?')} {rest}".strip()[:80]
