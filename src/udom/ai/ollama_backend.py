"""Zero-dependency Ollama REST backend and hybrid ``RoutingAIProvider``."""

from __future__ import annotations

import copy
import http.client
import io
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Any

from udom.ai.call_log import CallLog, make_call
from udom.ai.cli_backend import ImageResult
from udom.ai.language import longer_answer
from udom.ai.provider import MODEL_OFF, AIRequest, AIResponse, run_in_daemon_thread
from udom.ai.schemas import load_schema
from udom.config import DEFAULT_LOCAL_MODEL, ROLE_DEFAULTS

_DEFAULT_URLOPEN = urllib.request.urlopen

LOCAL_PREFIX = "ollama:"
DEFAULT_LOCAL_HOST = "http://localhost:11434"
DEFAULT_LOCAL_MODELS: tuple[str, ...] = (DEFAULT_LOCAL_MODEL, "phi4-mini", "gemma4:12b")
DEFAULT_LOCAL_CTX = 8192
# The first start after an install took over 8 seconds on an M3 Pro, mostly to detect the GPU.
SETUP_START_WAIT_S = 30.0
IMAGE_ROLES: frozenset[str] = frozenset({"illustration"})
TEXT_ROLES: tuple[str, ...] = tuple(r for r in ROLE_DEFAULTS if r not in IMAGE_ROLES)
_MAX_SESSION_MESSAGES = 10
_OFF_ERROR = "AI is switched off for this task. Change it in Settings (=)."
_THINK_RE = re.compile(r"<think>(.*?)</think>", re.DOTALL | re.IGNORECASE)
_DANGLING_KEY_RE = re.compile(r',\s*(?:"\w*"\s*:?)?$')
_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)

_ROLE_NUM_PREDICT: dict[str, int] = {
    "flavor": 160,
    "gm": 1536,
    "autopilot": 1536,
    "law_patch": 768,
    "genesis": 3500,
}
# Local models are slower than the online ones that the limits of the requests are made for.
# The requests for a new world also wait for each other.
_ROLE_TIMEOUT_S: dict[str, float] = {"genesis": 900.0, "law_patch": 180.0}
# Gemma never ends the drawings of a theme without these limits.
_THEME_LIMITS: dict[str, dict[str, Any]] = {
    "name": {"maxLength": 20},
    "band": {"maxLength": 32},
    "side": {"maxLength": 12},
    "crest": {
        "minItems": 2,
        "maxItems": 4,
        "items": {
            "type": "array",
            "minItems": 3,
            "maxItems": 3,
            "items": {"type": "string", "maxLength": 30},
        },
    },
    "hud": {"minItems": 3, "maxItems": 6, "items": {"type": "string", "maxLength": 8}},
}
# The same goes for the lists of a world's places: how many entries, and how long each may be.
_PLACE_LIMITS: dict[str, tuple[int, int]] = {
    "towns": (16, 28),
    "dungeons": (16, 28),
    "regions": (16, 28),
    "first_names": (16, 16),
    "town_roles": (3, 20),
    "town_feelings": (4, 120),
    "dungeon_feelings": (4, 120),
    "wild_feelings": (4, 120),
    "sights": (24, 120),
}
_SENSE_LIMITS = (3, 80)
# Ollama makes a model write the fields in the order of the schema. If one is skipped, there is
# no way back, so each effect gets a form of its own with only its fields, all required.
_EFFECT_FIELDS: dict[str, tuple[str, ...]] = {
    "damage": ("who", "amount", "kind"),
    "heal": ("who", "stat", "amount"),
    "mod_stat": ("who", "stat", "delta"),
    "add_status": ("who", "status_id", "turns", "status_dmg"),
    "remove_status": ("who", "status_id"),
    "grant_xp": ("who", "amount"),
    "message": ("text",),
    "add_value": ("delta",),
    "mult_value": ("factor",),
    "skill_bonus": ("delta",),
    "derive_add": ("key", "delta"),
}
_KIND_NUM_PREDICT: dict[str, int] = {"epilogue": 512, "luck_tricks": 1200}
# The context window has to hold the prompt next to the longest answer.
_PROMPT_ROOM = 4096


def is_local_model(model_id: str | None) -> bool:
    """Return ``True`` when ``model_id`` targets the local Ollama backend."""
    return bool(model_id) and str(model_id).lower().startswith(LOCAL_PREFIX)


def strip_local_prefix(model_id: str) -> str:
    """Return the bare Ollama model tag without ``ollama:``."""
    raw = str(model_id or "").strip()
    if raw.lower().startswith(LOCAL_PREFIX):
        return raw[len(LOCAL_PREFIX) :].strip()
    return raw


