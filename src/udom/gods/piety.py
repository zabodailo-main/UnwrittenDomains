"""Engine-tracked piety counters, likes/dislikes evaluation, sacrifices, and cooldowns."""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from udom.gods.pantheon import get_god
from udom.gods.religion import (
    offering_affinity,
    piety_tier,
    short_god_name,
    sync_player_divine_state,
)
from udom.story.chronicle import append_event

if TYPE_CHECKING:
    from udom.engine.game import GameState


# Deeds the engine records as chronicle types or tags, so it can judge them itself. Any other like
# or dislike is judged by the GM when the player attempts a free-text action.
DEEDS: dict[str, str] = {
    "kill": "killing",
    "beast": "slaying beasts",
    "person": "slaying people",
    "machine": "destroying machines",
    "undead": "destroying the undead",
    "near_death": "surviving near death",
    "discovery": "finding new places",
    "talk": "talking with people",
    "gm_action": "improvised actions",
    "pray": "answered prayers",
    "law_change": "changing the world's laws",
    "level_up": "growing stronger",
}
# Other names for the same deeds, used by stock monsters, stock gods and existing saves.
_ALIASES = {
    "discover": "discovery",
    "combat": "kill",
    "survival": "near_death",
    "humanoid": "person",
    "construct": "machine",
}
REACTION_COOLDOWN_TURNS = 20
LIKED, DISLIKED = 3, -4
PRAYER_RIVAL_LOSS = 4


def _deed(tag: Any) -> str:
    tag = str(tag).lower()
    return _ALIASES.get(tag, tag)


def _deeds(tags: Iterable[Any]) -> set[str]:
    return {_deed(t) for t in tags}


def is_engine_deed(tag: Any) -> bool:
    """Whether the engine notices this deed by itself, so the GM must not judge it too."""
    return _deed(tag) in DEEDS


def deed_label(tag: Any) -> str:
    """Return the player-facing text of a like or dislike."""
    return DEEDS.get(_deed(tag)) or str(tag).replace("_", " ")


class PietyTracker:
    """Tracks per-god piety within ``define()['piety']`` bounds and prayer cooldowns."""

    def __init__(self, rules_def: dict[str, Any] | None = None) -> None:
        cfg = (rules_def or {}).get("piety", {})
        self.min_piety = int(cfg.get("min", -100))
        self.max_piety = int(cfg.get("max", 100))
        self.default_cooldown = int(cfg.get("prayer_cooldown_turns", 50))
        self.last_prayer_turn: dict[str, int] = {}
        self._last_reaction: dict[str, int] = {}
        self._seen_events = 0

    def clamp(self, value: int) -> int:
        return max(self.min_piety, min(self.max_piety, int(value)))

    def adjust(self, state: GameState, god_id: str, delta: int) -> int:
        new_val = self.clamp(int(state.piety.get(god_id, 0)) + int(delta))
        state.piety[god_id] = new_val
        sync_player_divine_state(state)
        return new_val

    def cooldown_remaining(self, god_id: str, current_turn: int) -> int:
        last = self.last_prayer_turn.get(god_id)
        if last is None:
            return 0
        rem = self.default_cooldown - (int(current_turn) - last)
        return max(0, rem)

    def can_pray(
        self,
        state: GameState,
        god_id: str,
        *,
        min_piety: int = 0,
    ) -> tuple[bool, str]:
        rem = self.cooldown_remaining(god_id, state.turn)
        if rem > 0:
            return False, f"The altar is still cooling ({rem} turns remain)."
        cur = int(state.piety.get(god_id, 0))
        if cur < min_piety:
            return False, f"You lack the favor required ({cur}/{min_piety})."
        return True, ""

    def mark_prayed(self, god_id: str, current_turn: int, *, halved: bool = False) -> None:
        if halved:
            # Backdate by half cooldown so remaining cooldown is roughly halved.
            self.last_prayer_turn[god_id] = int(current_turn) - (self.default_cooldown // 2)
        else:
            self.last_prayer_turn[god_id] = int(current_turn)

    def skip_past_events(self, state: GameState) -> None:
        """Ignore everything already in the chronicle, such as events of a loaded save."""
        self._seen_events = len(state.chronicle)

    def observe_new_events(self, state: GameState) -> None:
        """Let the gods judge the player's deeds since the last call, and tell the player."""
        events = state.chronicle[self._seen_events :]
        self._seen_events = len(state.chronicle)
        player = f"e:{state.player_id}"
        for ev in events:
            kind = str(ev.get("type", ""))
            # GM-written events name no actor, and a law only changes through the player's prayer.
            if kind != "law_change" and list(ev.get("actors", ()))[:1] != [player]:
                continue
            tags = {t for t in (kind, *ev.get("tags", ())) if is_engine_deed(t)}
            changes = self.observe_chronicle_tags(state, tags, cooldown=REACTION_COOLDOWN_TURNS)
            for god_id, delta in changes.items():
                name = (get_god(state.pantheon, god_id) or {}).get("name", god_id)
                verb = "approves" if delta > 0 else "disapproves"
                state.add_message(f"{name} {verb} ({delta:+d} favor).")

    def observe_chronicle_tags(
        self, state: GameState, tags: list[str] | set[str], *, cooldown: int = 0
    ) -> dict[str, int]:
        """Adjust piety for every god whose ``likes`` or ``dislikes`` match ``tags``.

        A god that reacted less than ``cooldown`` turns ago stays silent.
        """
        tag_set = _deeds(tags)
        changes: dict[str, int] = {}
        for god in state.pantheon:
            gid = str(god.get("id", ""))
            if not gid:
                continue
            last = self._last_reaction.get(gid)
            if last is not None and state.turn - last < cooldown:
                continue
            likes = _deeds(god.get("likes", ()))
            dislikes = _deeds(god.get("dislikes", ()))
            delta = 0
            if tag_set & likes:
                delta += LIKED
            if tag_set & dislikes:
                delta += DISLIKED
            if delta:
                self.adjust(state, gid, delta)
                self._last_reaction[gid] = state.turn
                changes[gid] = delta
        return changes

    def sacrifice_item(
        self,
        state: GameState,
        god_id: str,
        item_id: int,
    ) -> tuple[bool, int, str]:
        """Sacrifice an inventory item at an altar for piety."""
        player = state.player()
        if item_id not in player.inventory:
            return False, 0, "You do not hold that item."
        item = state.entities.get(item_id)
        if item is None:
            return False, 0, "That item is no longer present."
        player.inventory.remove(item_id)
        for slot in [s for s, iid in player.equipment.items() if iid == item_id]:
            del player.equipment[slot]
        state.entities.remove(item_id)
        base_val = max(1, int(item.stats.get("value", 10) or 10))
        god = get_god(state.pantheon, god_id)
        gain, affinity_note = offering_affinity(item, god)
        before = int(state.piety.get(god_id, 0))
        after = self.adjust(state, god_id, gain)
        gname = short_god_name(god or god_id)
        msg = f"You offer {item.name} upon the altar (+{gain} piety)."
        state.add_message(msg)
        state.add_message(
            f"Offering {item.name} (val {base_val}, {affinity_note}) | "
            f"{gname}: {before:+d}->{after:+d} ({piety_tier(after).label})",
            importance="math",
        )
        append_event(
            state,
            "gift",
            f"Sacrificed {item.name} to {god_id}.",
            actors=[f"e:{player.id}", f"god:{god_id}"],
            weight=0.45,
            tags=["sacrifice", "altar", god_id],
        )
        return True, gain, msg
