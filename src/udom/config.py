"""Settings, XDG paths, display defaults, and world dimensions."""

from __future__ import annotations

import json
import os
from collections.abc import Sequence
from pathlib import Path
from typing import Any

APP_NAME = "udom"
MIN_MAP_PANE_WIDTH = 70
# Wide enough for airy status rows and a whole dungeon level (DUNGEON_WIDTH).
ROOMY_MAP_PANE_WIDTH = 80
PANE_DIVIDER_WIDTH = 2
MIN_CHAT_PANE_WIDTH = 48
MIN_TERM_WIDTH = MIN_MAP_PANE_WIDTH + PANE_DIVIDER_WIDTH + MIN_CHAT_PANE_WIDTH
MIN_TERM_HEIGHT = 30
OVERWORLD_CHUNK_WIDTH = 64
OVERWORLD_CHUNK_HEIGHT = 32
DUNGEON_WIDTH = 80
DUNGEON_HEIGHT = 21
DEFAULT_FOV_RADIUS = 8
DEFAULT_MISTS_TIMEOUT_S = 20.0

LOCAL_AI_DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "host": "http://localhost:11434",
    "model": "phi4-mini",
    "timeout_s": 15.0,
    "num_ctx": 8192,
    "default_roles": ["gm", "flavor"],
}

SMART_LOCAL_ROLES: tuple[str, ...] = ("flavor", "gm", "summarize", "content", "map")

ROLE_DEFAULTS: dict[str, dict[str, Any]] = {
    "genesis": {
        "model": "gemini-4-neon-medium",
        "fallback_model": "gemini-4-carbon-medium",
        "cap": 20,
    },
    "law_patch": {
        "model": "gemini-4-neon-medium",
        "fallback_model": "gemini-4-carbon-medium",
        "cap": 40,
    },
    "arc": {
        "model": "gemini-4-neon-medium",
        "fallback_model": "gemini-helium-high",
        "cap": 60,
    },
    "map": {
        "model": "gemini-helium-medium",
        "fallback_model": "gemini-4-hydrogen-medium",
        "cap": 400,
    },
    "content": {
        "model": "gemini-helium-low",
        "fallback_model": "gemini-4-hydrogen-low",
        "cap": 400,
    },
    "summarize": {
        "model": "gemini-4-hydrogen-low",
        "fallback_model": None,
        "cap": 300,
    },
    "gm": {
        "model": "gemini-helium-low",
        "fallback_model": "gemini-4-hydrogen-low",
        "cap": 0,  # Unlimited per-run GM chat/adjudication calls.
    },
    "flavor": {
        "model": "gemini-4-hydrogen-low",
        "fallback_model": None,
        "cap": 600,
    },
    "loading_art": {
        "model": "gemini-4-neon-low",
        "fallback_model": "gemini-helium-low",
        "cap": 3,
    },
    "illustration": {
        "model": "gemini-4-hydrogen-low",
        "fallback_model": "gemini-4-neon-low",
        "cap": 40,
    },
}


def data_dir() -> Path:
    """Return the XDG data directory for Unwritten Domains."""
    base = os.environ.get("XDG_DATA_HOME")
    if base:
        return Path(base) / APP_NAME
    return Path.home() / ".local" / "share" / APP_NAME


def saves_dir() -> Path:
    """Return the active saves directory."""
    return data_dir() / "saves"


def graveyard_dir() -> Path:
    """Return the graveyard directory for dead permadeath runs."""
    return data_dir() / "graveyard"


def universes_dir() -> Path:
    """Return the saved universes directory for reusable world setups."""
    return data_dir() / "universes"


def config_dir() -> Path:
    """Return the XDG config directory for Unwritten Domains."""
    base = os.environ.get("XDG_CONFIG_HOME")
    if base:
        return Path(base) / APP_NAME
    return Path.home() / ".config" / APP_NAME


def keymap_path() -> Path:
    """Return the user keymap override JSON path."""
    return config_dir() / "keymap.json"


def settings_path() -> Path:
    """Return the user settings JSON path."""
    return config_dir() / "settings.json"


