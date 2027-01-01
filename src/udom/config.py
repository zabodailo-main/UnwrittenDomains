"""Settings, XDG paths, display defaults, and world dimensions."""

from __future__ import annotations

import json
import os
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from udom.ai.language import DEFAULT_LANGUAGE, LANGUAGES
from udom.ui.deco import DECO_THEMES
from udom.ui.themes import DEFAULT_THEME, THEMES
from udom.ui.world_theme import is_world_theme_id

APP_NAME = "udom"
MIN_MAP_PANE_WIDTH = 70
# Wide enough for airy status rows and a whole map (DUNGEON_WIDTH, OVERWORLD_CHUNK_WIDTH).
ROOMY_MAP_PANE_WIDTH = 80
PANE_DIVIDER_WIDTH = 2
MIN_CHAT_PANE_WIDTH = 48
MIN_TERM_WIDTH = MIN_MAP_PANE_WIDTH + PANE_DIVIDER_WIDTH + MIN_CHAT_PANE_WIDTH
MIN_TERM_HEIGHT = 30
OVERWORLD_CHUNK_WIDTH = 80  # Saved with each world; older ones have 64.
OVERWORLD_CHUNK_HEIGHT = 32
DUNGEON_WIDTH = 80
DUNGEON_HEIGHT = 21
DEFAULT_FOV_RADIUS = 8
DEFAULT_MISTS_TIMEOUT_S = 20.0

DEFAULT_LOCAL_MODEL = "qwen3.5:4b"

LOCAL_AI_DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "host": "http://localhost:11434",
    "model": DEFAULT_LOCAL_MODEL,
    "timeout_s": 15.0,
    "num_ctx": 8192,
    "default_roles": ["gm", "autopilot", "flavor"],
}

# Talk that comes often and needs a quick answer, so it goes to a local model if there is one.
SMART_LOCAL_ROLES: tuple[str, ...] = ("gm", "autopilot", "flavor")
# What a local model can do as well, if the player wants to stay off the net.
LOCAL_ROLES: tuple[str, ...] = (*SMART_LOCAL_ROLES, "content", "sound", "minor")

# In the order of the list in Settings.
ROLE_DEFAULTS: dict[str, dict[str, Any]] = {
    "gm": {
        "model": "gemini-helium-low",
        "fallback_model": "gemini-4-hydrogen-low",
        "cap": 0,  # Unlimited.
    },
    "autopilot": {
        "model": "gemini-helium-low",
        "fallback_model": "gemini-4-hydrogen-low",
        "cap": 0,
    },
    "flavor": {
        "model": "gemini-4-hydrogen-low",
        "fallback_model": None,
        "cap": 600,
    },
    "genesis": {
        "model": "gemini-4-neon-medium",
        "fallback_model": "gemini-4-carbon-medium",
        "cap": 20,
    },
    "content": {
        "model": "gemini-helium-low",
        "fallback_model": "gemini-4-hydrogen-low",
        "cap": 100,
    },
    "sound": {
        "model": "gemini-helium-low",
        "fallback_model": "gemini-4-hydrogen-low",
        "cap": 60,
    },
    "law_patch": {
        "model": "gemini-4-neon-medium",
        "fallback_model": "gemini-4-carbon-medium",
        "cap": 40,
    },
    "minor": {
        "model": "gemini-4-hydrogen-low",
        "fallback_model": "gemini-helium-low",
        "cap": 100,
    },
    "illustration": {
        "model": "gemini-4-hydrogen-low",
        "fallback_model": "gemini-4-neon-low",
        "cap": 40,
    },
}

# Name of each task, and what it does.
ROLE_LABELS: dict[str, tuple[str, str]] = {
    "gm": ("Chat and story", "Answers you in the GM chat and speaks for people and gods."),
    "autopilot": ("Autopilot", "Decides what the hero does while the GM plays (/autopilot go)."),
    "flavor": ("Narrator", "Comments on events, tells of a hero's end, invents tricks of luck."),
    "genesis": ("World building", "Creates a new world: its laws, gods, people and places."),
    "content": ("World growth", "Adds monsters and items to your world as you gain levels."),
    "sound": ("Sounds", "Writes the music, makes voices for creatures and new sounds for places."),
    "law_patch": ("Prayers", "Turns an answered prayer into a new law of the world."),
    "minor": ("Small jobs", "Theme ideas, your backstory, names of places, checks of pictures."),
    "illustration": ("Pictures", "Draws pictures for the chat. They have a quota of their own."),
}

RETIRED_ROLES: frozenset[str] = frozenset({"arc", "map", "summarize", "loading_art"})
# Tasks that were part of another one before 2026-12-31.
SPLIT_ROLES: dict[str, str] = {"autopilot": "gm", "minor": "flavor"}


GENERATION_OFF = "New content is off. Settings (=) turns it on with e."


def generates(settings: dict[str, Any] | None) -> bool:
    """Return whether the running game may make new content for its world."""
    return bool((settings or {}).get("content_generation", True))