def format_local_model_id(tag: str) -> str:
    """Normalize an Ollama model tag into a canonical ``ollama:<tag>`` model id."""
    bare = strip_local_prefix(tag)
    return f"{LOCAL_PREFIX}{bare}"


def check_ollama_health(
    host: str = DEFAULT_LOCAL_HOST,
    *,
    timeout_s: float = 1.2,
) -> tuple[bool, list[str], str]:
    """Check whether Ollama is reachable at ``host`` and list pulled model tags."""
    url = f"{host.rstrip('/')}/api/tags"
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=max(0.2, float(timeout_s))) as resp:
            body = resp.read().decode("utf-8", errors="replace")
        payload = json.loads(body) if body else {}
        models_raw = payload.get("models") if isinstance(payload, dict) else []
        names: list[str] = []
        if isinstance(models_raw, list):
            for entry in models_raw:
                if isinstance(entry, dict) and entry.get("name"):
                    names.append(str(entry["name"]))
        return True, names, ""
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return False, [], str(exc)


def is_localhost_url(host: str) -> bool:
    """Return ``True`` when ``host`` points to the local machine."""
    try:
        parsed = urllib.parse.urlparse(host if "://" in host else f"http://{host}")
        hostname = (parsed.hostname or "").lower()
    except ValueError:
        return False
    return hostname in ("localhost", "127.0.0.1", "::1")


def find_ollama_bin() -> str | None:
    """Return the path to the ``ollama`` executable across Linux, SteamOS, and macOS."""
    found = shutil.which("ollama")
    if found:
        return found
    candidates = [os.path.expanduser("~/.local/bin/ollama")]
    if sys.platform == "darwin":
        candidates.extend(
            (
                "/opt/homebrew/bin/ollama",
                "/usr/local/bin/ollama",
                "/Applications/Ollama.app/Contents/Resources/ollama",
            )
        )
    for path in candidates:
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


def _ollama_env() -> dict[str, str]:
    """Build subprocess environment with local bin and library paths for macOS/Linux."""
    env = dict(os.environ)
    extra_bins = [os.path.expanduser("~/.local/bin")]
    if sys.platform == "darwin":
        extra_bins.extend(("/opt/homebrew/bin", "/usr/local/bin"))
    cur_path = env.get("PATH", "")
    prefix = os.pathsep.join(extra_bins)
    env["PATH"] = f"{prefix}{os.pathsep}{cur_path}" if cur_path else prefix
    local_lib_dir = os.path.expanduser("~/.local/lib/ollama")
    if os.path.isdir(local_lib_dir):
        lib_var = "DYLD_LIBRARY_PATH" if sys.platform == "darwin" else "LD_LIBRARY_PATH"
        prev_lib = env.get(lib_var, "")
        env[lib_var] = f"{local_lib_dir}{os.pathsep}{prev_lib}" if prev_lib else local_lib_dir
    if sys.platform.startswith("linux"):
        # Enable Steam Deck / Linux Vulkan iGPU instead of dropping to slow CPU inference.
        env.setdefault("OLLAMA_IGPU_ENABLE", "1")
    return env


def ollama_log_path() -> Path:
    """Return the path to the local Ollama server log file written by ``udom``."""
    return Path(tempfile.gettempdir()) / "udom-ollama.log"


def find_local_ollama_serve_pids() -> list[int]:
    """Return PIDs of local ``ollama serve`` processes owned by the current user (Linux)."""
    if not sys.platform.startswith("linux"):
        return []
    proc_root = Path("/proc")
    if not proc_root.is_dir():
        return []
    uid = os.getuid() if hasattr(os, "getuid") else -1
    my_pid = os.getpid()
    found: list[int] = []
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid == my_pid:
            continue
        try:
            if uid >= 0 and entry.stat().st_uid != uid:
                continue
            raw_cmd = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        parts = [p.decode("utf-8", errors="ignore") for p in raw_cmd.split(b"\x00") if p]
        if len(parts) < 2:
            continue
        exe_name = os.path.basename(parts[0]).lower()
        if exe_name == "ollama" and "serve" in parts[1:]:
            found.append(pid)
    return sorted(found)


def _latest_ollama_log_section(log_path: Path) -> str:
    try:
        text = log_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    marker = 'msg="server config"'
    idx = text.rfind(marker)
    if idx >= 0:
        return text[idx:]
    return text[-8192:]


