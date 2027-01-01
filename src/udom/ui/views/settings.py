"""Interactive settings view, per-task model allocator, and AI budget/token dashboard."""

from __future__ import annotations

import copy
from collections.abc import Sequence
from functools import partial
from itertools import zip_longest
from pathlib import Path
from typing import TYPE_CHECKING, Any

from udom.ai.agy_info import FALLBACK_MODELS, model_display_name
from udom.ai.budget import BudgetManager
from udom.ai.language import LANGUAGES, content_language, set_content_language
from udom.ai.ollama_backend import (
    DEFAULT_LOCAL_HOST,
    DEFAULT_LOCAL_MODELS,
    IMAGE_ROLES,
    check_ollama_health,
    format_local_model_id,
    is_local_model,
    pick_default_local_model,
    strip_local_prefix,
)
from udom.ai.presets import (
    CUSTOM,
    DEFAULT_PRESET,
    LOCAL_ONLY,
    PRESET_IDS,
    apply_model_preset,
    compute_preset_models,
    match_model_preset,
    preset_label,
    preset_summary,
)
from udom.ai.provider import MODEL_OFF
from udom.config import (
    LOCAL_AI_DEFAULTS,
    ROLE_DEFAULTS,
    ROLE_LABELS,
    generates,
    role_label,
    save_settings,
)
from udom.engine.universe import refresh_world_themes
from udom.ui.deco import all_deco_themes, deco_label, resolve_world_deco, set_active_deco
from udom.ui.keymap import menu_key
from udom.ui.mouse import click_row
from udom.ui.screen import Screen
from udom.ui.themes import DEFAULT_THEME, GLYPH_MODES, all_themes, theme_label
from udom.ui.tint import AUTO, TINT_CHOICES, apply_tint, tint_label
from udom.ui.views.ai_log import run_ai_log
from udom.ui.views.frame import render_fairy_frame, wait_animated_key
from udom.ui.views.gm_chat import run_model_picker
from udom.ui.views.sound import SoundMenu, run_sound_view, sound_label
from udom.ui.views.status import format_hint_bar

if TYPE_CHECKING:
    from udom.ai.call_log import CallLog
    from udom.engine.game import GameState

_SMART_DEFAULT_ID = "__smart_default__"
_WIDTH = 92
_NAME_WIDTH = 14
_HINTS = (
    "[ENTER] model",
    "[i] AI log",
    "[d] default",
    "[c/x] clear",
    "[s] save",
    "[ESC/q/=] close",
    "[UP/DOWN] task",
    "[o] AI models",
    "[t] theme",
    "[v] deco",
    "[B] background",
    "[g] glyphs",
    "[l] local",
    "[f] sound",
    "[L] local model",
    "[n] narrator",
    "[p] chat",
    "[a] art",
    "[r] style",
    "[+/-] limit",
)


def _short_model_tag(model_id: str, catalog: Sequence[tuple[str, str]] = ()) -> str:
    if is_local_model(model_id):
        tag = strip_local_prefix(model_id)
        if tag.endswith(":latest"):
            tag = tag[:-7]
        short = f"Local:{tag}"
    else:
        short = model_display_name(model_id, list(catalog))
        short = (
            short.replace(" (Medium)", " M")
            .replace(" (Low)", " L")
            .replace(" (High)", " H")
            .replace("Gemini ", "Gem ")
            .replace("Claude ", "Cl ")
        )
    return short if len(short) <= 16 else short[:15] + "~"


def _probe_local_models(settings: dict[str, Any]) -> list[str]:
    lai = settings.get("local_ai") if isinstance(settings.get("local_ai"), dict) else {}
    if not lai.get("enabled", True):
        return []
    host = str(lai.get("host") or DEFAULT_LOCAL_HOST)
    try:
        ok, models, _ = check_ollama_health(host, timeout_s=0.35)
    except Exception:
        return []
    return list(models) if ok else []


