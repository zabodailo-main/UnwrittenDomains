"""Tests for tools/changed_tests.py and the push target of tools/dev.py."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

_ROOT = Path(__file__).resolve().parents[1]

_ARMOR = """\
LIMIT = 5

def soak(x):
    return min(x, LIMIT)

def unused():
    return 1

class Shield:
    def __init__(self):
        self.hp = 1

    def bash(self):
        return 2
"""
_FIGHT = """\
from udom.armor import soak

def hit(x):
    return x - soak(x)

def battle():
    return hit(3)
"""
_TESTS = """\
from udom.armor import Shield, soak
from udom.fight import battle, hit

def _strike():
    return hit(2)

def test_soak(): assert soak(1)
def test_hit_through_a_helper(): assert _strike() is not None
def test_battle(): assert battle() is not None
def test_shield(): assert Shield()
def test_bash(): assert Shield().bash()
"""


def _load_tool(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(f"_tool_{name}", _ROOT / "tools" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _git(root: Path, *args: str) -> None:
    who = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", *who, *args], cwd=root, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    for path, text in {
        "src/udom/armor.py": _ARMOR,
        "src/udom/fight.py": _FIGHT,
        "tests/test_fight.py": _TESTS,
    }.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, "utf-8")
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "start")
    return root


@pytest.mark.parametrize(
    ("path", "old", "new", "tests", "missed"),
    [
        ("armor", "min(x, LIMIT)", "min(x, 4)", ["soak", "hit_through_a_helper"], []),
        ("armor", "LIMIT = 5", "LIMIT = 6", ["soak"], []),
        ("armor", "return 1", "return 3", [], ["unused"]),
        ("armor", "return 2", "return 3", ["bash"], []),
        ("armor", "self.hp = 1", "self.hp = 2", ["shield", "bash"], []),
        ("fight", "    return hit(3)\n", "    x = 3\n    return hit(x)\n", ["battle"], []),
    ],
)
def test_a_change_picks_its_tests_and_those_of_its_direct_callers(
    repo: Path, path: str, old: str, new: str, tests: list[str], missed: list[str]
) -> None:
    tool = _load_tool("changed_tests")
    file = repo / f"src/udom/{path}.py"
    file.write_text(file.read_text("utf-8").replace(old, new), "utf-8")
    picked, unreached = tool.select(tool.load_sources(repo), tool.changed_symbols(repo, "HEAD"))
    assert set(picked) == {f"tests/test_fight.py::test_{t}" for t in tests}
    assert [s.name for s in unreached] == missed


def test_deleted_and_untracked_code_counts_as_changed(repo: Path) -> None:
    tool = _load_tool("changed_tests")
    assert tool.changed_symbols(repo, "HEAD") == set()
    (repo / "src/udom/fight.py").unlink()
    (repo / "src/udom/magic.py").write_text("def cast():\n    return 1\n", "utf-8")
    names = {s.name for s in tool.changed_symbols(repo, "HEAD")}
    assert names == {"hit", "battle", "cast"}


def test_every_change_is_checked_with_the_latest_saves(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool = _load_tool("changed_tests")
    assert (_ROOT / tool.SAVES_TEST).is_file()
    (repo / "src/udom/armor.py").write_text(_ARMOR.replace("return 2", "return 3"), "utf-8")
    real, ran = subprocess.run, []

    def _run(cmd: list[str], **kwargs: Any) -> Any:
        if cmd[0] == "git":
            return real(cmd, **kwargs)
        ran.append(cmd)
        return SimpleNamespace(returncode=1)

    monkeypatch.setattr(tool, "ROOT", repo)
    monkeypatch.setattr(tool.subprocess, "run", _run)
    assert tool.main([]) == 1
    assert ran[0][-2:] == ["tests/test_fight.py::test_bash", tool.SAVES_TEST]


@pytest.mark.parametrize("problem", ["", "dirty", "behind", "ruff", "pytest"])
def test_push_needs_a_clean_tree_lint_and_all_tests(
    problem: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    dev = _load_tool("dev")
    calls: list[str] = []

    def _run(cmd: list[str], **kwargs: Any) -> SimpleNamespace:
        text = " ".join(cmd)
        calls.append(text)
        dirty = " M a.py" if problem == "dirty" else ""
        failing = {"behind": "merge-base"}.get(problem, problem)
        failed = bool(failing) and failing in text
        return SimpleNamespace(returncode=int(failed), stdout=dirty)

    monkeypatch.setattr(dev.subprocess, "run", _run)
    assert dev.run_target("push", []) == (1 if problem else 0)
    pushed = [c for c in calls if c.startswith("git push")]
    assert pushed == ([] if problem else ["git push origin HEAD:main"])