def _has_dri_render_node() -> bool:
    dri = Path("/dev/dri")
    if not dri.is_dir():
        return False
    try:
        return any(p.name.startswith("renderD") for p in dri.iterdir())
    except OSError:
        return False


def inspect_local_ollama_igpu(log_path: Path | None = None) -> tuple[bool, str]:
    """Return ``(needs_restart, reason)`` if Linux Ollama dropped Vulkan iGPU acceleration."""
    if not sys.platform.startswith("linux"):
        return False, ""
    if os.environ.get("OLLAMA_IGPU_ENABLE") == "0":
        return False, ""

    target_log = log_path if log_path is not None else ollama_log_path()
    latest = _latest_ollama_log_section(target_log)
    dropped_in_log = "dropping integrated gpu" in latest.lower()

    pids = find_local_ollama_serve_pids()
    if pids:
        missing_env = False
        for pid in pids:
            try:
                raw_env = (Path("/proc") / str(pid) / "environ").read_bytes()
            except OSError:
                continue
            env_entries = raw_env.split(b"\x00")
            if b"OLLAMA_IGPU_ENABLE=1" not in env_entries:
                missing_env = True
                break
        if missing_env and (dropped_in_log or _has_dri_render_node()):
            return (
                True,
                "Running Ollama server dropped the integrated Vulkan GPU "
                "(missing OLLAMA_IGPU_ENABLE=1).",
            )

    if dropped_in_log:
        return (
            True,
            "Ollama log shows integrated Vulkan GPU was dropped "
            "(OLLAMA_IGPU_ENABLE=1 not active).",
        )
    return False, ""


def _spawn_ollama_serve(
    ollama_bin: str,
    *,
    env_overrides: Mapping[str, str] | None = None,
    truncate_log: bool = False,
) -> tuple[bool, str]:
    env = _ollama_env()
    if env_overrides:
        for key, val in env_overrides.items():
            env[str(key)] = str(val)
    log_path = ollama_log_path()
    mode = "wb" if truncate_log else "ab"
    try:
        with open(log_path, mode) as log_fh:
            subprocess.Popen(
                [ollama_bin, "serve"],
                stdin=subprocess.DEVNULL,
                stdout=log_fh,
                stderr=log_fh,
                start_new_session=True,
                env=env,
            )
    except OSError as exc:
        return False, str(exc)
    return True, ""


def ensure_local_ollama_running(
    host: str = DEFAULT_LOCAL_HOST,
    *,
    wait_s: float = 2.5,
    env_overrides: Mapping[str, str] | None = None,
) -> tuple[bool, list[str], str]:
    """Ensure local Ollama daemon is reachable; auto-start ``ollama serve`` on localhost."""
    ok, models, err = check_ollama_health(host, timeout_s=0.8)
    if ok:
        return True, models, ""
    if not is_localhost_url(host):
        return False, [], err
    ollama_bin = find_ollama_bin()
    if not ollama_bin:
        return False, [], "ollama not installed"

    spawned, spawn_err = _spawn_ollama_serve(ollama_bin, env_overrides=env_overrides)
    if not spawned:
        return False, [], spawn_err

    deadline = time.monotonic() + max(0.5, float(wait_s))
    last_err = err
    while time.monotonic() < deadline:
        time.sleep(0.25)
        ok, models, last_err = check_ollama_health(host, timeout_s=0.4)
        if ok:
            return True, models, ""
    return False, [], last_err or "ollama serve did not become ready in time"


def restart_local_ollama(
    host: str = DEFAULT_LOCAL_HOST,
    *,
    env_overrides: Mapping[str, str] | None = None,
    wait_s: float = 5.0,
) -> tuple[bool, list[str], str]:
    """Stop local ``ollama serve`` PIDs and relaunch cleanly with ``env_overrides``."""
    if not is_localhost_url(host):
        return False, [], "Cannot restart remote Ollama host."
    ollama_bin = find_ollama_bin()
    if not ollama_bin:
        return False, [], "ollama not installed"

    pids = find_local_ollama_serve_pids()
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass

    stop_deadline = time.monotonic() + 3.5
    alive = list(pids)
    while alive and time.monotonic() < stop_deadline:
        next_alive: list[int] = []
        for pid in alive:
            try:
                os.kill(pid, 0)
                next_alive.append(pid)
            except OSError:
                pass
        alive = next_alive
        if alive:
            time.sleep(0.15)
    for pid in alive:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    if pids:
        time.sleep(0.25)

    spawned, spawn_err = _spawn_ollama_serve(
        ollama_bin, env_overrides=env_overrides, truncate_log=True
    )
    if not spawned:
        return False, [], spawn_err

    deadline = time.monotonic() + max(1.0, float(wait_s))
    last_err = "ollama serve did not become ready after restart"
    while time.monotonic() < deadline:
        time.sleep(0.25)
        ok, models, last_err = check_ollama_health(host, timeout_s=0.5)
        if ok:
            return True, models, ""
    return False, [], last_err