def _picker_entries_for_role(
    role: str,
    smart_model: str,
    local_models: Sequence[str],
    cloud_catalog: Sequence[tuple[str, str]],
) -> list[tuple[str, str]]:
    smart_lbl = model_display_name(smart_model, list(cloud_catalog))
    entries: list[tuple[str, str]] = [(_SMART_DEFAULT_ID, f"(default) {smart_lbl}")]
    seen: set[str] = {_SMART_DEFAULT_ID}
    if role not in IMAGE_ROLES:
        local_list = list(local_models)
        if local_list:
            for tag in local_list:
                mid = format_local_model_id(tag)
                if mid not in seen:
                    entries.append((mid, f"Local: {tag}"))
                    seen.add(mid)
        else:
            for tag in DEFAULT_LOCAL_MODELS:
                mid = format_local_model_id(tag)
                if mid not in seen:
                    entries.append((mid, f"Local: {tag} (pull)"))
                    seen.add(mid)
    for mid, label in cloud_catalog:
        if mid not in seen:
            entries.append((mid, label))
            seen.add(mid)
    entries.append((MODEL_OFF, "Off (no AI for this task)"))
    return entries


def _next_local_model(
    settings: dict[str, Any], pulled: Sequence[str], own_roles: dict[str, Any] | None
) -> str:
    """Change to the next pulled local model, in every task that uses one. Return a note."""
    lai = settings.setdefault("local_ai", {})
    if not lai.get("enabled", True):
        return "Local Ollama is off. Press l to switch it on."
    if not pulled:
        return "Ollama isn't running or has no model yet."
    now = pick_default_local_model(pulled, str(lai.get("model") or LOCAL_AI_DEFAULTS["model"]))
    tag = pulled[(list(pulled).index(now) + 1) % len(pulled)]
    if tag == now == lai.get("model"):
        return f"{tag} is the only local model in Ollama."
    lai["model"] = tag
    for roles in (settings.get("roles") or {}, own_roles or {}):
        for cfg in roles.values():
            for field in ("model", "fallback_model"):
                if is_local_model(cfg.get(field)):
                    cfg[field] = format_local_model_id(tag)
    if settings.get("model_preset") == LOCAL_ONLY:
        # Not every local model can build worlds and answer prayers.
        apply_model_preset(settings, LOCAL_ONLY, pulled)
    roles = settings.get("roles") or {}
    local = [r for r in ROLE_DEFAULTS if is_local_model((roles.get(r) or {}).get("model"))]
    users = [role_label(r) for r in local]
    if not users:
        return f"Local model: {tag}. No task uses it now; o picks a local preset."
    return f"Local model: {tag}, for {', '.join(users)}. Press s to save."


def _preset_note(settings: dict[str, Any], pulled_local: Sequence[str]) -> str:
    preset = settings["model_preset"]
    local_on = bool((settings.get("local_ai") or {}).get("enabled", True))
    if preset == LOCAL_ONLY and not local_on:
        return "Local only with Ollama off: no AI at all. Press l to switch it on."
    if preset == LOCAL_ONLY and not pulled_local:
        return "Local only, but Ollama has no model ready. Until then there is no AI."
    if preset in ("mostly_local", DEFAULT_PRESET) and not (local_on and pulled_local):
        return f"{preset_label(preset)}: no local model ready, so its tasks go online."
    return preset_summary(preset)


def _task_line(
    role: str,
    model_tag: str,
    budget: BudgetManager | None,
    *,
    selected: bool,
    width: int,
) -> str:
    """Return one row of the task list, in the longest form that fits ``width``."""
    head = f"{'>' if selected else ' '} {role_label(role):<{_NAME_WIDTH}}"
    if budget is None:
        return f"{head} {model_tag}"[:width]
    cap = int(budget.caps.get(role, (ROLE_DEFAULTS.get(role) or {}).get("cap", 0)))
    used = int(budget.used.get(role, 0))
    calls = f"{used:>3}/{cap:<3}" if cap > 0 else f"{used:>3}    "
    tokens = f"{budget.tokens.get(role, 0):>8} tokens"
    counts = ((budget.cached_tokens, "cached"), (budget.local_tokens, "local"))
    extras = [(n, what) for tokens_of, what in counts if (n := tokens_of.get(role, 0)) > 0]
    long = "  (" + ", ".join(f"+{n} {what}" for n, what in extras) + ")" if extras else ""
    short = " (" + ", ".join(f"+{n}{what[0]}" for n, what in extras) + ")" if extras else ""
    forms = (
        f"{head} {model_tag:<17} {calls} calls {tokens}{long}",
        f"{head} {model_tag:<17} {calls} {tokens}{long}",
        f"{head} {model_tag:<17} {calls} {tokens}{short}",
        f"{head} {model_tag:<17} {calls} {tokens}",
    )
    return next((form for form in forms if len(form) <= width), forms[-1][:width])


