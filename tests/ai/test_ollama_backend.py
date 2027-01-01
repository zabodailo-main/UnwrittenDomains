"""Tests for zero-dependency Ollama backend, hybrid routing, and per-aspect /model switching."""

from __future__ import annotations

import asyncio
import io
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from udom.ai.agy_info import model_context_window, model_display_name, model_quota_group
from udom.ai.budget import BudgetManager
from udom.ai.cli_backend import ImageResult
from udom.ai.ollama_backend import (
    OllamaBackend,
    RoutingAIProvider,
    _extract_json_object,
    _strip_think_blocks,
    check_ollama_health,
    pick_default_local_model,
)
from udom.ai.provider import AIRequest, AIResponse
from udom.config import ROLE_DEFAULTS, apply_hybrid_local_defaults, load_settings
from udom.engine.game import new_game
from udom.gm.chat import format_role_models
from udom.rules.client import InProcessRules
from udom.rules.laws import OPS_EFFECT_TYPES, VALUE_EFFECT_TYPES, validate_law_dict
from udom.ui.screen import BufferScreen
from udom.ui.views.gm_chat import render_gm_chat, run_gm_chat


class _FakeHTTPResponse:
    def __init__(self, body: dict[str, Any]) -> None:
        self._data = json.dumps(body).encode("utf-8")

    def read(self) -> bytes:
        return self._data

    def close(self) -> None:
        pass

    def __enter__(self) -> _FakeHTTPResponse:
        return self

    def __exit__(self, *args: object) -> None:
        pass


class _StubAgyBackend:
    def __init__(self) -> None:
        self.calls: list[AIRequest] = []
        self.cancelled = False

    async def generate(self, req: AIRequest) -> AIResponse:
        self.calls.append(req)
        return AIResponse(
            data={"reply": "from agy"},
            raw='{"reply": "from agy"}',
            model=req.model or "gemini-4-neon-medium",
            latency_s=0.05,
        )

    def generate_image(self, prompt: str, **kwargs: Any) -> ImageResult:
        return ImageResult(data=b"PNGDATA")

    def cancel(self) -> None:
        self.cancelled = True


def test_ollama_helpers_and_model_metadata(monkeypatch) -> None:
    def _ok_urlopen(req, timeout=1.0):
        assert req.full_url.endswith("/api/tags")
        return _FakeHTTPResponse({"models": [{"name": "qwen3.5:4b"}, {"name": "phi4-mini:latest"}]})

    monkeypatch.setattr(urllib.request, "urlopen", _ok_urlopen)
    ok, models, err = check_ollama_health("http://localhost:11434")
    assert ok is True and err == ""
    assert pick_default_local_model(models, "phi4-mini") == "phi4-mini:latest"
    assert pick_default_local_model(["llama3.2:3b"], "phi4-mini") == "llama3.2:3b"

    def _down_urlopen(req, timeout=1.0):
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(urllib.request, "urlopen", _down_urlopen)
    ok2, models2, err2 = check_ollama_health("http://localhost:11434")
    assert ok2 is False and models2 == [] and "connection refused" in err2

    cleaned, thought = _strip_think_blocks('<think>step 1</think>\n{"reply":"hi"}')
    assert cleaned == '{"reply":"hi"}' and thought == "step 1"
    assert _extract_json_object('Here: ```json\n{"reply": "ok"}\n```') == {"reply": "ok"}
    assert _extract_json_object('prefix {"a": 1} suffix') == {"a": 1}

    assert model_context_window("ollama:phi4-mini") == 8_192
    assert model_quota_group("ollama:phi4-mini") == ("local", "Local")
    assert model_display_name("ollama:phi4-mini") == "Local: phi4-mini"


