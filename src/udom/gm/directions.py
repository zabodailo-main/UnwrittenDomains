"""Directions: the way to a place or person the hero asked for, kept as a quest without a reward.

The game picks the nearest such place itself. The AI may only word the answer.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from typing import TYPE_CHECKING, Any, NamedTuple

from udom.engine.needs import water_tiles
from udom.engine.priests import is_priest
from udom.gm import quests
from udom.gods.pantheon import altar_god_for_pos, is_altar_shattered
from udom.gods.religion import short_god_name
from udom.rules.api import chebyshev

if TYPE_CHECKING:
    from udom.engine.game import GameState
    from udom.engine.level import Level

Goal = tuple[str, int, int]

_ASK_RE = re.compile(
    r"\bwhere(?:'s| is| are(?! you)|'re| can| could| might| do i| should i| would i)\b|\bnearest\b|"
    r"\bclosest\b|\bnearby\b|\baround here\b|\bway (?:to|up|down|out)\b|\bdirections?\b|"
    r"\bhow (?:far|(?:do|can|could|would) (?:i|we) (?:get|reach|find))\b|\bis there an?y?\b|"
    r"\b(?:take|lead|guide|bring|point|show|direct) (?:me|us)\b|\bmark\b|"
    r"\b(?:i am|i'm|we are|we're) (?:looking|searching) for\b|"
    r"\bi (?:need|want|have|would like) to (?:find|reach|get to|go to|visit)\b|"
    r"\bi need (?:an?|some|the)\b|\b(?:place|somewhere) to\b",
    re.IGNORECASE,
)
_KINDS: dict[str, re.Pattern[str]] = {
    kind: re.compile(rf"\b(?:{words})\b", re.IGNORECASE)
    for kind, words in {
        "altar": r"altars?|shrines?|temples?|(?:can i|place to|somewhere to) pray",
        "priest": r"priests?|priestess(?:es)?|clerics?",
        "trader": r"traders?|merchants?|shops?|stores?|markets?|vendors?",
        "water": r"water|springs?|rivers?|lakes?|(?:the|a|nearest|closest) well|"
        r"(?:can i|place to|somewhere to) drink",
        "up": r"way (?:up|out)|stairs up|exit",
        "down": r"way down|stairs down|(?:next|lower|deeper) (?:floor|level)",
        "stairs": r"stairs?|stairway|staircase",
        "town": r"towns?|city|cities|villages?|settlements?",
        "dungeon": r"dungeons?|caves?|caverns?|ruins?|crypts?",
    }.items()
}
_NEEDS = {
    "water": re.compile(r"\b(?:i'm|i am|so|very) (?:\w+ )?thirsty\b", re.IGNORECASE),
    "trader": re.compile(
        r"\b(?:i'm|i am|so|very) (?:\w+ )?(?:hungry|starving)\b|"
        r"\bwhere (?:can|do|could) i (?:buy|sell|trade|eat|(?:find|get) (?:some )?food)\b",
        re.IGNORECASE,
    ),
}
_HERE = 1  # So close to a place the hero has arrived.


class Place(NamedTuple):
    """Somewhere to go. ``who`` is the person to look for, who may move."""

    name: str
    goal: Goal
    inside: str = ""
    who: int | None = None


# --- What there is ------------------------------------------------------------------------


def _open_levels(state: GameState) -> Iterator[Level]:
    """Return the levels that people can know about: this one, the towns and the land outside."""
    for level in list(state.levels.values()):
        if level.id == state.current_level_id or level.kind in ("overworld_chunk", "town"):
            yield level


def _tiles(level: Level, terrain: Iterable[str]) -> Iterator[Goal]:
    wanted = set(terrain)
    for idx, tid in enumerate(level.terrain):
        if tid in wanted:
            yield level.id, idx % level.width, idx // level.width


def _altars(state: GameState, god_id: str = "") -> Iterator[Place]:
    for level in _open_levels(state):
        for goal in _tiles(level, ("altar",)):
            if is_altar_shattered(state.altar_overrides, *goal):
                continue
            god = altar_god_for_pos(state.pantheon, *goal, overrides=state.altar_overrides)
            if god_id and (god is None or god["id"] != god_id):
                continue
            name = re.sub(r"^The ", "the ", str(god["name"])) if god else ""
            yield Place(f"the altar of {name}" if name else "the altar", goal)


def _traders(state: GameState, but: int | None, *, priests: bool = False) -> Iterator[Place]:
    for level in _open_levels(state):
        for actor in state.entities.actors_on(level.id):
            if "merchant" not in actor.tags or is_priest(actor) != priests:
                continue
            if actor.id != but and actor.pos is not None:
                yield Place(actor.name, actor.pos, who=actor.id)


def _water(state: GameState, rules_def: dict[str, Any]) -> Iterator[Place]:
    names = water_tiles(rules_def)
    for level in _open_levels(state):
        for goal in _tiles(level, names):
            yield Place("the water", goal)


def _stairs(state: GameState, kinds: tuple[str, ...]) -> Iterator[Place]:
    level = state.current_level()
    if level.kind == "overworld_chunk":
        return
    for ex in level.exits:
        if ex.get("kind") in kinds:
            name = "the stairs down" if ex["kind"] == "down" else "the way out"
            if ex["kind"] == "up" and level.kind == "dungeon":
                name = "the stairs up"
            yield Place(name, (level.id, int(ex["pos"][0]), int(ex["pos"][1])))


def _entrances(state: GameState, kind: str) -> Iterator[Place]:
    around = quests.ways_in(state, (state.current_level_id, 0, 0))
    for level, ex, _ in quests._entrances(state, kind):
        inside = str(ex.get("to_level") or "")
        if inside not in around:  # Not the one where the hero is.
            goal = (level.id, int(ex["pos"][0]), int(ex["pos"][1]))
            yield Place(quests._place_name(ex) or f"the {kind}", goal, inside)


def _of_kind(
    state: GameState, kind: str, rules_def: dict[str, Any], but: int | None
) -> list[Place]:
    if kind == "altar":
        return list(_altars(state))
    if kind in ("trader", "priest"):
        return list(_traders(state, but, priests=kind == "priest"))
    if kind == "water":
        return list(_water(state, rules_def))
    if kind in ("town", "dungeon"):
        return list(_entrances(state, kind))
    ways = {"up": ("up", "leave"), "down": ("down",), "stairs": ("down", "up", "leave")}
    return list(_stairs(state, ways[kind]))


def _nearest(state: GameState, places: Iterable[Place]) -> Place | None:
    hero, outside = state.player().pos, quests._hero_spot(state)
    spots: dict[str, Any] = {}

    def _far(place: Place) -> tuple[bool, int]:
        level_id, x, y = place.goal
        if hero is not None and level_id == hero[0]:
            return False, chebyshev(hero[1:], (x, y))
        level = state.levels[level_id]
        if level.kind == "overworld_chunk" and level.chunk_coord is not None:
            cx, cy = level.chunk_coord
            spot = (cx * level.width + x, cy * level.height + y)
        else:
            if level_id not in spots:
                spots[level_id] = quests.world_spot(state, level_id)
            spot = spots[level_id]
        far = chebyshev(outside, spot) if outside is not None and spot is not None else 10**6
        return True, far

    return min(places, key=lambda p: (*_far(p), p.goal), default=None)


def _named(state: GameState, text: str, but: int | None) -> Place | None:
    """Return the place, person or god's altar whose name is in ``text``, the longest first."""
    low = text.lower()

    def _said(name: str) -> bool:
        name = name.lower().removeprefix("the ")
        return len(name) > 2 and re.search(rf"\b{re.escape(name)}\b", low) is not None

    found: list[tuple[int, Place]] = []
    for kind in ("town", "dungeon"):
        found += [(len(p.name), p) for p in _entrances(state, kind) if _said(p.name)]
    for level in _open_levels(state):
        for actor in state.entities.actors_on(level.id):
            if actor.id in (but, state.player_id) or actor.faction != "peaceful":
                continue
            if actor.pos is None or not {"npc", "merchant"} & actor.tags:
                continue
            for name in (actor.name, actor.name.split(" the ", 1)[0]):
                if _said(name):
                    found.append((len(name), Place(actor.name, actor.pos, who=actor.id)))
                    break
    for god in state.pantheon:
        for name in (str(god["name"]), short_god_name(god)):
            if _said(name):
                found += [(len(name), p) for p in _altars(state, str(god["id"]))]
                break
    if not found:
        return None
    longest = max(size for size, _ in found)
    return _nearest(state, [p for size, p in found if size == longest])


