"""What the GM says when hunger, thirst or tiredness gets worse: a joke first, an alarm later."""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from udom.engine.items import drink_value, food_value
from udom.engine.needs import (
    HARM_EVERY,
    NEEDS,
    levels,
    sips,
    threats,
    tier,
    water_beside,
    where_to_refill,
)

if TYPE_CHECKING:
    from udom.engine.game import GameState

# Turns until the GM says it again while nothing gets better, by tier. A joke is told once.
_AGAIN = {2: 40, 3: 15}

_JOKES: dict[str, tuple[str, ...]] = {
    "food": (
        "Your stomach has just growled so loudly that I rolled to see if it is hostile.",
        "Your belly files a formal complaint. It is written in growls, and it is long.",
        "That was no monster. That was lunch, asking where it is.",
        "Your stomach suggests a short break from heroism, with a side dish.",
    ),
    "water": (
        "Your tongue has the charm of an old doormat.",
        "You smack your lips. Somewhere, a cactus nods in respect.",
        "Your throat is so dry that your battle cry would come out as dust.",
        "You try to spit heroically. Nothing happens.",
    ),
    "sleep": (
        "You yawn so widely that a bat considers moving in.",
        "Your eyelids have begun to negotiate without you.",
        "Another yawn. Even the shadows look better rested than you.",
        "You blink, and the blink takes its time.",
    ),
}
_SERIOUS: dict[str, tuple[str, ...]] = {
    "food": ("YOU ARE STARVING! Your hands shake, and your blows are weak.",),
    "water": ("YOU ARE DRYING OUT! Your throat burns, and your blows are weak.",),
    "sleep": (
        "This is no joke anymore: your eyes close by themselves, and your blows are weak.",
    ),
}
_DYING: dict[str, tuple[str, ...]] = {
    "food": ("YOU ARE DYING OF HUNGER!", "EAT NOW, OR THIS STORY ENDS HERE!"),
    "water": ("YOU ARE DYING OF THIRST!", "DRINK NOW, OR THIS STORY ENDS HERE!"),
    "sleep": ("You sleep on your feet. Any rat could finish you now.",),
}


@dataclass(frozen=True)
class Remark:
    """A line of the GM. An ``alarm`` is about life and death."""

    need: str
    words: str
    advice: str
    tier: int
    alarm: bool

    @property
    def text(self) -> str:
        """Return the whole line."""
        return f"{self.words} {self.advice}"


def _best(state: GameState, value: Any, amount: float) -> str:
    """Return the thing in the pack that fills a meter best without waste, or nothing."""
    pack = [state.entities.get(i) for i in state.player().inventory]
    found = [(value(e), e.name) for e in pack if e is not None and value(e) > 0]
    return min(found, key=lambda f: abs(f[0] - amount))[1] if found else ""


def advice(state: GameState, need: str, rules_def: dict[str, Any]) -> str:
    """Say what helps now, from what the hero has and knows."""
    hero = state.player()
    missing = 100 - levels(hero)[need]
    if need == "food":
        food = _best(state, food_value, missing)
        if food:
            return f"Press q and eat: {food}."
        return (
            "You carry no food. Beasts you slay and containers may have some, "
            "and merchants in towns sell it."
        )
    if need == "water":
        beside = water_beside(state, rules_def)
        if beside:
            return f"{beside} is right beside you: press j and drink."
        if sips(hero):
            return f"Press q and drink from your waterskin ({sips(hero)} left)."
        drink = _best(state, drink_value, missing)
        if drink:
            return f"Your waterskin is empty, but press q and you can drink: {drink}."
        return f"Your waterskin is empty. {where_to_refill(state, rules_def)}"
    near = threats(state)
    if near:
        return f"Get rid of the {near[0].name} first, then sleep with Z."
    return "Nothing hostile is in sight: press Z and sleep."


def _time_left(state: GameState, need: str, rules_def: dict[str, Any]) -> str:
    hero = state.player()
    now = levels(hero)
    if now[need] > 0:
        lasts = next(n.lasts for n in NEEDS if n.id == need)
        return f"In about {max(1, round(now[need] / 100 * lasts))} turns it starts to kill you."
    life = float(hero.stats.get(str(rules_def.get("life_stat", "hp")), 1.0))
    empty = sum(1 for n in NEEDS if n.death and now[n.id] <= 0)
    return f"You have about {max(1, round(life * HARM_EVERY / empty))} turns to live."


def need_remark(
    state: GameState, rules_def: dict[str, Any], *, alarms_only: bool = False
) -> Remark | None:
    """Return what the GM has to say about the worst need now, and remember that it was said.

    With ``alarms_only`` anything less waits for a calmer moment.
    """
    hero = state.player()
    if state.god_mode or not state.alive:
        return None
    raw = hero.state.get("gm_needs")
    said: dict[str, list[int]] = dict(raw) if isinstance(raw, dict) else {}
    now = levels(hero)
    due: list[tuple[bool, int, float, str]] = []
    for need in NEEDS:
        worst = tier(now[need.id])
        before, turn = said.get(need.id, [0, 0])
        if worst < before:  # It got better, so the next time counts anew.
            said[need.id] = [worst, turn]
        again = worst in _AGAIN and state.turn - turn >= _AGAIN[worst]
        alarm = bool(need.death) and worst >= 2
        if (worst > before or (worst == before and again)) and (alarm or not alarms_only):
            due.append((alarm, worst, -now[need.id], need.id))
    remark = None
    if due:
        alarm, worst, _, name = max(due)
        words = random.choice(({1: _JOKES, 2: _SERIOUS, 3: _DYING}[worst])[name])
        if alarm:
            words = f"{words} {_time_left(state, name, rules_def)}"
        remark = Remark(name, words, advice(state, name, rules_def), worst, alarm)
        said[name] = [worst, state.turn]
    if said != raw:
        hero.state["gm_needs"] = said
    return remark