def load_settings(path: Path | None = None) -> dict[str, Any]:
    """Load settings JSON merged lightly over ``ROLE_DEFAULTS``."""
    target = settings_path() if path is None else Path(path)
    out: dict[str, Any] = {
        "roles": {k: dict(v) for k, v in ROLE_DEFAULTS.items()},
        "mists_timeout_s": DEFAULT_MISTS_TIMEOUT_S,
        "theme": "default",
        "deco_theme": "auto",
        "glyph_mode": "ascii",
        "show_reasoning": False,
        "gm_chat_pinned": True,
        "auto_illustrate_mentions": True,
        "gm_narrator_ai": True,
        "art_style": "blocks",
        "share_pictures": False,
        "share_universes": True,
        "smart_model_defaults": True,
        "local_ai": {
            **LOCAL_AI_DEFAULTS,
            "default_roles": list(LOCAL_AI_DEFAULTS["default_roles"]),
        },
    }
    if target.is_file():
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return out
        if isinstance(raw, dict):
            if "mists_timeout_s" in raw:
                try:
                    out["mists_timeout_s"] = float(raw["mists_timeout_s"])
                except (TypeError, ValueError):
                    pass
            if raw.get("theme") in ("default", "high_contrast", "monochrome"):
                out["theme"] = str(raw["theme"])
            raw_deco = str(raw.get("deco_theme", "")).strip().lower()
            if raw_deco == "fairy":
                raw_deco = "glitter"
            if raw_deco in ("auto", "glitter", "tech"):
                out["deco_theme"] = raw_deco
            if raw.get("glyph_mode") in ("ascii", "unicode"):
                out["glyph_mode"] = str(raw["glyph_mode"])
            if "show_reasoning" in raw:
                out["show_reasoning"] = bool(raw["show_reasoning"])
            if "gm_chat_pinned" in raw:
                out["gm_chat_pinned"] = bool(raw["gm_chat_pinned"])
            if "auto_illustrate_mentions" in raw:
                out["auto_illustrate_mentions"] = bool(raw["auto_illustrate_mentions"])
            if "gm_narrator_ai" in raw:
                out["gm_narrator_ai"] = bool(raw["gm_narrator_ai"])
            if "share_pictures" in raw:
                out["share_pictures"] = bool(raw["share_pictures"])
            if "share_universes" in raw:
                out["share_universes"] = bool(raw["share_universes"])
            if "smart_model_defaults" in raw:
                out["smart_model_defaults"] = bool(raw["smart_model_defaults"])
            if raw.get("art_style") in ("blocks", "ascii"):
                out["art_style"] = str(raw["art_style"])
            user_local = raw.get("local_ai")
            if isinstance(user_local, dict):
                lai = out["local_ai"]
                if "enabled" in user_local:
                    lai["enabled"] = bool(user_local["enabled"])
                if isinstance(user_local.get("host"), str) and user_local["host"].strip():
                    lai["host"] = user_local["host"].strip().rstrip("/")
                if isinstance(user_local.get("model"), str) and user_local["model"].strip():
                    lai["model"] = user_local["model"].strip()
                if "timeout_s" in user_local:
                    try:
                        lai["timeout_s"] = max(1.0, float(user_local["timeout_s"]))
                    except (TypeError, ValueError):
                        pass
                if "num_ctx" in user_local:
                    try:
                        lai["num_ctx"] = max(1024, int(user_local["num_ctx"]))
                    except (TypeError, ValueError):
                        pass
                if isinstance(user_local.get("default_roles"), list):
                    valid_roles = [
                        str(r)
                        for r in user_local["default_roles"]
                        if isinstance(r, str) and r in out["roles"]
                    ]
                    if valid_roles:
                        lai["default_roles"] = valid_roles
            user_roles = raw.get("roles")
            if isinstance(user_roles, dict):
                for rname, rcfg in user_roles.items():
                    if rname in out["roles"] and isinstance(rcfg, dict):
                        out["roles"][rname].update(rcfg)
    return out