def test_ollama_backend_generate_sessions_schema_retry_and_errors(monkeypatch) -> None:
    seen_payloads: list[dict[str, Any]] = []
    mode = {"val": "ok"}

    def _fake_urlopen(req, timeout=15.0):
        payload = json.loads(req.data.decode("utf-8"))
        seen_payloads.append(payload)
        if mode["val"] == "schema400" and isinstance(payload.get("format"), dict):
            raise urllib.error.HTTPError(
                req.full_url, 400, "Bad Request", None, io.BytesIO(b"bad schema")
            )
        if mode["val"] == "notfound":
            raise urllib.error.HTTPError(
                req.full_url, 404, "Not Found", None, io.BytesIO(b"missing")
            )
        if mode["val"] == "timeout":
            raise TimeoutError("timed out")
        return _FakeHTTPResponse(
            {
                "message": {
                    "content": '<think>quick plan</think>{"reply": "Lanterns flicker."}',
                },
                "prompt_eval_count": 42,
                "eval_count": 11,
            }
        )

    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)
    backend = OllamaBackend(host="http://localhost:11434", default_model="phi4-mini")

    req1 = AIRequest(
        role="gm",
        kind="gm_chat",
        schema_id="gm_chat",
        prompt="First turn",
        model="ollama:phi4-mini",
        conversation_id="c1",
        keep_session=True,
    )
    res1 = asyncio.run(backend.generate(req1))
    assert res1.error is None and res1.data is not None
    assert res1.data["reply"] == "Lanterns flicker."
    assert res1.data["reasoning"] == "quick plan"
    assert res1.usage == {
        "input_tokens": 42,
        "output_tokens": 11,
        "thinking_tokens": 0,
        "cache_read_tokens": 0,
        "local_tokens": 53,
    }
    assert isinstance(seen_payloads[0]["format"], dict)

    # Second turn keeps prior history in messages.
    req2 = AIRequest(
        role="gm",
        kind="gm_chat",
        schema_id="gm_chat",
        prompt="Second turn",
        model="ollama:phi4-mini",
        conversation_id="c1",
        keep_session=True,
    )
    asyncio.run(backend.generate(req2))
    assert len(seen_payloads[1]["messages"]) == 3

    # HTTP 400 with dict format retries once with format="json".
    mode["val"] = "schema400"
    res3 = asyncio.run(
        backend.generate(AIRequest(role="flavor", kind="flavor", schema_id="flavor", prompt="Hi"))
    )
    assert res3.data is not None and seen_payloads[-1]["format"] == "json"

    # HTTP 404 yields clear ollama pull hint.
    mode["val"] = "notfound"
    res4 = asyncio.run(
        backend.generate(AIRequest(role="gm", kind="gm_chat", schema_id="gm_chat", prompt="Hi"))
    )
    assert res4.data is None and "ollama pull phi4-mini" in (res4.error or "")

    # Timeout returns clean error without raising.
    mode["val"] = "timeout"
    res5 = asyncio.run(
        backend.generate(AIRequest(role="gm", kind="gm_chat", schema_id="gm_chat", prompt="Hi"))
    )
    assert res5.data is None and "timed out" in (res5.error or "")