def _match_tag(available: Sequence[str], target: str) -> str | None:
    low = target.lower()
    for name in available:
        nl = name.lower()
        if nl == low or nl == f"{low}:latest" or nl.split(":", 1)[0] == low:
            return name
    return None


def pick_default_local_model(
    available: Sequence[str],
    preferred: str = DEFAULT_LOCAL_MODEL,
) -> str:
    """Pick the best pulled model matching ``preferred``, ``DEFAULT_LOCAL_MODELS``, or first."""
    if not available:
        return preferred
    hit = _match_tag(available, preferred)
    if hit is not None:
        return hit
    for cand in DEFAULT_LOCAL_MODELS:
        hit = _match_tag(available, cand)
        if hit is not None:
            return hit
    return str(available[0])


def list_local_model_catalog(
    host: str = DEFAULT_LOCAL_HOST,
    *,
    preferred: str = DEFAULT_LOCAL_MODEL,
    timeout_s: float = 1.0,
) -> list[tuple[str, str]]:
    """Return ``(model_id, label)`` entries for pulled Ollama models or suggested tags."""
    ok, models, _ = check_ollama_health(host, timeout_s=timeout_s)
    if ok and models:
        return [(format_local_model_id(m), f"Local: {m}") for m in models]
    suggested = (preferred, *(m for m in DEFAULT_LOCAL_MODELS if m != preferred))
    return [(format_local_model_id(m), f"Local: {m} (pull)") for m in suggested]


def _strip_think_blocks(text: str) -> tuple[str, str]:
    """Remove ``<think>...</think>`` sections and return ``(cleaned, thinking)``."""
    thoughts = [m.group(1).strip() for m in _THINK_RE.finditer(text) if m.group(1).strip()]
    cleaned = _THINK_RE.sub("", text).strip()
    return cleaned, "\n".join(thoughts)


def _extract_json_object(text: str) -> dict[str, Any] | None:
    """Parse a JSON object directly, from a fenced code block, or outermost braces."""
    raw = text.strip()
    if not raw:
        return None
    for candidate in (raw,):
        try:
            obj = json.loads(candidate)
            if isinstance(obj, dict):
                return obj
        except ValueError:
            pass
    for match in _FENCE_RE.finditer(raw):
        block = match.group(1).strip()
        try:
            obj = json.loads(block)
            if isinstance(obj, dict):
                return obj
        except ValueError:
            continue
    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end > start:
        try:
            obj = json.loads(raw[start : end + 1])
            if isinstance(obj, dict):
                return obj
        except ValueError:
            return None
    return None


def _close_cut_off_object(text: str) -> dict[str, Any] | None:
    """Read an object that ended before its next value began.

    A value that was cut off halfway, such as an order, still counts as broken.
    """
    try:
        obj = json.loads(_DANGLING_KEY_RE.sub("", text.rstrip()) + "}")
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def _is_connection_error(err: str | None) -> bool:
    if not err:
        return False
    low = err.lower()
    return any(
        tok in low
        for tok in (
            "connection refused",
            "failed to connect",
            "urlopen error",
            "name or service not known",
            "network is unreachable",
            "timed out",
            "timeout",
            "not pulled",
        )
    )


