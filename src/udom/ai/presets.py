"""Model presets: which model does each AI task, from local-only to full throttle."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from udom.ai.ollama_backend import (
    IMAGE_ROLES,
    format_local_model_id,
    is_local_model,
    pick_default_local_model,
    strip_local_prefix,
)
from udom.ai.provider import MODEL_OFF
from udom.config import (
    DEFAULT_LOCAL_MODEL,
    LOCAL_ROLES,
    ROLE_DEFAULTS,
    compute_smart_role_models,
)

CUSTOM = "custom"
DEFAULT_PRESET = "balanced"
LOCAL_ONLY = "local_only"
RARE_TEXT_ROLES: tuple[str, ...] = ("genesis", "law_patch")
# In a test, phi4-mini failed nearly all worlds and prayers. qwen3.5:4b wrote valid laws that did
# something else than the prayer asked for.
WORLD_BUILDERS: tuple[str, ...] = ("gemma4:12b",)


@dataclass(frozen=True, slots=True)
class ModelPreset:
    """A named set of models. ``models`` lists what differs from ``ROLE_DEFAULTS``."""

    id: str
    label: str
    summary: str
    models: Mapping[str, str] = field(default_factory=dict)
    local_text: bool = False
    online: tuple[str, ...] = ()
    """Tasks that stay online although a local model could do them."""


PRESETS: tuple[ModelPreset, ...] = (
    ModelPreset(
        LOCAL_ONLY,
        "Local only",
        "No online AI, no new pictures. Only gemma4:12b builds worlds and answers prayers.",
        {role: MODEL_OFF for role in ROLE_DEFAULTS if role not in LOCAL_ROLES},
        local_text=True,
    ),
    ModelPreset(
        "mostly_local",
        "Mostly local",
        "Online AI only builds worlds and answers prayers. No new pictures.",
        {role: MODEL_OFF for role in IMAGE_ROLES},
        local_text=True,
    ),
    ModelPreset(
        DEFAULT_PRESET,
        "Balanced",
        "Chat, autopilot and narrator local. The rare tasks and pictures online.",
        local_text=True,
        online=("content", "sound", "minor"),
    ),
    ModelPreset(
        "online_light",
        "Online light",
        "Everything online, with quick models for all that comes often.",
    ),
    ModelPreset(
        "online_strong",
        "Online strong",
        "Stronger models for chat, world building and growth. Uses more quota.",
        {
            "gm": "gemini-helium-medium",
            "flavor": "gemini-helium-low",
            "genesis": "gemini-4-neon-high",
            "content": "gemini-helium-medium",
            "sound": "gemini-helium-medium",
        },
    ),
    ModelPreset(
        "full_throttle",
        "Full throttle",
        "The strongest model that still pays off in each task. Slowest, most quota.",
        {
            "gm": "gemini-4-neon-medium",
            "autopilot": "gemini-helium-medium",
            "flavor": "gemini-helium-medium",
            "genesis": "gemini-4-neon-high",
            "content": "gemini-4-neon-medium",
            "sound": "gemini-4-neon-medium",
            "law_patch": "gemini-4-neon-high",
        },
    ),
)
PRESET_IDS: tuple[str, ...] = tuple(p.id for p in PRESETS)
_BY_ID = {p.id: p for p in PRESETS}


def preset_label(preset_id: str) -> str:
    """Return the name to show, with ``(default)`` on the default preset."""
    preset = _BY_ID.get(preset_id)
    if preset is None:
        return "Custom"
    return f"{preset.label} (default)" if preset_id == DEFAULT_PRESET else preset.label


def preset_summary(preset_id: str) -> str:
    """Return one line about what the preset does."""
    preset = _BY_ID.get(preset_id)
    return preset.summary if preset else "Your own choice of models, task by task."


def _local_settings(settings: Mapping[str, Any]) -> Mapping[str, Any]:
    lai = settings.get("local_ai")
    return lai if isinstance(lai, Mapping) else {}


def can_build_worlds(model: str) -> bool:
    """Return whether ``model`` is a local one that can also build worlds and answer prayers."""
    return is_local_model(model) and strip_local_prefix(model) in WORLD_BUILDERS


def compute_preset_models(
    settings: dict[str, Any], preset_id: str, available_local: Sequence[str] = ()
) -> dict[str, str]:
    """Return ``role -> model id``.

    Without a usable local model, the local tasks go online, except in Local only. There they
    keep the configured local model, or are off if local AI is switched off. There, a local
    model that is good enough also builds worlds and answers prayers.
    """
    preset = _BY_ID[preset_id]
    if not preset.local_text:
        out = {role: str(cfg["model"]) for role, cfg in ROLE_DEFAULTS.items()}
    else:
        out = compute_smart_role_models(settings, available_local)
        if is_local_model(out["gm"]):
            out.update({r: out["gm"] for r in LOCAL_ROLES if r not in preset.online})
    if preset_id == LOCAL_ONLY:
        lai = _local_settings(settings)
        preferred = str(lai.get("model") or DEFAULT_LOCAL_MODEL)
        tag = pick_default_local_model(available_local, preferred)
        local = format_local_model_id(tag) if lai.get("enabled", True) else MODEL_OFF
        out.update({role: local for role in LOCAL_ROLES})
    out.update(preset.models)
    if preset_id == LOCAL_ONLY and can_build_worlds(out["gm"]):
        out.update({role: out["gm"] for role in RARE_TEXT_ROLES})
    return out


def apply_model_preset(
    settings: dict[str, Any], preset_id: str, available_local: Sequence[str] = ()
) -> None:
    """Write the preset's models into ``settings["roles"]``."""
    roles = settings.setdefault("roles", {})
    for role, model in compute_preset_models(settings, preset_id, available_local).items():
        cfg = roles.setdefault(role, dict(ROLE_DEFAULTS[role]))
        cfg["model"] = model
        if preset_id == LOCAL_ONLY:
            # Otherwise an online model takes over what the local one can't do.
            if role in LOCAL_ROLES or is_local_model(model):
                cfg["fallback_model"] = None
        elif not cfg.get("fallback_model"):
            cfg["fallback_model"] = ROLE_DEFAULTS[role]["fallback_model"]
    settings["model_preset"] = preset_id


def _same_model(first: str, second: str) -> bool:
    if is_local_model(first) and is_local_model(second):
        first, second = (strip_local_prefix(m).removesuffix(":latest") for m in (first, second))
    return first == second


def match_model_preset(settings: dict[str, Any], available_local: Sequence[str] = ()) -> str:
    """Return the preset that the current models belong to, or ``CUSTOM``.

    The configured local model counts as available too, because Ollama may be down right now.
    """
    roles = settings.get("roles") or {}
    current = {
        role: str((roles.get(role) or {}).get("model") or cfg["model"])
        for role, cfg in ROLE_DEFAULTS.items()
    }
    configured = str(_local_settings(settings).get("model") or DEFAULT_LOCAL_MODEL)
    saved = str(settings.get("model_preset") or "")
    order = sorted(PRESET_IDS, key=lambda p: (p != saved, p != DEFAULT_PRESET))
    for preset_id in order:
        for available in (available_local, [configured]):
            wanted = compute_preset_models(settings, preset_id, available)
            if all(_same_model(current[role], model) for role, model in wanted.items()):
                return preset_id
    return CUSTOM