def test_routing_provider_hybrid_fallback_and_pure_local(monkeypatch) -> None:
    def _ok_urlopen(req, timeout=15.0):
        return _FakeHTTPResponse({"message": {"content": '{"reply": "from ollama"}'}})

    monkeypatch.setattr(urllib.request, "urlopen", _ok_urlopen)
    roles = {k: dict(v) for k, v in ROLE_DEFAULTS.items()}
    roles["gm"]["model"] = "ollama:phi4-mini"
    roles["flavor"]["model"] = "ollama:qwen3.5:4b"

    agy = _StubAgyBackend()
    oll = OllamaBackend(default_model="phi4-mini", role_config=roles)
    router = RoutingAIProvider(agy_backend=agy, ollama_backend=oll, role_config=roles)

    gm_res = asyncio.run(
        router.generate(AIRequest(role="gm", kind="gm_chat", schema_id="gm_chat", prompt="hi"))
    )
    assert gm_res.data == {"reply": "from ollama"} and agy.calls == []

    gen_res = asyncio.run(
        router.generate(
            AIRequest(role="genesis", kind="genesis", schema_id="world_concept", prompt="w")
        )
    )
    assert gen_res.data == {"reply": "from agy"} and len(agy.calls) == 1
    assert router.generate_image("goblin").data == b"PNGDATA"

    # When default Ollama role fails to connect, fall back to agy fallback_model.
    def _down_urlopen(req, timeout=15.0):
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(urllib.request, "urlopen", _down_urlopen)
    fb_res = asyncio.run(
        router.generate(AIRequest(role="gm", kind="gm_chat", schema_id="gm_chat", prompt="hi"))
    )
    assert fb_res.data == {"reply": "from agy"}
    assert agy.calls[-1].model == roles["gm"]["fallback_model"]

    # Pure local mode (no agy backend): image generation reports clean error.
    local_only = RoutingAIProvider(agy_backend=None, ollama_backend=oll, role_config=roles)
    assert local_only.generate_image("goblin").data is None


def test_apply_hybrid_defaults_respects_pinned_roles(tmp_path: Path) -> None:
    settings = load_settings(tmp_path / "missing.json")
    chosen = apply_hybrid_local_defaults(settings, ["phi4-mini"], user_pinned_roles={"gm"})
    assert chosen == "ollama:phi4-mini"
    assert settings["roles"]["gm"]["model"] == ROLE_DEFAULTS["gm"]["model"]
    assert settings["roles"]["flavor"]["model"] == "ollama:phi4-mini"


def test_per_aspect_model_commands_and_local_header(monkeypatch) -> None:
    monkeypatch.setattr(
        "udom.ui.views.gm_chat.save_settings", lambda s: Path("/tmp/udom-test-settings.json")
    )
    monkeypatch.setattr(
        "udom.gm.chat.check_ollama_health",
        lambda host, timeout_s=0.6: (True, ["phi4-mini", "qwen3.5:4b"], ""),
    )
    rules = InProcessRules()
    state = new_game(rules, seed=55, offline_mode=True)
    settings = load_settings(Path("/tmp/nonexistent-udom-settings.json"))

    scr = BufferScreen(
        130,
        35,
        keys=[
            *"/model roles",
            "ENTER",
            *"/model flavor ollama:qwen3.5:4b",
            "ENTER",
            *"/model illustration ollama:phi4-mini",
            "ENTER",
            *"/model gm local",
            "ENTER",
            *"/model all agy",
            "ENTER",
            "ESC",
        ],
    )
    run_gm_chat(scr, state, rules, model="gemini-helium-low", settings=settings)
    hist = "\n".join(m["text"] for m in state.gm_chat_history)
    assert "Model routing by aspect:" in hist
    assert "Cannot assign local LLM" in hist
    assert "Switched all text aspects" in hist
    assert settings["roles"]["gm"]["model"] == ROLE_DEFAULTS["gm"]["model"]
    assert settings["roles"]["flavor"]["model"] == ROLE_DEFAULTS["flavor"]["model"]

    table = format_role_models(
        {
            **settings,
            "roles": {
                **settings["roles"],
                "gm": {"model": "ollama:phi4-mini"},
            },
        }
    )
    assert "[LOCAL] ollama:phi4-mini" in table
    assert "[AGY  ]" in table

    # Local status header replaces Gemini/Claude 5h quota bar.
    s_hdr = BufferScreen(130, 35)
    render_gm_chat(s_hdr, state, rules, model="ollama:phi4-mini", focused=True)
    assert "Local · phi4-mini" in s_hdr.render_text()


