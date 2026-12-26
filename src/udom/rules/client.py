"""RulesClient protocol and trusted InProcessRules loader (stock ruleset only)."""

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any, Protocol

from udom.engine.entities import Entity, EntityStore
from udom.rules import api as udom_api
from udom.rules.api import VALUE_HOOKS, Ctx, Rng, Snapshot
from udom.rules.gate import check_ruleset_dir
from udom.rules.manifest import MANIFEST_NAME, verify_manifest
from udom.sandbox.bwrap import (
    BwrapConfig,
    BwrapLauncher,
    BwrapUnavailableError,
    is_bwrap_available,
)

STOCK_DIR = Path(__file__).resolve().parent / "stock"


def snapshot_entity(entity: Entity, store: EntityStore | None = None) -> Snapshot:
    """Create a read-only ``Snapshot`` view of ``entity`` for rule calls."""
    equipment: dict[str, dict[str, Any]] = {}
    inventory: list[dict[str, Any]] = []
    if store is not None:
        for slot, item_id in sorted(entity.equipment.items()):
            item = store.get(item_id)
            if item is not None:
                equipment[slot] = {
                    "id": item.id,
                    "name": item.name,
                    "template_id": item.template_id,
                    "tags": sorted(item.tags),
                    "stats": dict(item.stats),
                    "state": dict(item.state),
                }
        for item_id in entity.inventory:
            item = store.get(item_id)
            if item is not None:
                inventory.append(
                    {
                        "id": item.id,
                        "name": item.name,
                        "template_id": item.template_id,
                        "tags": sorted(item.tags),
                        "stats": dict(item.stats),
                        "state": dict(item.state),
                    }
                )
    return Snapshot(
        id=entity.id,
        kind=entity.kind,
        name=entity.name,
        template_id=entity.template_id,
        tags=tuple(sorted(entity.tags)),
        stats=dict(entity.stats),
        statuses={k: dict(v) for k, v in entity.statuses.items()},
        state=dict(entity.state),
        equipment=equipment,
        inventory=tuple(inventory),
        faction=entity.faction,
        ai=entity.ai,
        pos=entity.pos,
    )


def _ensure_udom_api_alias() -> None:
    """Expose ``udom.rules.api`` under the module name ``udom_api`` for in-process stock rules."""
    sys.modules.setdefault("udom_api", udom_api)


