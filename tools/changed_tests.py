"""Find the tests for a change: those that use the changed code or code that directly calls it.

Matching is by name, from the source text alone. A call that is made through a table or a string
built at run time is not seen, so names that no test reaches are reported.
The check of the latest saves runs with every change.
"""

from __future__ import annotations

import argparse
import ast
import re
import subprocess
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent.parent
# Always run: the change must work with the player's latest saves.
SAVES_TEST = "tests/test_latest_saves.py"
_CODE_DIRS = ("src", "tools", "tests")
_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_DOTTED = re.compile(r"[\w./-]+")

Lines = set[int]


@dataclass(frozen=True)
class Symbol:
    """Something that changed, or that calls what changed."""

    module: str
    name: str
    method: bool = False


@dataclass
class Unit:
    """A function, method, class body or module-level assignment, with the names it uses."""

    symbol: Symbol
    label: str
    first: int
    last: int
    names: set[str] = field(default_factory=set)
    attrs: set[str] = field(default_factory=set)


@dataclass
class Source:
    """One parsed Python file."""

    path: str
    units: list[Unit]
    mentions: set[str]

    @property
    def is_test(self) -> bool:
        return self.path.startswith("tests/") and PurePosixPath(self.path).name.startswith("test_")


def _module(path: str) -> str:
    pure = PurePosixPath(path)
    return pure.parent.name if pure.name == "__init__.py" else pure.name.split(".")[0]


def _parts(text: str) -> set[str]:
    """Return the names in a string such as ``udom.gm.chat.reply`` or ``level_growth.md``."""
    if len(text) > 120 or not _DOTTED.fullmatch(text):
        return set()
    return set(re.split(r"[./]", text))


def _collect(unit: Unit, nodes: Iterable[ast.AST]) -> None:
    for top in nodes:
        for node in ast.walk(top):
            if isinstance(node, ast.Name):
                unit.names.add(node.id)
            elif isinstance(node, ast.arg):
                unit.names.add(node.arg)
            elif isinstance(node, ast.Attribute):
                unit.attrs.add(node.attr)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                unit.attrs |= _parts(node.value)
            elif isinstance(node, ast.alias):
                unit.names.add(node.name.split(".")[-1])


def parse(path: str, text: str) -> Source:
    """Split a Python file into units."""
    tree = ast.parse(text)
    module = _module(path)
    units: list[Unit] = []

    def _add(node: ast.stmt, symbol: Symbol, label: str, parts: Iterable[ast.AST]) -> None:
        first = min([node.lineno, *(d.lineno for d in getattr(node, "decorator_list", ()))])
        unit = Unit(symbol, label, first, node.end_lineno or node.lineno)
        _collect(unit, parts)
        units.append(unit)

    functions = (ast.FunctionDef, ast.AsyncFunctionDef)
    for node in tree.body:
        if isinstance(node, functions):
            _add(node, Symbol(module, node.name), node.name, [node])
        elif isinstance(node, ast.ClassDef):
            methods = [n for n in node.body if isinstance(n, functions)]
            for method in methods:
                dunder = method.name.startswith("__")
                symbol = Symbol(module, node.name if dunder else method.name, not dunder)
                _add(method, symbol, f"{node.name}::{method.name}", [method])
            rest = [n for n in ast.iter_child_nodes(node) if n not in methods]
            _add(node, Symbol(module, node.name), node.name, rest)
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.TypeAlias)):
            targets = node.targets if isinstance(node, ast.Assign) else [
                node.name if isinstance(node, ast.TypeAlias) else node.target
            ]
            for name in (n for t in targets for n in ast.walk(t) if isinstance(n, ast.Name)):
                _add(node, Symbol(module, name.id), name.id, [node])

    mentions: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            mentions |= _parts(getattr(node, "module", None) or "")
            for alias in node.names:
                mentions |= _parts(alias.name)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            mentions |= _parts(node.value)
    return Source(path, units, mentions)


def touched(source: Source, lines: Lines) -> set[Symbol]:
    """Return what the lines belong to. A method's lines don't count for its class."""
    out: set[Symbol] = set()
    for line in lines:
        hits = [u for u in source.units if u.first <= line <= u.last]
        if hits:
            size = min(u.last - u.first for u in hits)
            out |= {u.symbol for u in hits if u.last - u.first == size}
    return out


def _uses(source: Source, names: set[str], attrs: set[str], symbol: Symbol) -> bool:
    if symbol.method:
        return symbol.name in attrs
    near = _module(source.path) == symbol.module or symbol.module in source.mentions
    return near and (symbol.name in names or symbol.name in attrs)


def direct_callers(sources: Iterable[Source], symbol: Symbol) -> set[Symbol]:
    """Return the code outside the tests that uses the symbol."""
    return {
        unit.symbol
        for source in sources
        if not source.is_test
        for unit in source.units
        if unit.symbol != symbol and _uses(source, unit.names, unit.attrs, symbol)
    }