def test_local_llm_errors_surface_and_offline_ui_regex_fixed(monkeypatch) -> None:
    from udom.gm.chat import _offline_reply, send_chat_message

    rules = InProcessRules()
    state = new_game(rules, seed=77, offline_mode=False)

    # 'equipped' contains 'ui' but must NOT trigger UI_CONTROLS_SUMMARY.
    off = _offline_reply(state, "sell everything not equipped to the trader", rules)
    assert "Move: arrows" not in off["reply"]

    # Local error in send_chat_message surfaces actionable hint instead of offline fallback.
    class _FailLocalProvider:
        async def generate(self, req: AIRequest) -> AIResponse:
            return AIResponse(
                data=None,
                raw="",
                model=req.model,
                latency_s=0.01,
                error="Local model 'qwen3.5:4b' not pulled. Run: ollama pull qwen3.5:4b",
            )

    res = send_chat_message(
        state,
        "sell everything not equipped to the trader",
        rules,
        provider=_FailLocalProvider(),
        model="ollama:qwen3.5:4b",
        can_walk=True,
    )
    assert res["used_ai"] is False
    assert "Local LLM (ollama:qwen3.5:4b) failed:" in res["reply"]
    assert "Move: arrows" not in res["reply"]
    assert "local-ai --model qwen3.5:4b" in res["reply"]


def test_models_without_work_are_unloaded(monkeypatch) -> None:
    sent: list[dict[str, Any]] = []
    down = False

    def _urlopen(req, timeout=1.0):
        if req.full_url.endswith("/api/generate"):
            sent.append(json.loads(req.data))
            if down:
                raise urllib.error.URLError("down")
        return _FakeHTTPResponse({"message": {"content": '{"reply": "x"}'}})

    def _unused() -> list[str]:
        sent.clear()
        router.unload_unused()
        for thread in threading.enumerate():
            if thread.name == "udom-unload":
                thread.join(5)
        assert all(order["keep_alive"] == 0 and "prompt" not in order for order in sent)
        return [order["model"] for order in sent]

    monkeypatch.setattr(urllib.request, "urlopen", _urlopen)
    roles = {"gm": {"model": "ollama:gemma4:12b"}, "flavor": {"model": "ollama:qwen3.5:4b"}}
    backend = OllamaBackend(default_model="gemma4:12b", role_config=roles)
    router = RoutingAIProvider(
        agy_backend=_StubAgyBackend(), ollama_backend=backend, role_config=roles
    )
    for role in roles:
        asyncio.run(router.generate(AIRequest(role=role, kind="gm_chat", schema_id="", prompt="?")))
    assert _unused() == []
    roles["gm"]["model"] = "gemini-4-neon-medium"
    assert _unused() == ["gemma4:12b"]
    assert _unused() == [], "once is enough"
    sent.clear()
    down = True
    router.close()
    assert [order["model"] for order in sent] == ["qwen3.5:4b"]


def test_routing_lazy_attaches_ollama_and_parses_autopilot_sequence(monkeypatch) -> None:
    import udom.ai.ollama_backend as ob

    monkeypatch.setattr(
        ob, "ensure_local_ollama_running", lambda host, wait_s=1.5: (True, ["qwen3.5:4b"], "")
    )
    auto_payload = {
        "reply": "Selling spare gear.",
        "autopilot": {
            "action": "sequence",
            "actions": [
                {"action": "sell", "target": 2, "item_id": 10},
                {"action": "sell", "target": 2, "item_id": 11},
            ],
        },
    }
    seen: list[dict[str, Any]] = []

    def _fake_urlopen(req, timeout=15.0):
        seen.append(json.loads(req.data.decode("utf-8")))
        return _FakeHTTPResponse({"message": {"content": json.dumps(auto_payload)}})

    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)

    router = RoutingAIProvider(
        agy_backend=_StubAgyBackend(),
        ollama_backend=None,
        local_settings={"host": "http://localhost:11434", "model": "qwen3.5:4b"},
    )
    res = asyncio.run(
        router.generate(
            AIRequest(
                role="gm",
                kind="gm_chat",
                schema_id="gm_chat",
                prompt="sell everything not equipped to the trader",
                model="ollama:qwen3.5:4b",
            )
        )
    )
    assert res.error is None and res.data is not None
    assert res.data["autopilot"]["action"] == "sequence"
    assert len(res.data["autopilot"]["actions"]) == 2
    assert seen[0]["options"]["num_predict"] == 1536
    assert router.ollama_backend is not None


