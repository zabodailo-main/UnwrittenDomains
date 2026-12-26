"""Per-role AI call budget manager and 'divine attention' meter."""

from __future__ import annotations

from typing import Any

from udom.config import ROLE_DEFAULTS


class BudgetManager:
    """Tracks per-role call caps, usage counts, token totals, and offline state."""

    def __init__(
        self,
        caps: dict[str, int] | None = None,
        *,
        offline: bool = False,
    ) -> None:
        self.caps: dict[str, int] = (
            {k: int(v) for k, v in caps.items()}
            if caps is not None
            else {role: int(cfg["cap"]) for role, cfg in ROLE_DEFAULTS.items()}
        )
        self.used: dict[str, int] = {role: 0 for role in self.caps}
        self.tokens: dict[str, int] = {role: 0 for role in self.caps}
        self.offline = offline

    def remaining(self, role: str) -> int:
        if self.offline:
            return 0
        return max(0, int(self.caps.get(role, 0)) - int(self.used.get(role, 0)))

    def can_spend(self, role: str, count: int = 1) -> bool:
        return not self.offline and self.remaining(role) >= count

    def record(self, role: str, usage: dict[str, Any] | None = None, count: int = 1) -> None:
        self.used[role] = int(self.used.get(role, 0)) + count
        if usage and isinstance(usage, dict):
            tot = int(usage.get("total_tokens", 0) or 0)
            self.tokens[role] = int(self.tokens.get(role, 0)) + max(0, tot)

    def divine_attention_ratio(self) -> float:
        """Return overall fraction of remaining call budget in ``[0.0, 1.0]``."""
        if self.offline:
            return 0.0
        total_cap = sum(max(0, v) for v in self.caps.values())
        if total_cap <= 0:
            return 0.0
        total_rem = sum(self.remaining(role) for role in self.caps)
        return max(0.0, min(1.0, total_rem / total_cap))

    def divine_attention_bar(self, width: int = 6) -> str:
        """Render a compact ASCII/block meter for the HUD status line."""
        if self.offline:
            return "Old Law"
        ratio = self.divine_attention_ratio()
        filled = max(0, min(width, round(ratio * width)))
        return f"Div:[{'#' * filled}{'-' * (width - filled)}]"

    def to_dict(self) -> dict[str, Any]:
        return {
            "caps": dict(sorted(self.caps.items())),
            "used": dict(sorted(self.used.items())),
            "tokens": dict(sorted(self.tokens.items())),
            "offline": self.offline,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> BudgetManager:
        if not data:
            return cls()
        mgr = cls(
            caps={str(k): int(v) for k, v in data.get("caps", {}).items()} or None,
            offline=bool(data.get("offline", False)),
        )
        for k, v in data.get("used", {}).items():
            mgr.used[str(k)] = int(v)
        for k, v in data.get("tokens", {}).items():
            mgr.tokens[str(k)] = int(v)
        return mgr
