"""The game files its own agy sessions with the run, and touches no others."""

from __future__ import annotations

import json
import subprocess
import threading
from pathlib import Path

import pytest

from udom.ai.cli_backend import CliBackend
from udom.ai.provider import AIRequest
from udom.ai.sessions import SESSIONS_DIR, SessionArchive
from udom.engine.game import new_game
from udom.engine.save import archive_dead_run, save_game, saved_gm_session
from udom.rules.client import load_rules

A = "aaaaaaaa-1111-2222-3333-444444444444"
B = "bbbbbbbb-1111-2222-3333-444444444444"


class FakeAgy:
    """Stands in for agy: saves a session per call and can delete sessions."""

    def __init__(self, home: Path) -> None:
        self.home = home
        self.next_id = A
        self.hang = False
        self.clean_rc = 0
        self.cleaned: list[str] = []

    def session(self, cid: str, *, picture: bool = False) -> Path:
        folder = self.home / "brain" / cid
        logs = folder / ".system_generated" / "logs"
        logs.mkdir(parents=True)
        (logs / "transcript_full.jsonl").write_text(f"talk {cid}")
        if picture:
            (folder / "sheet.jpg").write_bytes(b"jpg")
        return folder

    def __call__(self, cmd, **kw) -> subprocess.CompletedProcess[str]:
        if cmd[1:3] == ["conversations", "clean"]:
            assert cmd[3] == "--yes"
            if self.clean_rc == 0:
                self.cleaned += cmd[4:]
            return subprocess.CompletedProcess(cmd, self.clean_rc, "", "database is locked")
        if "--conversation" not in cmd:
            self.session(self.next_id, picture="--json-schema" not in cmd)
        cache = self.home / "cache" / "last_conversations.json"
        cache.parent.mkdir(exist_ok=True)
        cache.write_text(json.dumps({str(Path(kw["cwd"]).resolve()): self.next_id}))
        if self.hang:
            raise subprocess.TimeoutExpired(cmd, 1)
        env = {"status": "SUCCESS", "conversation_id": self.next_id, "structured_output": {"a": 1}}
        return subprocess.CompletedProcess(cmd, 0, json.dumps(env), "")


@pytest.fixture
def agy(tmp_path: Path) -> FakeAgy:
    return FakeAgy(tmp_path / "agy")


@pytest.fixture
def archive(tmp_path: Path, agy: FakeAgy) -> SessionArchive:
    return SessionArchive(tmp_path / "saves" / "run_1" / SESSIONS_DIR, home=agy.home, runner=agy)


def _backend(agy: FakeAgy, archive: SessionArchive) -> CliBackend:
    return CliBackend(
        runner=agy,
        max_retries=0,
        schema_resolver=lambda _: Path("s.json"),
        image_root=agy.home / "brain",
        sessions=archive,
    )


def _req(kind: str = "genesis_law", **kw) -> AIRequest:
    return AIRequest(role="content", kind=kind, schema_id="x", prompt="p", **kw)


def _files(archive: SessionArchive, suffix: str) -> list[Path]:
    return sorted(archive.root.glob(f"*{suffix}"))


@pytest.mark.parametrize("hang", [False, True])
def test_finished_or_stopped_call_moves_to_the_run(agy, archive, hang) -> None:
    other = agy.session(B)
    agy.hang = hang
    _backend(agy, archive)._invoke_sync(_req())
    (saved,) = _files(archive, ".jsonl")
    assert "genesis_law" in saved.name and saved.read_text() == f"talk {A}"
    assert agy.cleaned == [A]
    assert not (agy.home / "brain" / A).exists()
    assert other.is_dir()


def test_picture_is_read_but_its_original_is_not_archived(agy, archive) -> None:
    result = _backend(agy, archive).generate_image("draw", cancel_event=threading.Event())
    assert result.data == b"jpg"
    assert _files(archive, ".jpg") == []
    assert len(_files(archive, ".jsonl")) == 1
    assert agy.cleaned == [A]


def test_gm_session_stays_until_the_save_stops_using_it(agy, archive) -> None:
    _backend(agy, archive)._invoke_sync(_req("gm_chat", keep_session=True))
    archive.close([A])
    assert agy.cleaned == []
    archive.close([B])
    assert agy.cleaned == [A]


def test_failed_delete_and_crashed_call_are_finished_later(agy, archive, tmp_path) -> None:
    agy.clean_rc = 1
    _backend(agy, archive)._invoke_sync(_req())
    assert (agy.home / "brain" / A).is_dir()

    agy.session(B)
    archive.begin(str(tmp_path / "gone"), "flavor")
    (agy.home / "cache" / "last_conversations.json").write_text(
        json.dumps({str((tmp_path / "gone").resolve()): B})
    )
    agy.clean_rc = 0
    later = SessionArchive(archive.root, home=agy.home, runner=agy)
    later.close(wait_s=0)
    assert sorted(agy.cleaned) == [A, B]
    assert len(_files(later, ".jsonl")) == 2


def test_nothing_is_deleted_without_a_saved_copy(agy, archive) -> None:
    folder = agy.session(A)
    (folder / ".system_generated" / "logs" / "transcript_full.jsonl").unlink()
    archive.finish("x", A)
    archive.finish("y", "../../etc")
    assert agy.cleaned == [] and folder.is_dir()


def test_death_moves_the_sessions_to_the_graveyard(tmp_path) -> None:
    state = new_game(load_rules(is_stock=True)[0], seed=1, run_id="run_1")
    state.gm_conversation_id = A
    saves, grave = tmp_path / "saves", tmp_path / "graveyard"
    run = save_game(state, saves)
    assert saved_gm_session("run_1", saves) == A
    (run / SESSIONS_DIR).mkdir()
    (run / SESSIONS_DIR / "t.jsonl").write_text("talk")
    dest = archive_dead_run(state, saves_dir=saves, graveyard_dir=grave)
    assert (dest / SESSIONS_DIR / "t.jsonl").read_text() == "talk"
    assert saved_gm_session("run_1", saves) is None