@pytest.mark.parametrize(
    ("content", "reply"),
    [
        ('{"reply": "Go north, \\"friend\\".", "autopilot":' + " \n" * 700, 'Go north, "friend".'),
        ('{"reply": "Go north.",', "Go north."),
        ('{"reply": "I sell it.", "autopilot": {"action": "sell", "target":', None),
        ('{"reply": "Go no', None),
    ],
)
def test_finished_reply_survives_when_the_model_never_ends_its_json(
    monkeypatch, content: str, reply: str | None
) -> None:
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda req, timeout=15.0: _FakeHTTPResponse({"message": {"content": content}}),
    )
    backend = OllamaBackend(host="http://localhost:11434", default_model="gemma4:12b")
    res = asyncio.run(
        backend.generate(
            AIRequest(role="gm", kind="gm_chat", schema_id="gm_chat", prompt="Where to?")
        )
    )
    if reply is None:
        assert res.data is None and res.error
    else:
        assert res.data == {"reply": reply} and res.error is None


def test_ollama_env_enables_linux_igpu_with_override(monkeypatch) -> None:
    import udom.ai.ollama_backend as ob

    monkeypatch.setattr(ob.sys, "platform", "linux")
    monkeypatch.delenv("OLLAMA_IGPU_ENABLE", raising=False)
    assert ob._ollama_env()["OLLAMA_IGPU_ENABLE"] == "1"

    monkeypatch.setenv("OLLAMA_IGPU_ENABLE", "0")
    assert ob._ollama_env()["OLLAMA_IGPU_ENABLE"] == "0"


def test_local_compact_context_and_timeout_and_stale_budget_header() -> None:
    from udom.gm.chat import (
        _compact_context,
        estimate_context_tokens,
        pack_chat_context,
        send_chat_message,
    )

    rules = InProcessRules()
    state = new_game(rules, seed=88, offline_mode=False)
    ctx = pack_chat_context(state, rules, god_mode=False)
    ctx["in_sight"] = [{"id": 9, "kind": "stairs", "pos": [5, 5]}]
    ctx["nearby_merchants"] = [{"id": 12, "name": "Harlan", "stock": []}]
    compact = _compact_context(state, ctx)

    assert "visible_tiles" not in compact
    assert "pantheon" not in compact
    assert "in_sight" in compact and "nearby_merchants" in compact
    assert "ability_defs" in compact and "pantheon_status" in compact
    if compact.get("inventory"):
        assert compact["inventory"][0].startswith(f"{ctx['inventory'][0]['id']}: ")
    full_est = estimate_context_tokens(ctx)
    compact_est = estimate_context_tokens(compact)
    assert compact_est < full_est
    assert compact_est < 2500

    # Local send_chat_message uses keep_session=False and shows timeout-specific message.
    seen_reqs: list[AIRequest] = []

    class _TimeoutLocalProvider:
        async def generate(self, req: AIRequest) -> AIResponse:
            seen_reqs.append(req)
            return AIResponse(
                data=None,
                raw="",
                model=req.model,
                latency_s=45.0,
                error="Ollama request failed: timed out",
            )

    res = send_chat_message(
        state,
        "enter the dungeon north from you",
        rules,
        provider=_TimeoutLocalProvider(),
        model="ollama:phi4-mini:latest",
        can_walk=True,
    )
    assert seen_reqs and seen_reqs[0].keep_session is False
    assert seen_reqs[0].conversation_id is None
    assert "timed out" in res["reply"].lower()
    assert "install/pull" not in res["reply"].lower()

    # Switching to local must NOT show stale cloud budget.last_usage (ctx 100% 0).
    budget = BudgetManager()
    budget.last_usage = {"input_tokens": 120_000, "output_tokens": 500}
    state.gm_last_usage = {}
    scr = BufferScreen(130, 35)
    render_gm_chat(
        scr,
        state,
        rules,
        budget=budget,
        model="ollama:phi4-mini:latest",
        focused=True,
    )
    rendered = scr.render_text()
    assert "100% 0" not in rendered
    assert "Local · phi4-mini:latest" in rendered


