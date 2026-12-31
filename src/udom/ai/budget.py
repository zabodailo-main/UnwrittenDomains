"""Per-role AI call budget manager and 'divine attention' meter."""

from __future__ import annotations

from typing import Any

from udom.config import RETIRED_ROLES, ROLE_DEFAULTS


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
        # Like agy's totals, these leave out cached input, which is counted on its own.
        self.tokens: dict[str, int] = {role: 0 for role in self.caps}
        self.cached_tokens: dict[str, int] = {role: 0 for role in self.caps}
        # Tokens of the model on this computer, which use up no quota.
        self.local_tokens: dict[str, int] = {}
        self.last_usage: dict[str, int] = {}
        self.offline = offline

    def remaining(self, role: str) -> int:
        if self.offline:
            return 0
        cap = int(self.caps.get(role, 0))
        if cap <= 0:
            return 0
        return max(0, cap - int(self.used.get(role, 0)))

    def can_spend(self, role: str, count: int = 1) -> bool:
        if self.offline:
            return False
        cap = int(self.caps.get(role, 0))
        if cap <= 0:
            return True  # Unlimited role budget.
        return self.remaining(role) >= count

    def record(self, role: str, usage: dict[str, Any] | None = None, count: int = 1) -> None:
        self.used[role] = int(self.used.get(role, 0)) + count
        if usage and isinstance(usage, dict):
            tot = max(0, int(usage.get("total_tokens", 0) or 0))
            self.tokens[role] = int(self.tokens.get(role, 0)) + tot
            raw_cached = usage.get("cache_read_tokens", usage.get("cached_tokens", 0))
            cached = max(0, int(raw_cached or 0))
            self.cached_tokens[role] = int(self.cached_tokens.get(role, 0)) + cached
            local = max(0, int(usage.get("local_tokens", 0) or 0))
            self.local_tokens[role] = int(self.local_tokens.get(role, 0)) + local
            detail: dict[str, int] = {}
            for key in (
                "input_tokens",
                "output_tokens",
                "thinking_tokens",
                "cache_read_tokens",
                "total_tokens",
            ):
                if key in usage:
                    detail[key] = max(0, int(usage.get(key, 0) or 0))
            if detail:
                self.last_usage = detail

    def total_tokens_all(self) -> int:
        """Return cumulative new (not cached) tokens consumed across all roles."""
        return sum(max(0, int(v)) for v in self.tokens.values())

    def total_cached_tokens_all(self) -> int:
        """Return cumulative cached input tokens consumed across all roles."""
        return sum(max(0, int(v)) for v in self.cached_tokens.values())

    def total_local_tokens_all(self) -> int:
        """Return cumulative tokens of local models across all roles."""
        return sum(self.local_tokens.values())

    def reset_counters(self, role: str | None = None) -> None:
        """Zero call and token counters for one ``role``, or all roles when ``None``."""
        if role is None:
            all_roles = set(self.caps) | set(self.used) | set(self.tokens) | set(self.cached_tokens)
            for rname in all_roles:
                self.used[rname] = 0
                self.tokens[rname] = 0
                self.cached_tokens[rname] = 0
            self.local_tokens = {}
            self.last_usage = {}
            return
        self.used[role] = 0
        self.tokens[role] = 0
        self.cached_tokens[role] = 0
        self.local_tokens.pop(role, None)

    def remaining_summary(self, role: str) -> str:
        """Compact ``rem/cap`` string for ``role`` (or ``used`` count if unlimited)."""
        cap = int(self.caps.get(role, 0))
        if cap <= 0:
            return f"{int(self.used.get(role, 0))} (unlimited)"
        return f"{self.remaining(role)}/{cap}"

    def divine_attention_ratio(self) -> float:
        """Return overall fraction of remaining call budget in ``[0.0, 1.0]``."""
        if self.offline:
            return 0.0
        capped_roles = [r for r, c in self.caps.items() if int(c) > 0]
        if not capped_roles:
            return 1.0
        total_cap = sum(int(self.caps[r]) for r in capped_roles)
        total_rem = sum(self.remaining(r) for r in capped_roles)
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
            "cached_tokens": dict(sorted(self.cached_tokens.items())),
            "local_tokens": dict(sorted(self.local_tokens.items())),
            "last_usage": dict(sorted(self.last_usage.items())),
            "offline": self.offline,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> BudgetManager:
        if not data:
            return cls()
        caps = {str(k): int(v) for k, v in data.get("caps", {}).items()}
        if caps:
            for role, cfg in ROLE_DEFAULTS.items():
                caps.setdefault(role, int(cfg["cap"]))
        mgr = cls(
            caps={k: v for k, v in caps.items() if k not in RETIRED_ROLES} or None,
            offline=bool(data.get("offline", False)),
        )
        for k, v in data.get("used", {}).items():
            mgr.used[str(k)] = int(v)
        for k, v in data.get("tokens", {}).items():
            mgr.tokens[str(k)] = int(v)
        for k, v in data.get("cached_tokens", {}).items():
            mgr.cached_tokens[str(k)] = max(0, int(v))
        for k, v in data.get("local_tokens", {}).items():
            mgr.local_tokens[str(k)] = max(0, int(v))
        raw_last = data.get("last_usage", {})
        if isinstance(raw_last, dict):
            mgr.last_usage = {str(k): int(v) for k, v in raw_last.items()}
        return mgr
