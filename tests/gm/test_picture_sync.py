"""Tests for sharing pictures through git, against a repository on disk."""

from __future__ import annotations

import base64
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from tests.gm.test_picture_library import _thumb
from tests.gm.test_picture_library import _world as _old_world

from udom.gm.picture_library import PictureLibrary
from udom.gm.picture_sync import BRANCH, PictureSync
from udom.ui.art import art_id, compact_art, is_moving, render_art

RAT = ("creature", "beast", "brown")


def _world(folder: Path, run: str, pictures: dict[str, tuple[str, str, str]]) -> None:
    _old_world(folder, run, pictures)
    PictureLibrary(folder).pictures()


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", f"--git-dir={repo}", *args], capture_output=True, text=True, check=True
    ).stdout


@pytest.fixture
def remote(tmp_path: Path) -> Path:
    path = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(path)], check=True)
    return path


def _machine(tmp_path: Path, name: str, remote: Path, *, share: bool = True) -> PictureSync:
    return PictureSync(tmp_path / name, str(remote), share=share)


def _names(tmp_path: Path, machine: str) -> list[str]:
    return sorted(p.name for p in PictureLibrary(tmp_path / machine).pictures())


def test_pictures_travel_between_machines_without_repeats(tmp_path: Path, remote: Path) -> None:
    a, b = _machine(tmp_path, "a", remote), _machine(tmp_path, "b", remote)
    # The same seed on two machines, with different pictures.
    _world(tmp_path / "a", "run_1", {"cave rat": RAT, "cellar, turn 3": ("other", "", "blue")})
    _world(tmp_path / "b", "run_1", {"brass key": ("item", "tool", "yellow")})
    a.run()
    b.run()
    a.run()
    assert (a.status, b.status) == ("up to date", "up to date")
    assert a.take_changed() and not a.take_changed()
    assert _names(tmp_path, "a") == ["Brass Key", "Cave Rat", "Cellar, Turn 3"]
    assert _names(tmp_path, "b") == ["Brass Key", "Cave Rat"]
    found = PictureLibrary(tmp_path / "b").find("cave rat", None)
    assert found is not None and found.type == "beast"
    assert render_art(PictureLibrary(tmp_path / "b").thumb(found.id), 8, 4)

    # A picture stored while the sync listed the files is not lost.
    playing = PictureLibrary(tmp_path / "a")
    late = playing.add(_thumb("blue", 40), {"name": "Late Bat"})
    assert a.library is not None and a.library.thumb(late) is None
    a.library.keep_newer(playing)
    assert a.library.thumb(late) is not None
    (tmp_path / "a" / "library" / playing.named("late bat")[0].path).unlink()

    # Nothing new, so nothing is uploaded. New pictures are new files.
    commits = _git(remote, "rev-list", BRANCH)
    a.run()
    b.run()
    assert _git(remote, "rev-list", BRANCH) == commits
    old = set(_git(remote, "ls-tree", "-r", BRANCH).splitlines())
    _world(tmp_path / "a", "run_5", {"cave rat": RAT, "ash hound": ("creature", "beast", "red")})
    a.run()
    new = set(_git(remote, "ls-tree", "-r", BRANCH).splitlines())
    assert old < new and len(new - old) == 1
    author = _git(remote, "log", "-1", "--format=%an <%ae>", BRANCH).strip()
    assert author == "Unwritten Domains <udom@localhost>"


def test_upload_needs_permission_and_scenes_are_shared(tmp_path: Path, remote: Path) -> None:
    _world(tmp_path / "a", "run_1", {"cave rat": RAT})
    scenes = tmp_path / "a" / "scenes"
    scenes.mkdir()
    (scenes / "steppe-1-78x20.json").write_text("{}")
    PictureLibrary(tmp_path / "a").pictures()
    quiet = _machine(tmp_path, "a", remote, share=False)
    quiet.run()
    assert quiet.status == "nothing has been shared yet"
    assert _git(remote, "branch") == ""
    quiet.share = True
    quiet.run()
    _machine(tmp_path, "b", remote, share=False).run()
    assert (tmp_path / "b" / "library" / "loading-scenes" / "steppe-1-78x20.json").exists()
    assert _names(tmp_path, "b") == ["Cave Rat"]