def _with_place_limits(schema: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of the schema for places in which every list comes to an end."""
    out = copy.deepcopy(schema)
    places = out["properties"]["places"]["properties"]
    lists = [(places[name], limits) for name, limits in _PLACE_LIMITS.items()]
    lists += [(part, _SENSE_LIMITS) for part in places["senses"]["properties"].values()]
    for part, (most, longest) in lists:
        part.update(maxItems=most, items={"type": "string", "maxLength": longest})
    return out


def _with_effect_forms(schema: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of a law's schema in which each effect has its own required fields."""
    out = copy.deepcopy(schema)
    rule = out["properties"]["rules"]["items"]["properties"]
    fields = rule["effect"]["properties"]
    rule["effect"] = {
        "anyOf": [
            {
                "type": "object",
                "properties": {
                    "type": {"type": "string", "enum": [etype]},
                    **{name: fields[name] for name in names},
                },
                "required": ["type", *names],
                "additionalProperties": False,
            }
            for etype, names in _EFFECT_FIELDS.items()
        ]
    }
    return out


class OllamaBackend:
    """``AIProvider`` calling Ollama's ``/api/chat`` REST endpoint using stdlib urllib."""

    def __init__(
        self,
        *,
        host: str = DEFAULT_LOCAL_HOST,
        default_model: str = DEFAULT_LOCAL_MODEL,
        role_config: Mapping[str, Mapping[str, Any]] | None = None,
        timeout_s: float = 15.0,
        num_ctx: int = DEFAULT_LOCAL_CTX,
        temperature: float = 0.7,
        keep_alive: str = "5m",
    ) -> None:
        self.host = host.rstrip("/")
        self.default_model = strip_local_prefix(default_model) or DEFAULT_LOCAL_MODEL
        self.role_config = dict(role_config or {})
        self.timeout_s = max(1.0, float(timeout_s))
        self.num_ctx = max(1024, int(num_ctx))
        self.temperature = float(temperature)
        self.keep_alive = keep_alive
        self._sessions: dict[str, list[dict[str, str]]] = {}
        self._loaded: set[str] = set()  # The models that this game has asked for an answer.
        self._lock = threading.Lock()
        self._cancel_event = threading.Event()
        self._active_resp: Any = None
        self._active_conns: set[http.client.HTTPConnection] = set()

    def cancel(self) -> None:
        """Signal any in-flight Ollama request to abort."""
        self._cancel_event.set()
        with self._lock:
            resp = self._active_resp
            self._active_resp = None
            conns = list(self._active_conns)
            self._active_conns.clear()
        for conn in conns:
            sock = conn.sock
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            try:
                conn.close()
            except OSError:
                pass
        if resp is not None:
            try:
                resp.close()
            except OSError:
                pass

    def unload(self, keep: Collection[str] = (), timeout_s: float = 2.0) -> None:
        """Let Ollama free the memory of the models this game has used, except for ``keep``."""
        with self._lock:
            tags = self._loaded.difference(keep)
            self._loaded -= tags
        for tag in sorted(tags):
            request = urllib.request.Request(
                f"{self.host}/api/generate",
                data=json.dumps({"model": tag, "keep_alive": 0}).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(request, timeout=timeout_s) as resp:
                    resp.read()
            except (http.client.HTTPException, OSError, ValueError):
                pass  # It unloads after ``keep_alive`` anyway.

    def reset_cancel(self) -> None:
        """Clear the cancel flag before starting a new request."""
        self._cancel_event.clear()

    def _resolve_tag(self, req: AIRequest) -> str:
        if req.model:
            return strip_local_prefix(req.model)
        rcfg = self.role_config.get(req.role) or {}
        rm = str(rcfg.get("model") or "")
        if is_local_model(rm):
            return strip_local_prefix(rm)
        return self.default_model

    def _load_format_schema(self, schema_id: str) -> dict[str, Any] | str:
        if not schema_id:
            return "json"
        try:
            schema = load_schema(schema_id)
            if isinstance(schema, dict) and schema:
                if schema_id == "visual_theme":
                    fields = {k: {**v, **_THEME_LIMITS.get(k, {})}
                              for k, v in schema["properties"].items()}
                    return {**schema, "properties": fields}
                if schema_id == "content_places":
                    return _with_place_limits(schema)
                if schema_id == "law_patch":
                    return _with_effect_forms(schema)
                return schema
        except (OSError, ValueError):
            pass
        return "json"

    def _post_chat(
        self,
        payload: dict[str, Any],
        timeout_s: float,
    ) -> dict[str, Any]:
        url = f"{self.host}/api/chat"
        data = json.dumps(payload).encode("utf-8")
        if urllib.request.urlopen is not _DEFAULT_URLOPEN:
            http_req = urllib.request.Request(
                url,
                data=data,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(http_req, timeout=timeout_s) as resp:
                with self._lock:
                    self._active_resp = resp
                try:
                    raw = resp.read().decode("utf-8", errors="replace")
                finally:
                    with self._lock:
                        if self._active_resp is resp:
                            self._active_resp = None
            parsed = json.loads(raw) if raw else {}
            return parsed if isinstance(parsed, dict) else {}

        parts = urllib.parse.urlsplit(url)
        host = parts.hostname or "localhost"
        port = parts.port
        path = parts.path or "/"
        if parts.query:
            path = f"{path}?{parts.query}"
        conn_cls = (
            http.client.HTTPSConnection
            if parts.scheme.lower() == "https"
            else http.client.HTTPConnection
        )
        conn = conn_cls(host, port=port, timeout=timeout_s)
        with self._lock:
            if self._cancel_event.is_set():
                raise OSError("Cancelled")
            self._active_conns.add(conn)
        try:
            conn.connect()
            if self._cancel_event.is_set():
                raise OSError("Cancelled")
            conn.request(
                "POST",
                path,
                body=data,
                headers={"Content-Type": "application/json"},
            )
            resp = conn.getresponse()
            raw_bytes = resp.read()
            if resp.status >= 400:
                raise urllib.error.HTTPError(
                    url, resp.status, resp.reason, None, io.BytesIO(raw_bytes)
                )
        finally:
            with self._lock:
                self._active_conns.discard(conn)
            try:
                conn.close()
            except OSError:
                pass
        raw = raw_bytes.decode("utf-8", errors="replace")
        parsed = json.loads(raw) if raw else {}
        return parsed if isinstance(parsed, dict) else {}

    def _generate_sync(self, req: AIRequest) -> AIResponse:
        t0 = time.monotonic()
        tag = self._resolve_tag(req)
        model_id = format_local_model_id(tag)
        conv_id = req.conversation_id or (uuid.uuid4().hex[:12] if req.keep_session else None)
        if self._cancel_event.is_set():
            return AIResponse(
                data=None,
                raw="",
                model=model_id,
                latency_s=0.0,
                error="Cancelled",
                conversation_id=conv_id,
            )

        with self._lock:
            history = (
                list(self._sessions.get(conv_id, ()))
                if (req.keep_session and conv_id)
                else []
            )
        messages: list[dict[str, str]] = [*history, {"role": "user", "content": req.prompt}]
        fmt: dict[str, Any] | str = self._load_format_schema(req.schema_id)
        num_predict = longer_answer(
            _KIND_NUM_PREDICT.get(req.kind) or _ROLE_NUM_PREDICT.get(req.role, 1024)
        )
        timeout_s = max(
            self.timeout_s,
            float(req.max_latency_s or self.timeout_s),
            _ROLE_TIMEOUT_S.get(req.role, 0.0),
        )

        payload: dict[str, Any] = {
            "model": tag,
            "messages": messages,
            "stream": False,
            # Qwen would spend all its tokens on thinking and leave no answer.
            "think": False,
            "format": fmt,
            "keep_alive": self.keep_alive,
            "options": {
                # Orders to the GM must come out the same way each time.
                "temperature": 0.2 if req.kind in ("gm_chat", "gm_order") else self.temperature,
                "num_ctx": max(self.num_ctx, num_predict + _PROMPT_ROOM),
                "num_predict": num_predict,
                # Gemma may write blank lines without end instead of closing its JSON.
                "stop": ["\n  \n  \n", "\n\n\n"],
            },
        }

        with self._lock:
            self._loaded.add(tag)
        try:
            try:
                res = self._post_chat(payload, timeout_s)
            except urllib.error.HTTPError as exc:
                if exc.code == 400 and isinstance(fmt, dict):
                    payload["format"] = "json"
                    res = self._post_chat(payload, timeout_s)
                else:
                    raise
        except urllib.error.HTTPError as exc:
            dt = time.monotonic() - t0
            if exc.code == 404:
                return AIResponse(
                    data=None,
                    raw="",
                    model=model_id,
                    latency_s=dt,
                    error=f"Local model {tag!r} not pulled. Run: ollama pull {tag}",
                    conversation_id=conv_id,
                )
            return AIResponse(
                data=None,
                raw="",
                model=model_id,
                latency_s=dt,
                error=f"Ollama HTTP {exc.code}: {exc.reason}",
                conversation_id=conv_id,
            )
        except (
            http.client.HTTPException,
            urllib.error.URLError,
            TimeoutError,
            OSError,
            ValueError,
        ) as exc:
            dt = time.monotonic() - t0
            if self._cancel_event.is_set():
                return AIResponse(
                    data=None,
                    raw="",
                    model=model_id,
                    latency_s=dt,
                    error="Cancelled",
                    conversation_id=conv_id,
                )
            return AIResponse(
                data=None,
                raw="",
                model=model_id,
                latency_s=dt,
                error=f"Ollama request failed: {exc}",
                conversation_id=conv_id,
            )

        dt = time.monotonic() - t0
        if self._cancel_event.is_set():
            return AIResponse(
                data=None,
                raw="",
                model=model_id,
                latency_s=dt,
                error="Cancelled",
                conversation_id=conv_id,
            )

        msg = res.get("message") if isinstance(res.get("message"), dict) else {}
        content = str(msg.get("content") or "")
        extra_thinking = str(msg.get("thinking") or "").strip()
        cleaned, tag_thinking = _strip_think_blocks(content)
        thinking = "\n".join(x for x in (extra_thinking, tag_thinking) if x).strip()
        data = _extract_json_object(cleaned)
        if data is None and req.kind == "gm_chat":
            data = _close_cut_off_object(cleaned)
        if data is not None and thinking and not data.get("reasoning"):
            data["reasoning"] = thinking[:600]

        usage = {
            "input_tokens": int(res.get("prompt_eval_count") or 0),
            "output_tokens": int(res.get("eval_count") or 0),
            "thinking_tokens": 0,
            "cache_read_tokens": 0,
        }
        # Kept apart from agy's ``total_tokens``, because these cost no quota.
        usage["local_tokens"] = usage["input_tokens"] + usage["output_tokens"]

        if req.keep_session and conv_id and data is not None:
            new_hist = [
                *history,
                {"role": "user", "content": req.prompt},
                {"role": "assistant", "content": cleaned},
            ]
            with self._lock:
                self._sessions[conv_id] = new_hist[-_MAX_SESSION_MESSAGES:]

        err = None if data is not None else "Invalid JSON returned by local model"
        return AIResponse(
            data=data,
            raw=cleaned,
            model=model_id,
            latency_s=dt,
            usage=usage,
            error=err,
            conversation_id=conv_id,
        )

    async def generate(self, req: AIRequest) -> AIResponse:
        """Send ``req`` to Ollama asynchronously without blocking the event loop."""
        return await run_in_daemon_thread(self._generate_sync, req, name="udom-ollama-call")


class RoutingAIProvider:
    """Hybrid ``AIProvider`` routing each request to Ollama or ``agy`` by role/model."""

    def __init__(
        self,
        *,
        agy_backend: Any = None,
        ollama_backend: OllamaBackend | None = None,
        role_config: Mapping[str, Mapping[str, Any]] | None = None,
        local_settings: Mapping[str, Any] | None = None,
        calls: CallLog | None = None,
    ) -> None:
        self.calls = calls
        self.agy_backend = agy_backend
        self.ollama_backend = ollama_backend
        self.role_config = dict(role_config or {})
        self.local_settings = dict(local_settings or {})

    def _try_attach_ollama(self, model: str) -> tuple[OllamaBackend | None, str]:
        if self.ollama_backend is not None:
            return self.ollama_backend, ""
        host = str(self.local_settings.get("host") or DEFAULT_LOCAL_HOST)
        ok, _, err = ensure_local_ollama_running(host, wait_s=1.5)
        if not ok:
            chosen = strip_local_prefix(model) or self.local_settings.get("model")
            tag = str(chosen or DEFAULT_LOCAL_MODEL)
            detail = err or "not running"
            return (
                None,
                f"Ollama unavailable at {host} ({detail}). "
                f"Run 'python3 tools/dev.py local-ai --model {tag}'.",
            )
        chosen = self.local_settings.get("model") or strip_local_prefix(model)
        pref = str(chosen or DEFAULT_LOCAL_MODEL)
        timeout_s = float(self.local_settings.get("timeout_s") or 15.0)
        num_ctx = int(self.local_settings.get("num_ctx") or DEFAULT_LOCAL_CTX)
        self.ollama_backend = OllamaBackend(
            host=host,
            default_model=pref,
            role_config=self.role_config,
            timeout_s=timeout_s,
            num_ctx=num_ctx,
        )
        return self.ollama_backend, ""

    def _effective_model(self, req: AIRequest) -> str:
        if req.model:
            return req.model
        rcfg = self.role_config.get(req.role) or {}
        return str(rcfg.get("model") or "")

    def role_is_off(self, role: str) -> bool:
        """Return whether the player switched the AI off for ``role``."""
        return str((self.role_config.get(role) or {}).get("model") or "") == MODEL_OFF

    def role_is_local(self, role: str) -> bool:
        """Return whether a local model does ``role``."""
        return is_local_model((self.role_config.get(role) or {}).get("model"))

    def _non_local_fallback(self, role: str) -> str:
        rcfg = self.role_config.get(role) or {}
        fb = str(rcfg.get("fallback_model") or "")
        if fb and not is_local_model(fb):
            return fb
        return ""

    def unload_unused(self) -> None:
        """Free the memory of local models that no task uses any more, without waiting."""
        backend = self.ollama_backend
        if backend is None:
            return
        models = [str((cfg or {}).get("model") or "") for cfg in self.role_config.values()]
        keep = {strip_local_prefix(m) for m in models if is_local_model(m)}
        if self.agy_backend is None and any(m != MODEL_OFF for m in models):
            keep.add(backend.default_model)  # It stands in for the models of agy.
        threading.Thread(
            target=backend.unload, args=(keep, 30.0), name="udom-unload", daemon=True
        ).start()

    def close(self) -> None:
        """Cancel what is running and free the memory of the local models."""
        self.cancel()
        if self.ollama_backend is not None:
            self.ollama_backend.unload()

    def handover_model(self, role: str) -> str:
        """Return the ``agy`` model that takes over what the local one can't do, or ``""``."""
        return self._non_local_fallback(role) if self.agy_backend is not None else ""

    def cancel(self) -> None:
        """Cancel in-flight requests on both backends."""
        if self.agy_backend is not None and callable(getattr(self.agy_backend, "cancel", None)):
            self.agy_backend.cancel()
        if self.ollama_backend is not None:
            self.ollama_backend.cancel()

    def reset_cancel(self) -> None:
        """Reset cancel flags on both backends when supported."""
        if self.agy_backend is not None and callable(
            getattr(self.agy_backend, "reset_cancel", None)
        ):
            self.agy_backend.reset_cancel()
        if self.ollama_backend is not None:
            self.ollama_backend.reset_cancel()

    def generate_image(
        self,
        prompt: str,
        **kwargs: Any,
    ) -> ImageResult:
        """Delegate image generation to ``agy_backend`` (local LLMs cannot draw)."""
        if self.role_is_off("illustration"):
            return ImageResult(data=None, error=_OFF_ERROR)
        if self.agy_backend is not None and callable(
            getattr(self.agy_backend, "generate_image", None)
        ):
            started, t0 = time.time(), time.monotonic()
            image = self.agy_backend.generate_image(prompt, **kwargs)
            if self.calls is not None:
                rcfg = self.role_config.get("illustration") or {}
                self.calls.add(
                    make_call(
                        "illustration",
                        "picture",
                        prompt,
                        started,
                        model=str(rcfg.get("model") or ""),
                        seconds=time.monotonic() - t0,
                        raw=f"A picture of {len(image.data) // 1024} KB." if image.data else "",
                        usage=image.usage,
                        error=image.error,
                    )
                )
            return image
        return ImageResult(
            data=None,
            error="Local LLM cannot generate images; agy is required for illustrations.",
        )

    async def generate(self, req: AIRequest) -> AIResponse:
        """Route ``req`` to local Ollama or cloud ``agy``, and note the call in the log."""
        model = self._effective_model(req)
        if self.calls is None or model == MODEL_OFF:
            return await self._route(req)
        note = partial(make_call, req.role, req.kind, req.prompt, time.time())
        t0 = time.monotonic()
        try:
            resp = await self._route(req)
        except BaseException as exc:
            error = f"{type(exc).__name__}: {exc}".rstrip(": ")
            self.calls.add(note(model=model, seconds=time.monotonic() - t0, error=error))
            raise
        self.calls.add(
            note(
                model=resp.model,
                seconds=time.monotonic() - t0,
                data=resp.data,
                raw=resp.raw,
                usage=resp.usage,
                error=resp.error,
            )
        )
        return resp

    async def _route(self, req: AIRequest) -> AIResponse:
        """Send ``req`` to the backend of its model, with graceful fallback."""
        model = self._effective_model(req)
        if model == MODEL_OFF:
            return AIResponse(
                data=None, raw="", model=model, latency_s=0.0, error=_OFF_ERROR
            )
        if is_local_model(model):
            backend, attach_err = self._try_attach_ollama(model)
            if backend is None:
                return AIResponse(
                    data=None,
                    raw="",
                    model=model,
                    latency_s=0.0,
                    error=attach_err or "Local Ollama backend is not running or disabled.",
                )
            resp = await backend.generate(req)
            if (
                resp.data is None
                and not req.model
                and self.agy_backend is not None
                and _is_connection_error(resp.error)
            ):
                fb = self._non_local_fallback(req.role)
                if fb:
                    return await self.agy_backend.generate(
                        replace(req, model=fb, conversation_id=None)
                    )
            return resp

        if self.agy_backend is not None:
            return await self.agy_backend.generate(req)

        if self.ollama_backend is not None and req.role not in IMAGE_ROLES:
            return await self.ollama_backend.generate(replace(req, model=""))

        return AIResponse(
            data=None,
            raw="",
            model=model or "offline",
            latency_s=0.0,
            error="No AI backend available for this role.",
        )
