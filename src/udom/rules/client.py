"""In-process rules loader combining trusted stock core with declarative JSON World Laws."""

from __future__ import annotations

import importlib.util
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType
from typing import Any, Protocol

from udom.engine.entities import Entity, EntityStore
from udom.engine.luck import TRICKS_KEY
from udom.rules import api as udom_api
from udom.rules.api import Ctx, Rng, Snapshot
from udom.rules.content import (
    apply_content,
    clean_extra_item,
    clean_extra_monster,
    load_content,
    write_content,
)
from udom.rules.laws import law_metadata, load_json_laws, run_law_hooks
from udom.rules.manifest import (
    MANIFEST_NAME,
    build_manifest,
    verify_manifest,
    write_manifest,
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
    """Expose ``udom.rules.api`` under the module name ``udom_api`` for trusted core rules."""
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
    """Unified interface for trusted core + declarative JSON World Laws."""

    def define(self) -> dict[str, Any]: ...
    def content_hands(self) -> dict[str, int]: ...
    def assign_hands(self, hands: dict[str, int]) -> None: ...
    def assign_tricks(self, tricks: list[dict[str, Any]]) -> None: ...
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


_STOCK_CORE_MODULE: ModuleType | None = None


def _get_stock_core() -> ModuleType:
    global _STOCK_CORE_MODULE
    if _STOCK_CORE_MODULE is None:
        _ensure_udom_api_alias()
        _STOCK_CORE_MODULE = _load_py_module(STOCK_DIR / "core.py", "_udom_trusted_stock_core")
    return _STOCK_CORE_MODULE


class InProcessRules:
    """Trusted bundled ``core.py`` paired with validated declarative JSON World Laws.

    Never imports or executes Python files from ``rules_dir``.
    """

    def __init__(
        self,
        rules_dir: Path | None = None,
        *,
        require_manifest: bool = False,
    ) -> None:
        target = STOCK_DIR.resolve() if rules_dir is None else Path(rules_dir).resolve()
        if rules_dir is not None and (require_manifest or (target / MANIFEST_NAME).is_file()):
            mres = verify_manifest(target)
            if not mres.ok:
                details = "; ".join(mres.errors[:5])
                raise PermissionError(f"Ruleset manifest verification failed: {details}")
        self.rules_dir = target
        self.core = _get_stock_core()
        self.laws: list[dict[str, Any]] = load_json_laws(target)
        self.content = load_content(target, self.core.define)
        self._hands: dict[str, int] = {}
        self._tricks: list[dict[str, Any]] = []
        self._define_cache: dict[str, Any] | None = None

    def close(self) -> None:
        """No-op for compatibility with context-managed callers."""

    def __enter__(self) -> InProcessRules:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def define(self) -> dict[str, Any]:
        """Return the cached stock definition, worded by this world's content pack if it has one."""
        if self._define_cache is None:
            rdef = apply_content(dict(self.core.define()), self.content)
            if self._hands:
                rdef["item_templates"] = [
                    {**t, "hands": self._hands[t["id"]]} if t["id"] in self._hands else t
                    for t in rdef["item_templates"]
                ]
            if self._tricks:
                rdef[TRICKS_KEY] = self._tricks
            self._define_cache = rdef
        return self._define_cache

    def content_hands(self) -> dict[str, int]:
        """Return the weapons whose hands this world's content pack decides."""
        items = self.content.get("items", {})
        return {i: look["hands"] for i, look in items.items() if "hands" in look}

    def assign_hands(self, hands: dict[str, int]) -> None:
        """Set how many hands weapons take in a world whose content pack doesn't say."""
        if hands != self._hands:
            self._hands = dict(hands)
            self._define_cache = None

    def assign_tricks(self, tricks: list[dict[str, Any]]) -> None:
        """Set the tricks that luck can play in this world."""
        if tricks != self._tricks:
            self._tricks = list(tricks)
            self._define_cache = None

    def add_extra_templates(
        self,
        items: Sequence[dict[str, Any]] = (),
        monsters: Sequence[dict[str, Any]] = (),
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Validate, append, and persist additive item/creature templates into this ruleset."""
        cur = self.define()
        item_ids = {str(t["id"]) for t in cur.get("item_templates", ())}
        item_names = {str(t.get("name", "")).lower() for t in cur.get("item_templates", ())}
        mon_ids = {str(t["id"]) for t in cur.get("monster_templates", ())}
        mon_names = {str(t.get("name", "")).lower() for t in cur.get("monster_templates", ())}

        added_items: list[dict[str, Any]] = []
        for raw in items:
            cleaned = clean_extra_item(raw, item_ids, item_names)
            if cleaned is not None:
                item_ids.add(cleaned["id"])
                item_names.add(cleaned["name"].lower())
                added_items.append(cleaned)

        added_monsters: list[dict[str, Any]] = []
        for raw in monsters:
            cleaned = clean_extra_monster(raw, mon_ids, mon_names)
            if cleaned is not None:
                mon_ids.add(cleaned["id"])
                mon_names.add(cleaned["name"].lower())
                added_monsters.append(cleaned)

        if not added_items and not added_monsters:
            return [], []

        if added_items:
            cur_extra_i = list(self.content.get("extra_items", ()))
            cur_extra_i.extend(added_items)
            self.content["extra_items"] = cur_extra_i
        if added_monsters:
            cur_extra_m = list(self.content.get("extra_monsters", ()))
            cur_extra_m.extend(added_monsters)
            self.content["extra_monsters"] = cur_extra_m
        self._define_cache = None

        manifest_path = self.rules_dir / MANIFEST_NAME
        if self.rules_dir != STOCK_DIR.resolve() and manifest_path.is_file():
            prev_ver, prev_parent, prev_by = 1, None, "stock"
            try:
                old_m = json.loads(manifest_path.read_text(encoding="utf-8"))
                if isinstance(old_m, dict):
                    prev_ver = int(old_m.get("version", 1) or 1)
                    prev_parent = old_m.get("parent")
                    prev_by = str(old_m.get("created_by") or "stock")
            except (OSError, ValueError):
                pass
            write_content(self.rules_dir, self.content)
            write_manifest(
                self.rules_dir,
                build_manifest(
                    self.rules_dir,
                    version=prev_ver,
                    parent=prev_parent,
                    created_by=prev_by,
                ),
            )
        return added_items, added_monsters

    def laws_metadata(self) -> list[dict[str, Any]]:
        """Return metadata dicts for all loaded declarative JSON laws ordered by ID."""
        return [law_metadata(lw) for lw in sorted(self.laws, key=lambda x: str(x.get("id", "")))]

    def _run_hooks(self, hook_name: str, ctx_or_snap: Any, result: Any) -> Any:
        return run_law_hooks(self.laws, hook_name, ctx_or_snap, result)

    def create_character(self, race_id: str, class_id: str, rng: Rng) -> dict[str, Any]:
        return dict(self.core.create_character(race_id, class_id, rng))

    def derive(self, e: Snapshot) -> dict[str, Any]:
        base = dict(self.core.derive(e))
        return dict(self._run_hooks("derive", e, base))

    def speed(self, e: Snapshot) -> int:
        base = int(self.core.speed(e))
        return int(self._run_hooks("speed", e, base))

    def speeds_batch(self, snapshots: list[Snapshot]) -> list[int]:
        """Compute speeds for multiple actors in-process."""
        return [self.speed(s) for s in snapshots]

    def melee(self, ctx: Ctx) -> list[dict[str, Any]]:
        base = list(self.core.melee(ctx, self.define()))
        return list(self._run_hooks("melee", ctx, base))

    def ranged(self, ctx: Ctx) -> list[dict[str, Any]]:
        base = list(self.core.ranged(ctx, self.define()))
        return list(self._run_hooks("ranged", ctx, base))

    def ability(self, ctx: Ctx) -> list[dict[str, Any]]:
        base = list(self.core.ability(ctx, self.define()))
        return list(self._run_hooks("ability", ctx, base))

    def use_item(self, ctx: Ctx) -> list[dict[str, Any]]:
        base = list(self.core.use_item(ctx, self.define()))
        return list(self._run_hooks("use_item", ctx, base))

    def on_turn(self, ctx: Ctx) -> list[dict[str, Any]]:
        base = list(self.core.on_turn(ctx, self.define()))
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
        base = dict(self.core.skill_check(ctx, self.define()))
        return dict(self._run_hooks("skill_check", ctx, base))

    def terrain_enter(self, ctx: Ctx) -> list[dict[str, Any]]:
        base = list(self.core.terrain_enter(ctx, self.define()))
        return list(self._run_hooks("terrain_enter", ctx, base))

    def price(self, ctx: Ctx) -> int:
        base = int(self.core.price(ctx))
        return int(self._run_hooks("price", ctx, base))


RulesClient = InProcessRules


def load_rules(
    rules_dir: Path | None = None,
    *,
    is_stock: bool = False,
    require_manifest: bool = False,
) -> tuple[RulesInterface, str | None]:
    """Load trusted stock core paired with declarative JSON World Laws in-process."""
    _ = is_stock
    target = STOCK_DIR.resolve() if rules_dir is None else Path(rules_dir).resolve()
    return InProcessRules(target, require_manifest=require_manifest), None