def _load_py_module(path: Path, unique_name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(unique_name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load module from {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[unique_name] = mod
    spec.loader.exec_module(mod)
    return mod


class RulesInterface(Protocol):
    """Unified interface implemented by ``InProcessRules`` and M2 ``RulesClient``."""

    def define(self) -> dict[str, Any]: ...
    def laws_metadata(self) -> list[dict[str, Any]]: ...
    def create_character(self, race_id: str, class_id: str, rng: Rng) -> dict[str, Any]: ...
    def derive(self, e: Snapshot) -> dict[str, Any]: ...
    def speed(self, e: Snapshot) -> int: ...
    def melee(self, ctx: Ctx) -> list[dict[str, Any]]: ...
    def ranged(self, ctx: Ctx) -> list[dict[str, Any]]: ...
    def ability(self, ctx: Ctx) -> list[dict[str, Any]]: ...
    def use_item(self, ctx: Ctx) -> list[dict[str, Any]]: ...
    def on_turn(self, ctx: Ctx) -> list[dict[str, Any]]: ...
    def on_kill(self, ctx: Ctx) -> list[dict[str, Any]]: ...
    def level_up(self, ctx: Ctx) -> list[dict[str, Any]]: ...
    def is_dead(self, e: Snapshot) -> bool: ...
    def skill_check(self, ctx: Ctx) -> dict[str, Any]: ...
    def terrain_enter(self, ctx: Ctx) -> list[dict[str, Any]]: ...
    def price(self, ctx: Ctx) -> int: ...


class InProcessRules:
    """In-process rules loader restricted to the trusted stock ruleset in M1.

    AI-generated rulesets MUST NEVER use this class (M2 enforces the bwrap sandbox).
    """

    def __init__(self, rules_dir: Path | None = None, *, _trusted_stock: bool = False) -> None:
        stock_dir = Path(__file__).resolve().parent / "stock"
        target = stock_dir if rules_dir is None else Path(rules_dir).resolve()
        if not _trusted_stock and target != stock_dir.resolve():
            raise PermissionError(
                "InProcessRules only permits the trusted stock ruleset; "
                "generated rules require the bwrap sandbox."
            )
        _ensure_udom_api_alias()
        self.rules_dir = target
        tag = f"_udom_inproc_{abs(hash(str(target)))}"
        self.core = _load_py_module(target / "core.py", f"{tag}.core")
        self.laws: list[tuple[dict[str, Any], ModuleType]] = []
        laws_dir = target / "laws"
        if laws_dir.is_dir():
            for law_file in sorted(laws_dir.glob("law_*.py")):
                mod = _load_py_module(law_file, f"{tag}.{law_file.stem}")
                meta = dict(getattr(mod, "LAW", {}))
                self.laws.append((meta, mod))
        self._define_cache: dict[str, Any] | None = None

    def define(self) -> dict[str, Any]:
        """Return cached static world definition from ``core.define()``."""
        if self._define_cache is None:
            self._define_cache = dict(self.core.define())
        return self._define_cache

    def laws_metadata(self) -> list[dict[str, Any]]:
        """Return metadata dicts for all loaded laws ordered by ID."""
        return [dict(meta) for meta, _ in sorted(self.laws, key=lambda x: str(x[0].get("id", "")))]

    def _run_hooks(self, hook_name: str, ctx_or_snap: Any, result: Any) -> Any:
        active: list[tuple[int, str, Any]] = []
        for meta, mod in self.laws:
            hooks = meta.get("hooks", {})
            if hook_name not in hooks:
                continue
            fn = getattr(mod, hook_name, None)
            if callable(fn):
                active.append((int(hooks[hook_name]), str(meta.get("id", "")), fn))
        active.sort(key=lambda item: (item[0], item[1]))
        current = result
        for _, _, fn in active:
            nxt = fn(ctx_or_snap, current)
            if hook_name in VALUE_HOOKS or nxt is not None:
                current = nxt
        return current

    def create_character(self, race_id: str, class_id: str, rng: Rng) -> dict[str, Any]:
        return dict(self.core.create_character(race_id, class_id, rng))

    def derive(self, e: Snapshot) -> dict[str, Any]:
        base = dict(self.core.derive(e))
        return dict(self._run_hooks("derive", e, base))

    def speed(self, e: Snapshot) -> int:
        base = int(self.core.speed(e))
        return int(self._run_hooks("speed", e, base))

    def melee(self, ctx: Ctx) -> list[dict[str, Any]]:
        base = list(self.core.melee(ctx))
        return list(self._run_hooks("melee", ctx, base))

    def ranged(self, ctx: Ctx) -> list[dict[str, Any]]:
        base = list(self.core.ranged(ctx))
        return list(self._run_hooks("ranged", ctx, base))

    def ability(self, ctx: Ctx) -> list[dict[str, Any]]:
        base = list(self.core.ability(ctx))
        return list(self._run_hooks("ability", ctx, base))

    def use_item(self, ctx: Ctx) -> list[dict[str, Any]]:
        base = list(self.core.use_item(ctx))
        return list(self._run_hooks("use_item", ctx, base))

    def on_turn(self, ctx: Ctx) -> list[dict[str, Any]]:
        base = list(self.core.on_turn(ctx))
        return list(self._run_hooks("on_turn", ctx, base))

    def on_kill(self, ctx: Ctx) -> list[dict[str, Any]]:
        base = list(self.core.on_kill(ctx))
        return list(self._run_hooks("on_kill", ctx, base))

    def level_up(self, ctx: Ctx) -> list[dict[str, Any]]:
        base = list(self.core.level_up(ctx))
        return list(self._run_hooks("level_up", ctx, base))

    def is_dead(self, e: Snapshot) -> bool:
        return bool(self.core.is_dead(e))

    def skill_check(self, ctx: Ctx) -> dict[str, Any]:
        base = dict(self.core.skill_check(ctx))
        return dict(self._run_hooks("skill_check", ctx, base))

    def terrain_enter(self, ctx: Ctx) -> list[dict[str, Any]]:
        base = list(self.core.terrain_enter(ctx))
        return list(self._run_hooks("terrain_enter", ctx, base))

    def price(self, ctx: Ctx) -> int:
        base = int(self.core.price(ctx))
        return int(self._run_hooks("price", ctx, base))


def _rng_seed(rng: Rng) -> int:
    return int(rng.randrange(1, 1 << 62))


class RulesClient:
    """Sandboxed ``RulesInterface`` backed by a persistent ``bwrap`` worker."""

    def __init__(
        self,
        rules_dir: Path,
        *,
        config: BwrapConfig | None = None,
        skip_gate: bool = False,
        require_manifest: bool = False,
    ) -> None:
        self.rules_dir = Path(rules_dir).resolve()
        if require_manifest or (self.rules_dir / MANIFEST_NAME).is_file():
            mres = verify_manifest(self.rules_dir)
            if not mres.ok:
                details = "; ".join(mres.errors[:5])
                raise PermissionError(f"Ruleset manifest verification failed: {details}")
        if not skip_gate:
            gate = check_ruleset_dir(self.rules_dir)
            if not gate.ok:
                details = "; ".join(v.format() for v in gate.violations[:5])
                raise PermissionError(f"Ruleset rejected by AST gate: {details}")
        self._launcher = BwrapLauncher(self.rules_dir, config=config)
        self._define_cache: dict[str, Any] | None = None
        self._laws_cache: list[dict[str, Any]] | None = None

    def close(self) -> None:
        """Stop the sandbox worker and clean up temp runtime files."""
        self._launcher.close()

    def __enter__(self) -> RulesClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def define(self) -> dict[str, Any]:
        if self._define_cache is None:
            self._define_cache = dict(self._launcher.call("define"))
        return self._define_cache

    def laws_metadata(self) -> list[dict[str, Any]]:
        if self._laws_cache is None:
            self._laws_cache = [dict(m) for m in self._launcher.call("laws_metadata")]
        return self._laws_cache

    def speeds_batch(self, snapshots: list[Snapshot]) -> list[int]:
        """Compute speeds for multiple actors in a single sandbox round-trip."""
        if not snapshots:
            return []
        calls = [{"fn": "speed", "args": {"entity": s.to_dict()}, "seed": 0} for s in snapshots]
        raw = self._launcher.call("batch", {"calls": calls})
        return [int(v) for v in raw]

    def create_character(self, race_id: str, class_id: str, rng: Rng) -> dict[str, Any]:
        return dict(
            self._launcher.call(
                "create_character",
                {"race_id": race_id, "class_id": class_id},
                seed=_rng_seed(rng),
            )
        )

    def derive(self, e: Snapshot) -> dict[str, Any]:
        return dict(self._launcher.call("derive", {"entity": e.to_dict()}))

    def speed(self, e: Snapshot) -> int:
        return int(self._launcher.call("speed", {"entity": e.to_dict()}))

    def is_dead(self, e: Snapshot) -> bool:
        return bool(self._launcher.call("is_dead", {"entity": e.to_dict()}))

    def skill_check(self, ctx: Ctx) -> dict[str, Any]:
        return dict(
            self._launcher.call("skill_check", {"ctx": ctx.to_dict()}, seed=_rng_seed(ctx.rng))
        )

    def price(self, ctx: Ctx) -> int:
        return int(self._launcher.call("price", {"ctx": ctx.to_dict()}, seed=_rng_seed(ctx.rng)))

    def _call_ops(self, fn: str, ctx: Ctx) -> list[dict[str, Any]]:
        return list(self._launcher.call(fn, {"ctx": ctx.to_dict()}, seed=_rng_seed(ctx.rng)))

    def melee(self, ctx: Ctx) -> list[dict[str, Any]]:
        return self._call_ops("melee", ctx)

    def ranged(self, ctx: Ctx) -> list[dict[str, Any]]:
        return self._call_ops("ranged", ctx)

    def ability(self, ctx: Ctx) -> list[dict[str, Any]]:
        return self._call_ops("ability", ctx)

    def use_item(self, ctx: Ctx) -> list[dict[str, Any]]:
        return self._call_ops("use_item", ctx)

    def on_turn(self, ctx: Ctx) -> list[dict[str, Any]]:
        return self._call_ops("on_turn", ctx)

    def on_kill(self, ctx: Ctx) -> list[dict[str, Any]]:
        return self._call_ops("on_kill", ctx)

    def level_up(self, ctx: Ctx) -> list[dict[str, Any]]:
        return self._call_ops("level_up", ctx)

    def terrain_enter(self, ctx: Ctx) -> list[dict[str, Any]]:
        return self._call_ops("terrain_enter", ctx)


def load_rules(
    rules_dir: Path | None = None,
    *,
    is_stock: bool = False,
    probe_fn: Callable[[], tuple[bool, str]] | None = None,
    require_manifest: bool = False,
    config: BwrapConfig | None = None,
) -> tuple[RulesInterface, str | None]:
    """Load rules through ``bwrap`` when available, failing closed otherwise.

    Only the trusted bundled stock ruleset may fall back to ``InProcessRules`` when
    ``bwrap`` is unavailable, returning a visible warning message alongside it.
    """
    target = STOCK_DIR.resolve() if rules_dir is None else Path(rules_dir).resolve()
    probe = probe_fn or is_bwrap_available
    ok, reason = probe()
    if ok:
        return (
            RulesClient(target, config=config, require_manifest=require_manifest),
            None,
        )
    if is_stock and target == STOCK_DIR.resolve():
        warning = (
            f"WARNING: bwrap sandbox unavailable ({reason}); "
            "running trusted Old Law in-process. AI-generated rules are disabled."
        )
        return InProcessRules(), warning
    raise BwrapUnavailableError(
        f"Fail-closed: bwrap sandbox unavailable ({reason}); "
        "refusing to run untrusted ruleset in-process."
    )