@pytest.mark.parametrize("size", [(160, 40), (110, 35), (80, 40)])
def test_header_of_a_local_gm_counts_local_and_online_tokens(size: tuple[int, int]) -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=99, offline_mode=False)
    budget = BudgetManager()
    budget.record("gm", {"input_tokens": 3738, "output_tokens": 106, "local_tokens": 3844})
    budget.record("illustration", {"total_tokens": 51893, "cache_read_tokens": 57488})
    budget = BudgetManager.from_dict(budget.to_dict())
    assert budget.total_tokens_all() == 51893
    assert budget.total_local_tokens_all() == 3844
    buckets = {"gemini-5h": {"remaining_fraction": 0.97}, "credits": {"enabled": False}}

    def _text(model: str) -> str:
        scr = BufferScreen(*size)
        render_gm_chat(scr, state, rules, budget=budget, model=model, usage_buckets=buckets)
        return scr.render_text()

    local = _text("ollama:phi4-mini:latest")
    assert "phi4-mini:latest · 3.8k tokens" in local
    assert "Online 52k tokens" in local and "97%" in local
    assert "Online" not in _text("gemini-4-neon-medium")
    budget.reset_counters("gm")
    assert budget.total_local_tokens_all() == 0


def test_local_prompt_fewshot_and_fake_action_safeguard() -> None:
    from udom.gm.chat import send_chat_message

    rules = InProcessRules()
    state = new_game(rules, seed=99, offline_mode=False)
    state.god_mode = False
    seen_prompts: list[str] = []

    class _FakeActionLocalProvider:
        async def generate(self, req: AIRequest) -> AIResponse:
            seen_prompts.append(req.prompt)
            return AIResponse(
                data={"reply": "You descend into a dark, narrow passage."},
                raw='{"reply": "You descend into a dark, narrow passage."}',
                model=req.model,
                latency_s=0.5,
            )

    res = send_chat_message(
        state,
        "dive into the dungeon nearby",
        rules,
        provider=_FakeActionLocalProvider(),
        model="ollama:phi4-mini:latest",
        can_walk=True,
    )
    assert seen_prompts
    prompt = seen_prompts[-1]  # After the action-only call, which found nothing.
    assert "CRITICAL RULE:" in prompt
    assert "transform_terrain" not in prompt
    assert '"autopilot": {"action": "descend"}' in prompt
    assert "your hero did not move" in res["reply"].lower()


def test_ollama_cancel_aborts_inflight_http_and_resets() -> None:
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    entered = threading.Event()
    release = threading.Event()
    block_next = {"val": True}

    class _Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or "0")
            if length:
                self.rfile.read(length)
            if block_next["val"]:
                entered.set()
                release.wait(timeout=10.0)
            body = json.dumps({"message": {"content": '{"reply": "ok"}'}}).encode("utf-8")
            try:
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except OSError:
                pass

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()
    try:
        backend = OllamaBackend(
            host=f"http://127.0.0.1:{port}",
            default_model="phi4-mini",
            timeout_s=10.0,
        )
        req = AIRequest(
            role="gm",
            kind="gm_chat",
            schema_id="gm_chat",
            prompt="hello",
            max_latency_s=10.0,
        )
        box: dict[str, AIResponse] = {}

        def _worker() -> None:
            box["resp"] = asyncio.run(backend.generate(req))

        t0 = time.monotonic()
        worker = threading.Thread(target=_worker, daemon=True)
        worker.start()
        assert entered.wait(timeout=2.0)
        backend.cancel()
        worker.join(timeout=1.5)
        elapsed = time.monotonic() - t0
        assert not worker.is_alive()
        assert elapsed < 1.5
        assert box["resp"].error == "Cancelled"

        # Remains cancelled until reset_cancel() is called.
        still_cancelled = asyncio.run(backend.generate(req))
        assert still_cancelled.error == "Cancelled"
        assert still_cancelled.latency_s == 0.0

        # Succeeds again after reset_cancel().
        block_next["val"] = False
        backend.reset_cancel()
        recovered = asyncio.run(backend.generate(req))
        assert recovered.error is None
        assert recovered.data == {"reply": "ok"}
    finally:
        release.set()
        server.shutdown()
        server.server_close()


