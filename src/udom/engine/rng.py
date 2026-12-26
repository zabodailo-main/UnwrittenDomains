"""Seeded pure-Python RNG (SplitMix64) with named deterministic substreams."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from typing import Any, TypeVar

T = TypeVar("T")

_MASK64 = (1 << 64) - 1


def _splitmix64(state: int) -> tuple[int, int]:
    """Advance a 64-bit SplitMix64 state and return ``(next_state, output)``."""
    next_state = (state + 0x9E3779B97F4A7C15) & _MASK64
    z = next_state
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & _MASK64
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & _MASK64
    return next_state, (z ^ (z >> 31)) & _MASK64


def derive_seed(base_seed: int, label: str) -> int:
    """Derive a deterministic 64-bit unsigned seed from a base seed and label."""
    digest = hashlib.sha256(f"{base_seed}:{label}".encode()).digest()
    return int.from_bytes(digest[:8], "big")


class Rng:
    """Deterministic, JSON-serializable pure-Python PRNG."""

    def __init__(self, seed: int) -> None:
        self._state = seed & _MASK64

    @property
    def state(self) -> int:
        """Current internal 64-bit state."""
        return self._state

    def next_u64(self) -> int:
        """Return the next unsigned 64-bit integer."""
        self._state, value = _splitmix64(self._state)
        return value

    def random(self) -> float:
        """Return a float in ``[0.0, 1.0)`` with 53 bits of precision."""
        return (self.next_u64() >> 11) * (1.0 / (1 << 53))

    def randrange(self, start: int, stop: int | None = None, step: int = 1) -> int:
        """Return a randomly selected element from ``range(start, stop, step)``."""
        if stop is None:
            if start <= 0:
                raise ValueError("empty range for randrange()")
            return self.next_u64() % start
        if step == 0:
            raise ValueError("zero step for randrange()")
        width = stop - start
        if step > 0:
            if width <= 0:
                raise ValueError("empty range for randrange()")
            count = (width + step - 1) // step
        else:
            if width >= 0:
                raise ValueError("empty range for randrange()")
            count = (width + step + 1) // step
        return start + (self.next_u64() % count) * step

    def randint(self, a: int, b: int) -> int:
        """Return an integer ``n`` such that ``a <= n <= b``."""
        if b < a:
            raise ValueError(f"empty range for randint({a}, {b})")
        return a + (self.next_u64() % (b - a + 1))

    def choice(self, seq: Sequence[T]) -> T:
        """Return a random element from a non-empty sequence."""
        if not seq:
            raise IndexError("Cannot choose from an empty sequence")
        return seq[self.randrange(len(seq))]

    def shuffle(self, items: list[T]) -> None:
        """Shuffle ``items`` in place using Fisher-Yates."""
        for i in range(len(items) - 1, 0, -1):
            j = self.randint(0, i)
            items[i], items[j] = items[j], items[i]

    def weighted_choice(self, items: Sequence[T], weights: Sequence[float]) -> T:
        """Pick an item proportionally to positive weights."""
        if len(items) != len(weights) or not items:
            raise ValueError("items and weights must be non-empty and the same length")
        total = sum(max(0.0, w) for w in weights)
        if total <= 0.0:
            raise ValueError("weights must sum to a positive value")
        pick = self.random() * total
        acc = 0.0
        last_positive = items[-1]
        for item, weight in zip(items, weights, strict=True):
            w = max(0.0, weight)
            if w > 0.0:
                last_positive = item
                acc += w
                if pick < acc:
                    return item
        return last_positive

    def roll(self, num: int, sides: int, bonus: int = 0) -> int:
        """Roll ``num`` dice of ``sides`` faces and add ``bonus``."""
        if num < 0 or sides <= 0:
            raise ValueError(f"invalid dice expression: {num}d{sides}")
        return sum(self.randint(1, sides) for _ in range(num)) + bonus

    def fork_seed(self, label: str = "") -> int:
        """Consume randomness and derive a fresh 64-bit seed."""
        return derive_seed(self.next_u64(), label)

    def to_dict(self) -> dict[str, int]:
        """Serialize RNG state to JSON-compatible dict."""
        return {"state": self._state}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Rng:
        """Restore RNG state from ``to_dict()`` output."""
        rng = cls(0)
        rng._state = int(data["state"]) & _MASK64
        return rng


class RngManager:
    """Manages named deterministic ``Rng`` substreams for a single run."""

    def __init__(self, seed: int) -> None:
        self.seed = seed & _MASK64
        self._streams: dict[str, Rng] = {}

    def stream(self, name: str) -> Rng:
        """Return (creating if needed) the named RNG substream."""
        rng = self._streams.get(name)
        if rng is None:
            rng = Rng(derive_seed(self.seed, name))
            self._streams[name] = rng
        return rng

    def to_dict(self) -> dict[str, Any]:
        """Serialize base seed and all active substream states."""
        return {
            "seed": self.seed,
            "streams": {name: rng.to_dict() for name, rng in sorted(self._streams.items())},
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RngManager:
        """Restore an ``RngManager`` from ``to_dict()`` output."""
        mgr = cls(int(data["seed"]))
        streams = data.get("streams", {})
        for name, state in streams.items():
            mgr._streams[str(name)] = Rng.from_dict(state)
        return mgr