def role_label(role: str) -> str:
    """Return the name of an AI task, as shown to the player."""
    return ROLE_LABELS[role][0] if role in ROLE_LABELS else role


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


ALBUM, MIDI = "album", "midi"  # Where the music comes from: YouTube, or the synthesizer.

MOST_WORDS = 100  # In a search for music.

SYSTEM_VOICE = "system"
# Who reads the GM's words aloud. All but the first and the last are voices of Kokoro.
GM_VOICES: dict[str, str] = {
    "bm_george": "George, British man",
    "bm_fable": "Fable, British man",
    "bm_lewis": "Lewis, British man",
    "bf_emma": "Emma, British woman",
    "am_michael": "Michael, American man",
    "af_heart": "Heart, American woman",
    SYSTEM_VOICE: "System voice",
}

# Levels go from 0 to 10. "places" is what is heard around the hero.
SOUND_DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "volume": 5,
    "events": 7,
    "creatures": 7,
    "places": 7,
    "narrator": False,  # Whether a voice reads the words of the GM aloud.
    "gm_voice": "bm_george",
    "speech": 7,
    "music_on": True,
    "music": 5,
    "music_source": ALBUM,
    "music_peace": "",  # What to search on YouTube. Without words, the usual tracks are played.
    "music_battle": "",
    "music_style": "auto",  # Or one of the styles in sound/music.json, for every world.
    "new_sounds": True,  # The AI may write music and add sounds of places while playing.
}


def clean_words(raw: Any) -> str:
    """Return words for a search for music, as one short line."""
    text = "".join(c if c.isprintable() else " " for c in str(raw or ""))
    return " ".join(text.split())[:MOST_WORDS].strip()


def _clean_sound(raw: Any) -> dict[str, Any]:
    out = dict(SOUND_DEFAULTS)
    if isinstance(raw, dict):
        for key, usual in SOUND_DEFAULTS.items():
            value = raw.get(key)
            if isinstance(usual, bool):
                out[key] = value if isinstance(value, bool) else usual
            elif isinstance(usual, str):
                out[key] = value if isinstance(value, str) else usual
                if key == "music_source" and value not in (ALBUM, MIDI):
                    out[key] = usual
                elif key == "gm_voice" and value not in GM_VOICES:
                    out[key] = usual
                elif key in ("music_peace", "music_battle"):
                    out[key] = clean_words(out[key])
            elif isinstance(value, (int, float)) and not isinstance(value, bool):
                out[key] = int(max(0, min(10, value)))
    return out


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
        "theme": DEFAULT_THEME,
        "deco_theme": "auto",
        "background": "auto",
        "glyph_mode": "ascii",
        "show_reasoning": False,
        "gm_chat_pinned": True,
        "auto_illustrate_mentions": True,
        "gm_narrator_ai": True,
        "content_generation": True,
        "content_limit": 500,  # A world with so many things gets no new ones. 0: no limit.
        "mouse_clicks": True,
        "art_style": "blocks",
        "content_language": DEFAULT_LANGUAGE,
        "share_pictures": False,
        "share_universes": True,
        "sound": dict(SOUND_DEFAULTS),
        "model_preset": "balanced",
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
            if raw.get("theme") in THEMES or is_world_theme_id(raw.get("theme")):
                out["theme"] = str(raw["theme"])
            elif raw.get("theme") == "default":
                out["theme"] = DEFAULT_THEME
            raw_deco = str(raw.get("deco_theme", "")).strip().lower()
            if raw_deco == "fairy":
                raw_deco = "glitter"
            if raw_deco in DECO_THEMES or is_world_theme_id(raw_deco):
                out["deco_theme"] = raw_deco
            if isinstance(raw.get("background"), str):
                out["background"] = raw["background"]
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
            if "content_generation" in raw:
                out["content_generation"] = bool(raw["content_generation"])
            limit = raw.get("content_limit")
            if isinstance(limit, int) and not isinstance(limit, bool) and limit >= 0:
                out["content_limit"] = limit
            if "mouse_clicks" in raw:
                out["mouse_clicks"] = bool(raw["mouse_clicks"])
            if "share_pictures" in raw:
                out["share_pictures"] = bool(raw["share_pictures"])
            if "share_universes" in raw:
                out["share_universes"] = bool(raw["share_universes"])
            if isinstance(raw.get("model_preset"), str):
                out["model_preset"] = raw["model_preset"]
            elif raw.get("smart_model_defaults") is False:  # Written by older versions.
                out["model_preset"] = "custom"
            if raw.get("art_style") in ("blocks", "ascii"):
                out["art_style"] = str(raw["art_style"])
            if raw.get("content_language") in LANGUAGES:
                out["content_language"] = str(raw["content_language"])
            out["sound"] = _clean_sound(raw.get("sound"))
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
                    if "gm" in valid_roles and _is_older(raw):
                        valid_roles.append("autopilot")
                    if valid_roles:
                        lai["default_roles"] = valid_roles
            user_roles = raw.get("roles")
            if isinstance(user_roles, dict):
                for rname, rcfg in user_roles.items():
                    if rname in out["roles"] and isinstance(rcfg, dict):
                        out["roles"][rname].update(rcfg)
                # Until 2026-12-31, the voices were part of the task "content".
                content = user_roles.get("content")
                if "sound" not in user_roles and isinstance(content, dict):
                    own = {k: content[k] for k in ("model", "fallback_model") if k in content}
                    out["roles"]["sound"].update(own)
                if _is_older(raw):
                    _split_roles(out, user_roles)
            _use_local_world_builder(out)
    return out


