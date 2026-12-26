"""Engine-tracked piety counters, likes/dislikes evaluation, sacrifices, and cooldowns."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from udom.story.chronicle import append_event

if TYPE_CHECKING:
    from udom.engine.game import GameState


class PietyTracker:
    """Tracks per-god piety within ``define()['piety']`` bounds and prayer cooldowns."""

    def __init__(self, rules_def: dict[str, Any] | None = None) -> None:
        cfg = (rules_def or {}).get("piety", {})
        self.min_piety = int(cfg.get("min", -100))
        self.max_piety = int(cfg.get("max", 100))
        self.default_cooldown = int(cfg.get("prayer_cooldown_turns", 50))
        self.last_prayer_turn: dict[str, int] = {}

    def clamp(self, value: int) -> int:
        return max(self.min_piety, min(self.max_piety, int(value)))

    def adjust(self, state: GameState, god_id: str, delta: int) -> int:
        new_val = self.clamp(int(state.piety.get(god_id, 0)) + int(delta))
        state.piety[god_id] = new_val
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

    def observe_chronicle_tags(
        self, state: GameState, tags: list[str] | set[str]
    ) -> dict[str, int]:
        """Adjust piety for every god whose ``likes`` or ``dislikes`` match ``tags``."""
        tag_set = {str(t).lower() for t in tags}
        changes: dict[str, int] = {}
        for god in state.pantheon:
            gid = str(god.get("id", ""))
            if not gid:
                continue
            likes = {str(t).lower() for t in god.get("likes", ())}
            dislikes = {str(t).lower() for t in god.get("dislikes", ())}
            delta = 0
            if tag_set & likes:
                delta += 3
            if tag_set & dislikes:
                delta -= 4
            if delta:
                self.adjust(state, gid, delta)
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
        gain = max(3, min(25, base_val // 4))
        self.adjust(state, god_id, gain)
        msg = f"You offer {item.name} upon the altar (+{gain} piety)."
        state.add_message(msg)
        append_event(
            state,
            "gift",
            f"Sacrificed {item.name} to {god_id}.",
            actors=[f"e:{player.id}", f"god:{god_id}"],
            weight=0.45,
            tags=["sacrifice", "altar", god_id],
        )
        return True, gain, msg
