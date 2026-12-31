"""The log of AI calls: what is noted, what survives, and how Settings shows it."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from udom.ai import call_log
from udom.ai.call_log import CALLS_FILE, CallLog, make_call
from udom.ai.cli_backend import ImageResult
from udom.ai.ollama_backend import RoutingAIProvider
from udom.ai.provider import MODEL_OFF, AIRequest, AIResponse
from udom.config import load_settings
from udom.engine.game import new_game
from udom.engine.save import archive_dead_run
from udom.rules.client import InProcessRules
from udom.ui.screen import BufferScreen
from udom.ui.views.settings import run_settings_view


class _Backend:
    def __init__(self, resp: AIResponse | None = None) -> None:
        self.resp = resp

    async def generate(self, req: AIRequest) -> AIResponse:
        if self.resp is None:
            raise RuntimeError("broken pipe")
        return self.resp

    def generate_image(self, prompt: str, **_: object) -> ImageResult:
        return ImageResult(data=b"x" * 4096, error=None, usage={"total_tokens": 11000})


def _req(role: str, kind: str, prompt: str) -> AIRequest:
    return AIRequest(role=role, kind=kind, schema_id=kind, prompt=prompt)


def test_router_notes_local_online_handed_over_failed_and_drawn(tmp_path: Path) -> None:
    roles = {
        "gm": {"model": "ollama:phi4-mini", "fallback_model": "gemini-x"},
        "minor": {"model": "gemini-x"},
        "flavor": {"model": MODEL_OFF},
        "illustration": {"model": "gemini-x"},
    }
    local = AIResponse({"reply": "aye"}, "", "ollama:phi4-mini", 1.0, {"local_tokens": 397})
    down = AIResponse(None, "", "ollama:phi4-mini", 0.0, error="Connection refused")
    online = AIResponse({"fits": True}, "", "gemini-x", 1.0, {"total_tokens": 50})
    router = RoutingAIProvider(
        agy_backend=_Backend(online),
        ollama_backend=_Backend(local),
        role_config=roles,
        calls=CallLog(tmp_path),
    )
    asyncio.run(router.generate(_req("gm", "gm_chat", "hello")))
    asyncio.run(router.generate(_req("flavor", "gm_commentary", "never sent")))
    router.ollama_backend = _Backend(down)
    asyncio.run(router.generate(_req("gm", "gm_chat", "again")))
    router.agy_backend = _Backend(None)
    with pytest.raises(RuntimeError):
        asyncio.run(router.generate(_req("minor", "picture_check", "pairs")))
    router.generate_image("a goblin")

    got = {c.prompt: c for c in CallLog(tmp_path).read()}
    assert set(got) == {"hello", "again", "pairs", "a goblin"}
    assert json.loads(got["hello"].answer) == {"reply": "aye"}
    assert got["hello"].usage == {"local_tokens": 397}
    assert got["again"].model == "gemini-x", "the model that answered, not the one asked first"
    assert "broken pipe" in got["pairs"].error
    assert (got["a goblin"].job, got["a goblin"].answer) == ("Drawing", "A picture of 4 KB.")


def test_log_is_bounded_and_survives_damage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(call_log, "_MAX_BYTES", 4000)
    log = CallLog(tmp_path)
    for n in range(40):
        log.add(make_call("gm", "gm_chat", f"question {n} \ud800", float(n)))
    with (tmp_path / CALLS_FILE).open("a", encoding="utf-8") as out:
        out.write('{"at": 3, "ro\n[]\n{"at": "x", "role": 1, "kind": 2}\n')
    assert (tmp_path / CALLS_FILE).stat().st_size < 4500
    calls = log.read()
    assert calls[0].prompt.startswith("question 39") and 5 < len(calls) < 40

    blocked = tmp_path / "file"
    blocked.write_text("")
    CallLog(blocked).add(calls[0])  # A folder that can't be made is no reason to stop.
    assert CallLog(blocked).read() == []


def test_older_transcripts_fill_in_what_came_before(tmp_path: Path) -> None:
    def _turn(at: str, question: str, answer: str) -> str:
        steps = (
            {"type": "USER_INPUT", "created_at": at,
             "content": f"<USER_REQUEST>\n{question}\n</USER_REQUEST>\n<ADDITIONAL_METADATA>"},
            {"type": "PLANNER_RESPONSE", "source": "MODEL", "created_at": at, "model": "gem",
             "input_tokens": 10, "output_tokens": 2,
             "tool_calls": [{"name": "finish", "args": {"reply": answer}}]},
        )  # fmt: skip
        return "".join(json.dumps(s) + "\n" for s in steps)

    folder = tmp_path / "agy_sessions"
    folder.mkdir()
    (folder / "20261231-114241_gm_chat_ded2fb5b.jsonl").write_text(
        _turn("2026-12-31T10:00:00Z", "first", "one")
        + _turn("2026-12-31T10:05:00Z", "second", "two")
        + _turn("2026-12-31T12:00:00Z", "logged too", "three"),
        encoding="utf-8",
    )
    log = CallLog(tmp_path)
    log.add(make_call("gm", "gm_chat", "logged too", 1798718400.4))
    calls = log.read()
    assert [c.prompt for c in calls] == ["logged too", "second", "first"]
    assert calls[1].role == "gm" and json.loads(calls[1].answer) == {"reply": "two"}
    assert calls[1].usage == {"input_tokens": 10, "output_tokens": 2}


def test_log_goes_to_the_graveyard_with_the_run(tmp_path: Path) -> None:
    state = new_game(InProcessRules(), seed=5)
    CallLog(tmp_path / "saves" / state.run_id).add(make_call("gm", "gm_chat", "last words", 1.0))
    dest = archive_dead_run(
        state, saves_dir=tmp_path / "saves", graveyard_dir=tmp_path / "graveyard"
    )
    assert [c.prompt for c in CallLog(dest).read()] == ["last words"]


def test_settings_open_the_log_of_the_chosen_task(tmp_path: Path) -> None:
    log = CallLog(tmp_path)
    log.add(make_call("gm", "gm_chat", "Where is the inn?", 1.0, data={"reply": "North."}))
    long = "\n".join(f"pair {n}" for n in range(60))
    log.add(make_call("minor", "picture_check", long, 2.0, data={"fits": "surely"}))

    def _show(*keys: str) -> str:
        scr = BufferScreen(100, 30, keys=["UP", "UP", "i", *keys])  # Two up: Small jobs.
        with pytest.raises(EOFError):
            run_settings_view(
                scr,
                load_settings(tmp_path / "none.json"),
                path=tmp_path / "s.json",
                local_models=[],
                calls=log,
            )
        return scr.render_text()

    listed = _show()
    assert "Small jobs: 1 job" in listed and "Chat answer" not in listed
    everything = _show("a")
    assert "Check of a picture" in everything and "Chat answer" in everything
    assert "pair 0" in _show("ENTER") and "surely" not in _show("ENTER")
    assert "surely" in _show("ENTER", "TAB")
    other = _show("a", "ENTER", "RIGHT")
    assert "Where is the inn?" in other and "North." in other
    assert "Settings" in _show("ENTER", "ESC", "ESC")