def _is_full(settings: dict[str, Any], objects: int) -> bool:
    limit = int(settings.get("content_limit", 0))
    return bool(limit) and objects >= limit


def _new_content(settings: dict[str, Any], objects: int, past_limit: bool) -> str:
    """Return whether the world gets new things. ``objects`` is what it has, 0 outside a game."""
    limit = int(settings.get("content_limit", 0))
    if not generates(settings):
        return "OFF"
    if _is_full(settings, objects):
        return "ON for this game" if past_limit else f"full, {objects} of {limit}"
    return f"ON, {objects} of {limit}" if limit and objects else "ON"


def render_settings(
    screen: Screen,
    settings: dict[str, Any],
    budget: BudgetManager | None = None,
    *,
    status_note: str = "",
    selected_role_idx: int = 0,
    smart_map: dict[str, str] | None = None,
    models_catalog: Sequence[tuple[str, str]] = (),
    tick: int = 0,
    objects: int = 0,
    past_limit: bool = False,
) -> None:
    """Render the settings, the model of each AI task, and what the tasks have used."""
    theme = str(settings.get("theme", DEFAULT_THEME))
    set_theme = getattr(screen, "set_theme", None)
    if callable(set_theme):
        set_theme(theme)
    apply_tint(screen, settings)
    frame = render_fairy_frame(
        screen,
        "Settings",
        tick=tick,
        motif="tome",
        accent="yellow",
        footer=format_hint_bar(_HINTS, screen.width),
    )

    def _on(key: str, default: Any = True) -> str:
        return "ON" if settings.get(key, default) else "OFF"

    preset = str(settings.get("model_preset") or DEFAULT_PRESET)
    level = f" {PRESET_IDS.index(preset) + 1}/{len(PRESET_IDS)}" if preset in PRESET_IDS else ""
    local_ai = settings.get("local_ai") if isinstance(settings.get("local_ai"), dict) else {}
    local_model = str(local_ai.get("model", LOCAL_AI_DEFAULTS["model"]))
    host = str(local_ai.get("host", DEFAULT_LOCAL_HOST)).split("://")[-1]
    local_state = "ON" if local_ai.get("enabled", True) else "OFF"
    roles_cfg = settings.get("roles") if isinstance(settings.get("roles"), dict) else {}
    defaults = smart_map or compute_preset_models(settings, DEFAULT_PRESET)

    left = (
        f"[t] Color Theme   : {theme_label(theme)}",
        f"[B] Background    : {tint_label(settings)}",
        f"[v] Deco Theme    : {deco_label(str(settings.get('deco_theme', 'auto')))}",
        f"[g] Glyph Mode    : {settings.get('glyph_mode', 'ascii')}",
        f"[r] Pixel Art     : {'ON' if settings.get('art_style', 'blocks') == 'blocks' else 'OFF'}",
        f"[f] Sound         : {sound_label(settings)}",
        f"[b] Mouse Clicks  : {_on('mouse_clicks')}",
    )
    right = (
        f"[p] GM Chat       : {'sided' if settings.get('gm_chat_pinned', True) else 'folded'}",
        f"[a] Auto Pictures : {_on('auto_illustrate_mentions')}",
        f"[n] Narrator AI   : {_on('gm_narrator_ai')}",
        f"[e] New Content   : {_new_content(settings, objects, past_limit)}",
        f"[+/-] Mists Limit : {float(settings.get('mists_timeout_s', 20.0)):.1f} s",
        f"[w] AI Writes In  : {LANGUAGES[content_language()]}",
    )
    roles = list(ROLE_DEFAULTS)
    selected = max(0, min(selected_role_idx, max(0, len(roles) - 1)))
    totals = ""
    if budget is not None and (budget.total_tokens_all() or budget.total_local_tokens_all()):
        totals = (
            f"Total: {budget.total_tokens_all()} new tokens, "
            f"plus {budget.total_cached_tokens_all()} cached"
        )
        if local_all := budget.total_local_tokens_all():
            totals += f". Local: {local_all}"

    # Two headings, the settings, two AI lines, the note. The blank lines are the first to go.
    fixed = len(left) + 5 + bool(totals)
    spare = frame.height - fixed - len(roles)
    gaps = min(3, max(0, spare))
    shown = max(1, min(len(roles), frame.height - fixed - gaps))
    box = frame.centered(_WIDTH, fixed + gaps + shown)
    y = box.top

    def _put(text: str, color: str = "white", *, bold: bool = False, x: int = 0) -> None:
        screen.put(box.left + x, y, text[: box.width - x], color, bold=bold)

    def _heading(text: str) -> None:
        _put(f"{text} ", "yellow", bold=True)
        screen.put(
            box.left + len(text) + 1, y, "." * (box.width - len(text) - 1), "grey", dim=True
        )

    _heading("Look and play")
    y += 1
    half = box.width // 2
    for first, second in zip_longest(left, right, fillvalue=""):
        _put(first[: half - 1])
        _put(second, x=half)
        y += 1
    y += gaps >= 2
    if budget is None:
        _heading("AI (no budget tracked)")
    else:
        mode = "offline, The Old Law" if budget.offline else "live"
        _heading(f"AI Budget Dashboard ({mode}) {budget.divine_attention_bar()}")
    y += 1
    _put(
        f"[o] AI Models     : {preset_label(preset)}{level}",
        "green" if preset == DEFAULT_PRESET else "yellow",
    )
    y += 1
    local_line = f"[l/L] Local Ollama: {local_state} ({local_model} @ {host})"
    if len(local_line) > box.width:
        local_line = f"[l/L] Local Ollama: {local_state} ({local_model})"
    _put(local_line)
    y += 1 + (gaps >= 1)
    start = max(0, selected - shown + 1)
    for idx, role in enumerate(roles[start : start + shown], start):
        cfg = roles_cfg.get(role) if isinstance(roles_cfg.get(role), dict) else {}
        model = str(cfg.get("model") or (ROLE_DEFAULTS.get(role) or {}).get("model", ""))
        tag = _short_model_tag(model, models_catalog) + "*" * (model == defaults.get(role))
        chosen = idx == selected
        click_row(screen, box.left, y, box.width, idx - selected)
        _put(
            _task_line(role, tag, budget, selected=chosen, width=box.width),
            "yellow" if chosen else "white",
            bold=chosen,
        )
        y += 1
    if totals:
        _put(f"  {totals}", "cyan")
        y += 1
    y += gaps >= 3
    _put(status_note or ROLE_LABELS[roles[selected]][1], "green" if status_note else "grey")
    screen.refresh()