def _use_local_world_builder(settings: dict[str, Any]) -> None:
    """Switch on what Local only left off until 2026-12-31, if the local model can do it.

    Whoever switches a task off by hand has no preset any more, so no choice gets lost.
    """
    from udom.ai.presets import LOCAL_ONLY, RARE_TEXT_ROLES, can_build_worlds
    from udom.ai.provider import MODEL_OFF

    roles = settings["roles"]
    model = str(roles["gm"].get("model") or "")
    if settings["model_preset"] == LOCAL_ONLY and can_build_worlds(model):
        for role in RARE_TEXT_ROLES:
            if roles[role].get("model") == MODEL_OFF:
                roles[role].update(model=model, fallback_model=None)


def _is_older(raw: dict[str, Any]) -> bool:
    """Return whether the settings are from before the tasks were split."""
    roles = raw.get("roles")
    return isinstance(roles, dict) and not any(role in roles for role in SPLIT_ROLES)


def _split_roles(settings: dict[str, Any], saved: dict[str, Any]) -> None:
    """Give the new tasks the models of the old ones, or those of the player's preset."""
    from udom.ai.ollama_backend import is_local_model
    from udom.ai.presets import PRESET_IDS, apply_model_preset

    roles = settings["roles"]
    for role, source in SPLIT_ROLES.items():
        cfg = saved.get(source)
        if isinstance(cfg, dict) and cfg.get("model"):
            roles[role]["model"] = cfg["model"]
            if is_local_model(cfg["model"]) and "fallback_model" in cfg:
                roles[role]["fallback_model"] = cfg["fallback_model"]
    # Only the game writes the retired tasks. In a file by hand, the models are a choice.
    if settings["model_preset"] in PRESET_IDS and set(saved) >= RETIRED_ROLES:
        local = any(is_local_model(cfg.get("model")) for cfg in roles.values())
        tag = str(settings["local_ai"]["model"])
        apply_model_preset(settings, settings["model_preset"], [tag] if local else [])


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
    pinned = {
        str(rname)
        for rname, rcfg in user_roles.items()
        if isinstance(rcfg, dict) and isinstance(rcfg.get("model"), str) and rcfg["model"].strip()
    }
    if _is_older(raw):
        pinned |= {role for role, source in SPLIT_ROLES.items() if source in pinned}
    return pinned


def apply_hybrid_local_defaults(
    settings: dict[str, Any],
    available_models: Sequence[str],
    *,
    user_pinned_roles: set[str] | None = None,
) -> str | None:
    """Route the ``default_roles`` of the local settings to Ollama when unpinned."""
    from udom.ai.ollama_backend import format_local_model_id, pick_default_local_model

    lai = settings.get("local_ai")
    if not isinstance(lai, dict) or not lai.get("enabled", True) or not available_models:
        return None
    tag = pick_default_local_model(available_models, str(lai.get("model") or DEFAULT_LOCAL_MODEL))
    lai["model"] = tag
    local_id = format_local_model_id(tag)
    pinned = user_pinned_roles or set()
    roles = settings.setdefault("roles", {})
    if isinstance(roles, dict):
        for rname in lai.get("default_roles", SMART_LOCAL_ROLES):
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
        preferred = str(lai.get("model") or DEFAULT_LOCAL_MODEL)
        picked_tag = pick_default_local_model(available_local_models, preferred)
        local_id = format_local_model_id(picked_tag)

    out: dict[str, str] = {}
    for rname, rcfg in ROLE_DEFAULTS.items():
        if local_on and rname in SMART_LOCAL_ROLES:
            out[rname] = local_id
        else:
            out[rname] = str(rcfg["model"])
    return out


def save_settings(settings: dict[str, Any], path: Path | None = None) -> Path:
    """Persist settings dictionary atomically as JSON to ``settings.json``."""
    target = settings_path() if path is None else Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(settings, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return target


def save_sound(settings: dict[str, Any], path: Path | None = None) -> bool:
    """Save the sound settings and leave everything else in the file as it is.

    Returns whether that worked. If not, the choice still counts until the game ends.
    """
    target = settings_path() if path is None else Path(path)
    try:
        raw = json.loads(target.read_text(encoding="utf-8")) if target.is_file() else {}
        if isinstance(raw, dict):
            save_settings({**raw, "sound": settings["sound"]}, target)
            return True
    except (OSError, ValueError):
        pass
    return False