def load_user_pinned_roles(path: Path | None = None) -> set[str]:
    """Return role names whose ``model`` was explicitly set in ``settings.json``."""
    target = settings_path() if path is None else Path(path)
    if not target.is_file():
        return set()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    user_roles = raw.get("roles") if isinstance(raw, dict) else None
    if not isinstance(user_roles, dict):
        return set()
    return {
        str(rname)
        for rname, rcfg in user_roles.items()
        if isinstance(rcfg, dict) and isinstance(rcfg.get("model"), str) and rcfg["model"].strip()
    }


def apply_hybrid_local_defaults(
    settings: dict[str, Any],
    available_models: Sequence[str],
    *,
    user_pinned_roles: set[str] | None = None,
) -> str | None:
    """Route default local roles (``gm``, ``flavor``) to Ollama when unpinned."""
    from udom.ai.ollama_backend import format_local_model_id, pick_default_local_model

    lai = settings.get("local_ai")
    if not isinstance(lai, dict) or not lai.get("enabled", True) or not available_models:
        return None
    tag = pick_default_local_model(available_models, str(lai.get("model") or "phi4-mini"))
    lai["model"] = tag
    local_id = format_local_model_id(tag)
    pinned = user_pinned_roles or set()
    roles = settings.setdefault("roles", {})
    if isinstance(roles, dict):
        for rname in lai.get("default_roles", ("gm", "flavor")):
            if rname in pinned or rname not in roles or not isinstance(roles[rname], dict):
                continue
            default_model = str((ROLE_DEFAULTS.get(rname) or {}).get("model", ""))
            if str(roles[rname].get("model", "")) == default_model:
                roles[rname]["model"] = local_id
    return local_id


def compute_smart_role_models(
    settings: dict[str, Any],
    available_local_models: Sequence[str] = (),
) -> dict[str, str]:
    """Compute recommended ``role -> model_id`` allocation across local Ollama and ``agy``."""
    from udom.ai.ollama_backend import format_local_model_id, pick_default_local_model

    lai = settings.get("local_ai") if isinstance(settings.get("local_ai"), dict) else {}
    local_on = bool(lai.get("enabled", True)) and bool(available_local_models)
    local_id = ""
    if local_on:
        preferred = str(lai.get("model") or "phi4-mini")
        picked_tag = pick_default_local_model(available_local_models, preferred)
        local_id = format_local_model_id(picked_tag)

    out: dict[str, str] = {}
    for rname, rcfg in ROLE_DEFAULTS.items():
        if local_on and rname in SMART_LOCAL_ROLES:
            out[rname] = local_id
        else:
            out[rname] = str(rcfg["model"])
    return out


def apply_smart_role_defaults(
    settings: dict[str, Any],
    available_local_models: Sequence[str] = (),
) -> dict[str, str]:
    """Write smart ``(default)`` model allocation into ``settings['roles']``."""
    smart_map = compute_smart_role_models(settings, available_local_models)
    roles = settings.setdefault("roles", {})
    if isinstance(roles, dict):
        for rname, mid in smart_map.items():
            rcfg = roles.setdefault(rname, dict(ROLE_DEFAULTS.get(rname) or {}))
            if isinstance(rcfg, dict):
                rcfg["model"] = mid
    settings["smart_model_defaults"] = True
    return smart_map


def roles_match_smart_defaults(
    settings: dict[str, Any],
    available_local_models: Sequence[str] = (),
) -> bool:
    """Return ``True`` when every role matches ``compute_smart_role_models``."""
    smart_map = compute_smart_role_models(settings, available_local_models)
    roles = settings.get("roles") if isinstance(settings.get("roles"), dict) else {}
    for rname, expected in smart_map.items():
        rcfg = roles.get(rname) if isinstance(roles.get(rname), dict) else {}
        cur = str(rcfg.get("model") or "")
        if cur != expected:
            return False
    return True


def save_settings(settings: dict[str, Any], path: Path | None = None) -> Path:
    """Persist settings dictionary atomically as JSON to ``settings.json``."""
    target = settings_path() if path is None else Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(settings, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return target