def test_lost_race_failed_upload_and_deleted_branch(
    tmp_path: Path, remote: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _world(tmp_path / "a", "run_1", {"cave rat": RAT})
    _world(tmp_path / "b", "run_2", {"brass key": ("item", "tool", "yellow")})
    a, b = _machine(tmp_path, "a", remote), _machine(tmp_path, "b", remote)
    real, raced = a._git, []

    def _slow(*args: str) -> str:
        if args[0] == "push" and not raced:
            raced.append(1)
            b.run()  # The other machine uploads first.
        return real(*args)

    monkeypatch.setattr(a, "_git", _slow)
    a.run()
    assert raced and a.status == "up to date"
    assert _names(tmp_path, "a") == ["Brass Key", "Cave Rat"]

    # An upload that fails is made again next time, and downloading still works.
    _world(tmp_path / "b", "run_3", {"ash hound": ("creature", "beast", "red")})
    b._push_url = "https://user:secret@localhost:1/none.git"
    b.run()
    assert b.status.startswith("failed: upload") and "secret" not in b.status
    b._push_url = str(remote)
    b.run()
    a.run()
    assert _names(tmp_path, "a") == ["Ash Hound", "Brass Key", "Cave Rat"]

    # Nobody loses pictures if the branch is deleted. The next upload restores it.
    _git(remote, "update-ref", "-d", f"refs/heads/{BRANCH}")
    a.run()
    assert a.status == "up to date"
    _machine(tmp_path, "c", remote, share=False).run()
    assert _names(tmp_path, "c") == ["Ash Hound", "Brass Key", "Cave Rat"]


def test_compressed_pictures_keep_every_pixel() -> None:
    raw = [bytes((x * 7 + n * 40) % 256 for x in range(12 * 9 * 3)) for n in range(3)]
    first, *rest = (base64.b64encode(r).decode() for r in raw)
    old: dict[str, Any] = {"w": 12, "h": 9, "pixel_aspect": 1, "rgb": first, "frames": rest}
    new = compact_art(old)
    assert "rgb" not in new and is_moving(new) and compact_art(new) is new
    assert art_id(new) == art_id(old)
    for frame in range(4):
        assert render_art(new, 12, 9, frame=frame) == render_art(old, 12, 9, frame=frame)
    big = _thumb("red", 80)
    assert len(json.dumps(compact_art(big))) < len(json.dumps(big)) / 50
    for damage in ({"img": "AAAA"}, {"img": new["img"][:40]}, {"h": 99}, {"steps": 7}, {"w": 0}):
        assert render_art({**new, **damage}, 12, 9) == ()


def test_a_name_used_on_two_machines_keeps_both_pictures(tmp_path: Path, remote: Path) -> None:
    about = {"name": "Dark Elf", "key": "dark elf"}
    ids = {}
    for name, size in (("a", 8), ("b", 9), ("c", 10)):
        ids[name] = PictureLibrary(tmp_path / name).add(_thumb("red", size), about)
    machines = [_machine(tmp_path, name, remote) for name in "abc"]
    for machine in (*machines, *machines):
        machine.run()
        assert machine.status == "up to date"
    for name in "abc":
        pictures = PictureLibrary(tmp_path / name).named("dark elf")
        assert sorted(p.path for p in pictures) == [
            f"elves/dark_elf-red_{n}.webp" for n in range(3)
        ]
        assert {p.id for p in pictures} == set(ids.values())
        assert not list((tmp_path / name / ".renaming").glob("*/*"))


def test_only_pictures_are_shared(tmp_path: Path, remote: Path) -> None:
    library = PictureLibrary(tmp_path / "a")
    library.add(_thumb("red"), {"name": "Cellar", "key": "cellar, turn 3"})
    library.add(_thumb("blue"), {"name": "Elf", "key": "elf"})
    (library.root / "elves" / "notes.txt").write_text("private")
    (library.root / ".DS_Store").write_text("")
    _machine(tmp_path, "a", remote).run()
    files = _git(remote, "ls-tree", "-r", "--name-only", BRANCH).split()
    assert files == ["elves/elf-blue_0.webp"]
