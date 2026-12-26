"""Starting law: The Law of Blessed Vigor."""

from __future__ import annotations

from udom_api import Snapshot

LAW = {
    "id": "blessed_vigor",
    "title": "The Law of Blessed Vigor",
    "text": "The favored walk lightly beneath the sky.",
    "mechanics": "Blessed actors move 10 speed faster.",
    "god": None,
    "great": False,
    "hooks": {"speed": 50},
}


def speed(e: Snapshot, value: int) -> int:
    if e.has_status("blessed"):
        return min(220, int(value) + 10)
    return int(value)
