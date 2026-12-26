"""Sandboxed worker entry point executed inside ``bwrap`` (RULES_API.md §6).

This module MUST stay 100% stdlib-only with zero imports from ``udom.*`` so it can be
copied directly into the read-only ``/opt/udom/`` mount alongside ``udom_api.py``.
"""

from __future__ import annotations

import importlib.util
import json
import resource
import signal
import sys
import traceback
from pathlib import Path
from types import ModuleType
from typing import Any

_VALUE_HOOKS = frozenset({"derive", "speed", "skill_check", "price"})


def apply_rlimits(
    *,
    cpu_s: int = 30,
    mem_mb: int = 512,
    nofile: int = 32,
    block_fork: bool = True,
) -> dict[str, Any]:
    """Apply defensive resource limits before loading untrusted ruleset code."""
    status: dict[str, Any] = {}
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    limits: list[tuple[str, int, tuple[int, int]]] = [
        ("RLIMIT_CPU", resource.RLIMIT_CPU, (cpu_s, cpu_s)),
        ("RLIMIT_AS", resource.RLIMIT_AS, (mem_mb * 1024 * 1024, mem_mb * 1024 * 1024)),
        ("RLIMIT_FSIZE", resource.RLIMIT_FSIZE, (0, 0)),
        ("RLIMIT_NOFILE", resource.RLIMIT_NOFILE, (nofile, nofile)),
    ]
    if block_fork:
        limits.append(("RLIMIT_NPROC", resource.RLIMIT_NPROC, (0, 0)))

    for name, const, val in limits:
        try:
            resource.setrlimit(const, val)
            status[name] = {"ok": True, "value": list(resource.getrlimit(const))}
        except Exception as exc:
            status[name] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    return status


def _load_module(path: Path, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load module from {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


class RulesWorker:
    """Loads ``core.py`` + ``laws/law_*.py`` from a rules dir and dispatches NDJSON calls."""

    def __init__(self, rules_dir: Path, api_mod: ModuleType) -> None:
        self.rules_dir = Path(rules_dir)
        self.api = api_mod
        sys.modules["udom_api"] = api_mod
        tag = f"_udom_sbx_{abs(hash(str(self.rules_dir)))}"
        self.core = _load_module(self.rules_dir / "core.py", f"{tag}.core")
        self.laws: list[tuple[dict[str, Any], ModuleType]] = []
        laws_dir = self.rules_dir / "laws"
        if laws_dir.is_dir():
            for law_file in sorted(laws_dir.glob("law_*.py")):
                mod = _load_module(law_file, f"{tag}.{law_file.stem}")
                meta = dict(getattr(mod, "LAW", {}))
                self.laws.append((meta, mod))
        self._define_cache: dict[str, Any] | None = None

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
            if hook_name in _VALUE_HOOKS or nxt is not None:
                current = nxt
        return current

    def dispatch(self, fn: str, args: dict[str, Any], seed: int) -> Any:
        """Execute a single RPC method against the loaded ruleset."""
        if fn == "ping":
            return "pong"
        if fn == "define":
            if self._define_cache is None:
                self._define_cache = dict(self.core.define())
            return self._define_cache
        if fn == "laws_metadata":
            return [
                dict(meta)
                for meta, _ in sorted(self.laws, key=lambda x: str(x[0].get("id", "")))
            ]
        if fn == "batch":
            calls = args.get("calls", [])
            return [
                self.dispatch(str(c["fn"]), dict(c.get("args") or {}), int(c.get("seed", 0)))
                for c in calls
            ]
        if fn == "create_character":
            rng = self.api.Rng(seed)
            return dict(
                self.core.create_character(
                    str(args["race_id"]), str(args["class_id"]), rng
                )
            )
        if fn == "derive":
            snap = self.api.Snapshot.from_dict(args["entity"])
            base = dict(self.core.derive(snap))
            return dict(self._run_hooks("derive", snap, base))
        if fn == "speed":
            snap = self.api.Snapshot.from_dict(args["entity"])
            base = int(self.core.speed(snap))
            return int(self._run_hooks("speed", snap, base))
        if fn == "is_dead":
            snap = self.api.Snapshot.from_dict(args["entity"])
            return bool(self.core.is_dead(snap))
        if fn == "skill_check":
            ctx = self.api.Ctx.from_dict(args["ctx"], self.api.Rng(seed))
            base = dict(self.core.skill_check(ctx))
            return dict(self._run_hooks("skill_check", ctx, base))
        if fn == "price":
            ctx = self.api.Ctx.from_dict(args["ctx"], self.api.Rng(seed))
            base = int(self.core.price(ctx))
            return int(self._run_hooks("price", ctx, base))
        if fn in (
            "melee",
            "ranged",
            "ability",
            "use_item",
            "on_turn",
            "on_kill",
            "level_up",
            "terrain_enter",
        ):
            ctx = self.api.Ctx.from_dict(args["ctx"], self.api.Rng(seed))
            core_fn = getattr(self.core, fn)
            base = list(core_fn(ctx))
            return list(self._run_hooks(fn, ctx, base))
        raise ValueError(f"Unknown RPC function: {fn!r}")


def main() -> int:
    """Serve NDJSON requests inside the bwrap sandbox."""
    opt_dir = str(Path(__file__).resolve().parent)
    if opt_dir not in sys.path:
        sys.path.insert(0, opt_dir)
    import udom_api  # type: ignore[import-not-found]

    rules_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/rules")
    apply_rlimits()
    worker = RulesWorker(rules_dir, udom_api)

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        rid = -1
        try:
            req = json.loads(line)
            rid = int(req["id"])
            fn = str(req["fn"])
            args = dict(req.get("args") or {})
            seed = int(req.get("seed", 0))
            result = worker.dispatch(fn, args, seed)
            resp: dict[str, Any] = {"id": rid, "ok": True, "result": result}
        except Exception as exc:
            resp = {
                "id": rid,
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
                "trace": traceback.format_exc(limit=6),
            }
        sys.stdout.write(json.dumps(resp, separators=(",", ":"), ensure_ascii=False) + "\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