def run_settings_view(
    screen: Screen,
    settings: dict[str, Any],
    *,
    budget: BudgetManager | None = None,
    path: Path | None = None,
    models_catalog: Sequence[tuple[str, str]] | None = None,
    local_models: Sequence[str] | None = None,
    state: GameState | None = None,
    calls: CallLog | None = None,
    sound: SoundMenu | None = None,
    objects: int = 0,
) -> dict[str, Any]:
    """Run the settings loop. With ``state``, "auto" decorations are those of its world.

    ``calls`` is the log of AI calls that ``i`` opens, ``sound`` what the Sound screen plays with.
    """
    pulled_local = (
        list(local_models) if local_models is not None else _probe_local_models(settings)
    )
    cloud_catalog = list(models_catalog) if models_catalog else list(FALLBACK_MODELS)
    sel_idx = 0
    note = ""
    own_roles: dict[str, Any] | None = None
    tick = 0

    def _redecorate() -> None:
        set_active_deco(
            resolve_world_deco(
                state,
                setting=str(settings.get("deco_theme", "auto")),
                color_theme=str(settings.get("theme", DEFAULT_THEME)),
            )
        )

    def _relabel(available: Sequence[str]) -> None:
        nonlocal own_roles
        settings["model_preset"] = match_model_preset(settings, available)
        if settings["model_preset"] == CUSTOM:
            own_roles = copy.deepcopy(settings["roles"])

    # Universes that arrived since the start of the game bring their themes along.
    refresh_world_themes()
    local_enabled = bool((settings.get("local_ai") or {}).get("enabled", True))
    _relabel(pulled_local if local_enabled else [])

    roles = list(ROLE_DEFAULTS)
    while True:
        lai = settings.get("local_ai") if isinstance(settings.get("local_ai"), dict) else {}
        eff_local = pulled_local if bool(lai.get("enabled", True)) else []
        smart_map = compute_preset_models(settings, DEFAULT_PRESET, eff_local)
        draw = partial(
            render_settings,
            screen,
            settings,
            budget,
            status_note=note,
            selected_role_idx=sel_idx,
            smart_map=smart_map,
            models_catalog=cloud_catalog,
            objects=objects,
            past_limit=state is not None and state.past_limit,
        )
        key, tick = wait_animated_key(screen, lambda t, _draw=draw: _draw(tick=t), start_tick=tick)
        key = menu_key(key)
        note = ""
        if key in ("ESC", "q", "="):
            return settings
        if key in ("DOWN", "SCROLL_DOWN"):
            sel_idx = (sel_idx + 1) % len(roles)
        elif key in ("UP", "SCROLL_UP"):
            sel_idx = (sel_idx - 1) % len(roles)
        elif key == "ENTER":
            role = roles[sel_idx]
            roles_cfg = settings.setdefault("roles", {})
            rcfg = roles_cfg.setdefault(role, dict(ROLE_DEFAULTS.get(role) or {}))
            cur_mid = str(rcfg.get("model") or (ROLE_DEFAULTS.get(role) or {}).get("model", ""))
            smart_mid = smart_map.get(role, cur_mid)
            picker_items = _picker_entries_for_role(role, smart_mid, eff_local, cloud_catalog)
            picked = run_model_picker(
                screen, picker_items, cur_mid, role_label=role_label(role)
            )
            if picked is not None:
                chosen = smart_mid if picked == _SMART_DEFAULT_ID else picked
                rcfg["model"] = chosen
                _relabel(eff_local)
                default = "(default) " if picked == _SMART_DEFAULT_ID else ""
                name = model_display_name(chosen, cloud_catalog)
                note = f"{role_label(role)} -> {default}{name}"
        elif key == "i":
            if calls is not None:
                run_ai_log(screen, calls, role=roles[sel_idx], models_catalog=cloud_catalog)
            else:
                note = "No AI log here."
        elif key == "f":
            run_sound_view(screen, settings, sound, path=path)
        elif key == "d":
            apply_model_preset(settings, DEFAULT_PRESET, eff_local)
            note = _preset_note(settings, eff_local)
        elif key in ("o", "RIGHT", "LEFT"):
            choices = [*PRESET_IDS, CUSTOM] if own_roles is not None else list(PRESET_IDS)
            step = -1 if key == "LEFT" else 1
            choice = choices[(choices.index(settings["model_preset"]) + step) % len(choices)]
            if choice == CUSTOM:
                settings["roles"] = copy.deepcopy(own_roles)
                settings["model_preset"] = CUSTOM
            else:
                apply_model_preset(settings, choice, eff_local)
            note = _preset_note(settings, eff_local)
        elif key == "c":
            if budget is not None:
                budget.reset_counters()
                note = "Cleared all AI usage counters."
            else:
                note = "No active AI budget counters to clear."
        elif key == "x":
            role = roles[sel_idx]
            if budget is not None:
                budget.reset_counters(role)
                note = f"Cleared the counters of {role_label(role)}."
            else:
                note = "No active AI budget counters to clear."
        elif key == "t":
            cur = str(settings.get("theme", DEFAULT_THEME))
            themes = all_themes()
            idx = (themes.index(cur) + 1) % len(themes) if cur in themes else 0
            settings["theme"] = themes[idx]
            _redecorate()
        elif key == "B":
            cur = str(settings.get("background", AUTO))
            at = TINT_CHOICES.index(cur) if cur in TINT_CHOICES else 0
            settings["background"] = TINT_CHOICES[(at + 1) % len(TINT_CHOICES)]
            note = "s keeps the background for the next start."
        elif key == "v":
            cur = str(settings.get("deco_theme", "auto"))
            borders = all_deco_themes()
            idx = (borders.index(cur) + 1) % len(borders) if cur in borders else 0
            settings["deco_theme"] = borders[idx]
            _redecorate()
        elif key == "g":
            cur = str(settings.get("glyph_mode", "ascii"))
            idx = (GLYPH_MODES.index(cur) + 1) % len(GLYPH_MODES) if cur in GLYPH_MODES else 0
            settings["glyph_mode"] = GLYPH_MODES[idx]
        elif key == "p":
            settings["gm_chat_pinned"] = not bool(settings.get("gm_chat_pinned", True))
        elif key == "a":
            settings["auto_illustrate_mentions"] = not bool(
                settings.get("auto_illustrate_mentions", True)
            )
        elif key == "b":
            settings["mouse_clicks"] = not bool(settings.get("mouse_clicks", True))
            screen.clicks_on = settings["mouse_clicks"]
        elif key == "r":
            settings["art_style"] = (
                "ascii" if settings.get("art_style", "blocks") == "blocks" else "blocks"
            )
        elif key == "n":
            settings["gm_narrator_ai"] = not bool(settings.get("gm_narrator_ai", True))
        elif key == "e":
            if state is not None and _is_full(settings, objects):
                state.past_limit = not (generates(settings) and state.past_limit)
                if state.past_limit:
                    settings["content_generation"] = True
                    note = "This game goes on making new things. Other games in full worlds don't."
                else:
                    note = "This world is full and gets nothing new."
            else:
                on = settings["content_generation"] = not generates(settings)
                note = "The world gets new things again." if on else "The world gets nothing new."
                note += " s keeps it for the next start."
        elif key == "w":
            codes = list(LANGUAGES)
            code = codes[(codes.index(content_language()) + 1) % len(codes)]
            settings["content_language"] = code
            set_content_language(code)
            note = f"New AI texts come in {LANGUAGES[code]}. s keeps it for the next start."
        elif key == "l":
            lai_mut = settings.setdefault("local_ai", {})
            if isinstance(lai_mut, dict):
                new_state = not bool(lai_mut.get("enabled", True))
                lai_mut["enabled"] = new_state
                if new_state and not pulled_local:
                    pulled_local = _probe_local_models(settings)
                note = f"Local Ollama {'ON' if new_state else 'OFF'}."
                if settings["model_preset"] != CUSTOM:
                    now_local = pulled_local if new_state else []
                    apply_model_preset(settings, settings["model_preset"], now_local)
                    note += " " + _preset_note(settings, now_local)
        elif key == "L":
            if not pulled_local:
                pulled_local = eff_local = _probe_local_models(settings)
            note = _next_local_model(settings, pulled_local, own_roles)
        elif key == "+":
            settings["mists_timeout_s"] = min(
                120.0, float(settings.get("mists_timeout_s", 20.0)) + 5.0
            )
        elif key == "-":
            settings["mists_timeout_s"] = max(
                5.0, float(settings.get("mists_timeout_s", 20.0)) - 5.0
            )
        elif key == "s":
            saved = save_settings(settings, path=path)
            note = f"Saved to {saved}"