# --- What was asked -----------------------------------------------------------------------


def _wanted_kind(text: str) -> str:
    return next((kind for kind, words in _KINDS.items() if words.search(text)), "")


def _look(
    state: GameState, text: str, rules_def: dict[str, Any], but: int | None
) -> tuple[Place | None, str]:
    place = _named(state, text, but)
    kind = _wanted_kind(text)
    if place is not None or not kind:
        return place, kind
    return _nearest(state, _of_kind(state, kind, rules_def, but)), kind


def find(
    state: GameState, text: str, rules_def: dict[str, Any], *, but: int | None = None
) -> tuple[Place | None, str]:
    """Return the place that ``text`` names, and the kind of place. Either may be missing.

    ``but`` is the person who is asked, who doesn't send the hero to themselves.
    """
    place, kind = _look(state, text, rules_def, but)
    if place is None and kind and kind not in ("up", "down", "stairs"):
        quests.explore_around(state, rules_def)
        place, kind = _look(state, text, rules_def, but)
    return place, kind


def asked_for(
    state: GameState, text: str, rules_def: dict[str, Any], *, but: int | None = None
) -> tuple[Place | None, str] | None:
    """Return the place the hero asks the way to, or ``None`` if the line is about other things."""
    if _ASK_RE.search(text):
        place, kind = find(state, text, rules_def, but=but)
        if place is not None or kind:
            return place, kind
    for kind, words in _NEEDS.items():
        if words.search(text):
            return find(state, f"the nearest {kind}", rules_def, but=but)
    return None