def test_background_generate_does_not_hang_process_exit() -> None:
    import subprocess
    import sys
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    release = threading.Event()

    class _BlockedHandler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or "0")
            if length:
                self.rfile.read(length)
            release.wait(timeout=10.0)

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), _BlockedHandler)
    port = server.server_address[1]
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()
    script = f"""
import asyncio
import subprocess
import threading
import time
from udom.ai.cli_backend import CliBackend
from udom.ai.ollama_backend import OllamaBackend
from udom.ai.provider import AIRequest

started_ollama = threading.Event()
started_cli = threading.Event()

def _run_ollama():
    started_ollama.set()
    backend = OllamaBackend(
        host="http://127.0.0.1:{port}", default_model="phi4-mini", timeout_s=10.0
    )
    req = AIRequest(
        role="flavor",
        kind="weapon_hands",
        schema_id="weapon_hands",
        prompt="hi",
        max_latency_s=10.0,
    )
    asyncio.run(backend.generate(req))

def _slow_runner(*args, **kwargs):
    started_cli.set()
    time.sleep(10.0)
    return subprocess.CompletedProcess(args[0], 0, stdout="{{}}", stderr="")

def _run_cli():
    backend = CliBackend(runner=_slow_runner, max_retries=0)
    req = AIRequest(
        role="flavor",
        kind="weapon_hands",
        schema_id="weapon_hands",
        prompt="hi",
        max_latency_s=10.0,
    )
    asyncio.run(backend.generate(req))

threading.Thread(target=_run_ollama, daemon=True).start()
threading.Thread(target=_run_cli, daemon=True).start()
started_ollama.wait(1.0)
started_cli.wait(1.0)
time.sleep(0.15)
"""
    try:
        t0 = time.monotonic()
        proc = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            timeout=2.0,
        )
        elapsed = time.monotonic() - t0
        assert proc.returncode == 0, proc.stderr
        assert elapsed < 2.0
    finally:
        release.set()
        server.shutdown()
        server.server_close()


def test_a_law_can_not_leave_out_a_field_of_its_effect() -> None:
    """Every form that the local model may fill in is a valid effect."""
    schema = OllamaBackend()._load_format_schema("law_patch")
    forms = schema["properties"]["rules"]["items"]["properties"]["effect"]["anyOf"]
    samples = {"who": "actor", "amount": 2, "delta": 2, "turns": 2, "factor": 1.5, "status_dmg": 1}
    hooks = {
        "add_value": "speed",
        "mult_value": "speed",
        "skill_bonus": "skill_check",
        "derive_add": "derive",
    }
    seen = set()
    for form in forms:
        etype = form["properties"]["type"]["enum"][0]
        seen.add(etype)
        effect = {k: samples.get(k, "hp") for k in form["required"]} | {"type": etype}
        rule = {"hook": hooks.get(etype, "melee"), "effect": effect}
        law = {"id": "a", "title": "A", "text": "A", "mechanics": "A", "rules": [rule]}
        assert validate_law_dict(law) == [], etype
    assert seen == OPS_EFFECT_TYPES | VALUE_EFFECT_TYPES