def _tests(source: Source) -> dict[str, tuple[set[str], set[str]]]:
    """Return the names that each test uses, itself or through helpers in the same file."""
    local: dict[str, list[Unit]] = {}
    for unit in source.units:
        local.setdefault(unit.symbol.name, []).append(unit)
    out: dict[str, tuple[set[str], set[str]]] = {}
    for test in source.units:
        if not test.label.split("::")[-1].startswith("test_"):
            continue
        names, attrs = {test.symbol.name}, set()
        todo, seen = [test], {id(test)}
        while todo:
            unit = todo.pop()
            names |= unit.names
            attrs |= unit.attrs
            for name in unit.names | unit.attrs:
                for helper in local.get(name, ()):
                    if id(helper) not in seen:
                        seen.add(id(helper))
                        todo.append(helper)
        out[test.label] = names, attrs
    return out


def select(sources: list[Source], changed: set[Symbol]) -> tuple[list[str], list[Symbol]]:
    """Return the pytest ids for the changed symbols, and the symbols that no test reaches."""
    tests = [(s, label, *used) for s in sources if s.is_test for label, used in _tests(s).items()]
    picked: set[str] = set()
    missed: list[Symbol] = []
    for symbol in sorted(changed, key=lambda s: (s.module, s.name)):
        wanted = {symbol} | direct_callers(sources, symbol)
        found = {
            f"{source.path}::{label}"
            for source, label, names, attrs in tests
            if any(_uses(source, names, attrs, w) for w in wanted)
        }
        picked |= found
        if not found:
            missed.append(symbol)
    return sorted(picked), missed


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-c", "core.quotepath=off", *args], cwd=root, capture_output=True, text=True
    )
    if done.returncode:
        raise SystemExit(done.stderr.strip() or f"git {args[0]} failed")
    return done.stdout


def changed_lines(diff: str) -> dict[str, tuple[Lines, Lines]]:
    """Return the changed lines of each file, before and after, from ``git diff -U0``."""
    out: dict[str, tuple[Lines, Lines]] = {}
    path = ""
    for row in diff.splitlines():
        if row.startswith("diff --git "):
            path = row.rpartition(" b/")[2]
            out[path] = set(), set()
        elif hunk := _HUNK.match(row):
            start, count, new_start, new_count = (
                int(g) if g is not None else 1 for g in hunk.groups()
            )
            out[path][0].update(range(start, start + count))
            out[path][1].update(range(new_start, new_start + new_count))
    return out


def changed_symbols(root: Path, since: str) -> set[Symbol]:
    """Return what differs between a commit and the working tree, with untracked files."""
    diff = _git(root, "diff", "-U0", "--src-prefix=a/", "--dst-prefix=b/", "--no-renames",
                "--no-ext-diff", "--no-color", since, "--", *_CODE_DIRS)
    new = _git(root, "ls-files", "--others", "--exclude-standard", "--", *_CODE_DIRS).splitlines()
    before = set(_git(root, "ls-tree", "-r", "--name-only", since).splitlines())
    out: set[Symbol] = set()
    for path, (old, now) in changed_lines(diff).items():
        if not path.endswith(".py"):
            out.add(Symbol(_module(path), _module(path)))
            continue
        if old and path in before:
            out |= touched(parse(path, _git(root, "show", f"{since}:{path}")), old)
        if now and (root / path).is_file():
            out |= touched(parse(path, (root / path).read_text("utf-8")), now)
    for path in new:
        if path.endswith(".py"):
            out |= {u.symbol for u in parse(path, (root / path).read_text("utf-8")).units}
        else:
            out.add(Symbol(_module(path), _module(path)))
    return out


def load_sources(root: Path) -> list[Source]:
    """Parse all Python files of the project."""
    files = [f for d in _CODE_DIRS for f in sorted((root / d).rglob("*.py"))]
    return [parse(f.relative_to(root).as_posix(), f.read_text("utf-8")) for f in files]


def main(argv: list[str] | None = None) -> int:
    """Run the tests for the current change."""
    parser = argparse.ArgumentParser(prog="dev.py test-changed", description=__doc__)
    parser.add_argument("--since", default="HEAD", help="Compare with this commit (default: HEAD).")
    parser.add_argument("--list", action="store_true", help="Only list the tests.")
    ns, extra = parser.parse_known_args(argv)
    changed = changed_symbols(ROOT, ns.since)
    if not changed:
        print(f"No code changed since {ns.since}, so there is nothing to test.")
        return 0
    tests, missed = select(load_sources(ROOT), changed)
    print(f"{len(changed)} changed names, {len(tests)} tests, and the latest saves.", flush=True)
    if missed:
        print("No test reaches: " + ", ".join(f"{s.module}.{s.name}" for s in missed), flush=True)
    if ns.list:
        print("\n".join([*tests, SAVES_TEST]))
        return 0
    if not tests:
        print("Add a test, or run the closest one with .venv/bin/pytest <file>::<test>.")
        return 1
    tests = [t for t in tests if not t.startswith(SAVES_TEST)]
    cmd = [sys.executable, "-m", "pytest", "-q", "-rs", *extra, *tests, SAVES_TEST]
    return subprocess.run(cmd, cwd=ROOT).returncode


if __name__ == "__main__":
    raise SystemExit(main())