def nearby(
    state: GameState, rules_def: dict[str, Any], *, but: int | None = None
) -> list[tuple[str, Place]]:
    """Return the nearest known place of each kind."""
    kinds = ("altar", "priest", "trader", "water", "town", "dungeon", "up", "down")
    found = ((k, _nearest(state, _of_kind(state, k, rules_def, but))) for k in kinds)
    return [(kind, place) for kind, place in found if place is not None]


# --- The quest ----------------------------------------------------------------------------


def way(state: GameState, goal: Goal) -> str:
    """Say where ``goal`` is from the hero's place."""
    hero = state.player().pos
    if hero is not None and goal[0] == hero[0]:
        return quests._way(hero[1:], goal[1:])
    level = state.levels.get(goal[0])
    far = quests._way(quests._hero_spot(state), quests.world_spot(state, goal[0], goal[1:]))
    if level is not None and level.kind != "overworld_chunk":
        return f"in {level.name.split(' (D')[0]}, {far}"
    return far


def is_here(state: GameState, goal: Goal, inside: str = "") -> bool:
    hero = state.player().pos
    if hero is None:
        return False
    return hero[0] == inside or (hero[0] == goal[0] and chebyshev(hero[1:], goal[1:]) <= _HERE)


def mark(state: GameState, place: Place, teller: str, teller_id: int) -> dict[str, Any] | None:
    """Make ``place`` the current quest. Returns ``None`` if the hero is there already."""
    if is_here(state, place.goal, place.inside):
        return None
    before = next((q for q in quests.open_quests(state) if q.get("chosen")), None)
    quest = next(
        (
            q
            for q in quests.open_quests(state)
            if quests.quest_kind(q) == "place"
            and q["who"] == place.who
            and (place.who is not None or tuple(q["spot"]) == place.goal)
        ),
        None,
    )
    if quest is None:
        quest = {
            "id": len(state.quests) + 1,
            "kind": "place",
            "status": "open",
            "from": teller,
            "from_id": teller_id,
            "name": place.name,
            "spot": list(place.goal),
            "inside": place.inside,
            "who": place.who,
        }
        if before is not None:
            quest["before"] = before["id"]
        quests.add(state, quest)
    quests.choose(state, quest)
    state.add_message(f"Quest: {goal(quest)}. {next_step(state, quest)}", "important")
    return quest


def check(state: GameState, quest: dict[str, Any]) -> tuple[bool, str]:
    """Tell whether there is still somebody to go to."""
    who = state.entities.get(int(quest["who"])) if quest["who"] is not None else None
    if quest["who"] is None or (who is not None and who.pos is not None):
        return True, ""
    return False, f"Quest failed: {quest['name']} is gone."


def goal(quest: dict[str, Any]) -> str:
    return f"go to {quest['name']}"


def goal_tile(state: GameState, quest: dict[str, Any]) -> Goal | None:
    if quest["who"] is not None:
        who = state.entities.get(int(quest["who"]))
        return who.pos if who is not None else None
    level_id, x, y = quest["spot"]
    return str(level_id), int(x), int(y)


def next_step(state: GameState, quest: dict[str, Any]) -> str:
    spot = goal_tile(state, quest)
    where = way(state, spot) if spot is not None else "far from here"
    return f"{quest['name'][:1].upper()}{quest['name'][1:]} is {where}."


def settle(state: GameState) -> None:
    """Close the places the hero has reached, and follow what was followed before."""
    for quest in state.quests:
        if quest["status"] != "open" or quests.quest_kind(quest) != "place":
            continue
        spot = goal_tile(state, quest)
        if spot is None or not is_here(state, spot, quest["inside"]):
            continue
        quest["status"] = "reached"
        state.add_message(f"You have reached {quest['name']}.", "important")
        if quest.pop("chosen", None):
            before = next((q for q in state.quests if q["id"] == quest.get("before")), None)
            if before is not None and before["status"] == "open":
                quests.choose(state, before)

