"""Interactive settings view, per-task model allocator, and AI budget/token dashboard."""

from __future__ import annotations

import copy
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from udom.ai.agy_info import FALLBACK_MODELS, model_display_name
from udom.ai.budget import BudgetManager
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
    match_model_preset,
    preset_label,
    preset_summary,
)
from udom.ai.provider import MODEL_OFF
from udom.config import (
    LOCAL_AI_DEFAULTS,
    ROLE_DEFAULTS,
    compute_smart_role_models,
    save_settings,
)
from udom.engine.universe import refresh_world_themes
from udom.ui.deco import all_deco_themes, deco_label, resolve_world_deco, set_active_deco
from udom.ui.keymap import menu_key
from udom.ui.screen import Screen
from udom.ui.themes import DEFAULT_THEME, GLYPH_MODES, all_themes, theme_label
from udom.ui.views.gm_chat import run_model_picker
from udom.ui.views.status import format_hint_bar

_SMART_DEFAULT_ID = "__smart_default__"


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


def _role_list(budget: BudgetManager | None) -> list[str]:
    if budget is not None:
        return sorted(set(budget.caps.keys()) | set(ROLE_DEFAULTS.keys()))
    return sorted(ROLE_DEFAULTS.keys())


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
    users = [r for r, c in settings.get("roles", {}).items() if is_local_model(c.get("model"))]
    if not users:
        return f"Local model: {tag}. No task uses it now; o picks a local preset."
    return f"Local model: {tag}, for {', '.join(sorted(users))}. Press s to save."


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


def render_settings(
    screen: Screen,
    settings: dict[str, Any],
    budget: BudgetManager | None = None,
    *,
    status_note: str = "",
    selected_role_idx: int = 0,
    smart_map: dict[str, str] | None = None,
    models_catalog: Sequence[tuple[str, str]] = (),
) -> None:
    """Render display/accessibility settings, per-task model routing, and AI budget usage."""
    theme = str(settings.get("theme", DEFAULT_THEME))
    deco_theme = str(settings.get("deco_theme", "auto"))
    set_theme = getattr(screen, "set_theme", None)
    if callable(set_theme):
        set_theme(theme)
    screen.clear()
    screen.put(2, 0, "=== Settings & AI Budget ===", "yellow", bold=True)

    glyph_mode = str(settings.get("glyph_mode", "ascii"))
    timeout_s = float(settings.get("mists_timeout_s", 20.0))
    sided = bool(settings.get("gm_chat_pinned", True))
    auto_art = bool(settings.get("auto_illustrate_mentions", True))
    art_style = str(settings.get("art_style", "blocks"))
    narrator_ai = bool(settings.get("gm_narrator_ai", True))
    preset = str(settings.get("model_preset") or DEFAULT_PRESET)
    level = f" {PRESET_IDS.index(preset) + 1}/{len(PRESET_IDS)}" if preset in PRESET_IDS else ""
    preset_line = f"[o] AI Models     : {preset_label(preset)}{level}"
    preset_color = "green" if preset == DEFAULT_PRESET else "yellow"
    local_ai = settings.get("local_ai") if isinstance(settings.get("local_ai"), dict) else {}
    local_on = bool(local_ai.get("enabled", True))
    local_model = str(local_ai.get("model", LOCAL_AI_DEFAULTS["model"]))
    local_host = str(local_ai.get("host", DEFAULT_LOCAL_HOST))
    roles_cfg = settings.get("roles") if isinstance(settings.get("roles"), dict) else {}
    effective_smart = (
        smart_map
        if smart_map is not None
        else compute_smart_role_models(settings, ())
    )

    if screen.width >= 96:
        col2 = max(38, min(44, screen.width // 2))
        max_col2 = max(18, screen.width - col2 - 2)
        screen.put(2, 2, f"[t] Color Theme   : {theme_label(theme)}", "white")
        screen.put(2, 3, f"[g] Glyph Mode    : {glyph_mode}", "white")
        screen.put(2, 4, f"[+/-] Mists Limit : {timeout_s:.1f} s", "white")
        screen.put(2, 5, f"[p] GM Chat       : {'sided' if sided else 'folded'}", "white")
        screen.put(2, 6, f"[a] Auto Pictures : {'ON' if auto_art else 'OFF'}", "white")

        screen.put(
            col2, 2, f"[r] Pixel Art     : {'ON' if art_style == 'blocks' else 'OFF'}", "white"
        )
        screen.put(
            col2, 3, f"[n] Narrator AI   : {'ON' if narrator_ai else 'OFF'}", "white"
        )
        screen.put(
            col2,
            4,
            preset_line,
            preset_color,
        )
        short_host = local_host.replace("http://", "").replace("https://", "")
        state_lbl = "ON" if local_on else "OFF"
        local_line = f"[l/L] Local Ollama: {state_lbl} ({local_model} @ {short_host})"
        if len(local_line) > max_col2:
            local_line = f"[l/L] Local Ollama: {state_lbl} ({local_model})"
        screen.put(col2, 5, local_line[:max_col2], "white")
        screen.put(col2, 6, f"[v] Deco Theme    : {deco_label(deco_theme)}", "white")
        dash_y = 8
        summary_shown = screen.height >= 28
        if summary_shown:
            screen.put(2, 8, preset_summary(preset)[: screen.width - 4], "grey")
            dash_y = 10
    else:
        screen.put(2, 2, f"[t] Color Theme   : {theme_label(theme)}", "white")
        screen.put(2, 3, f"[g] Glyph Mode    : {glyph_mode}", "white")
        screen.put(2, 4, f"[+/-] Mists Limit : {timeout_s:.1f} s", "white")
        screen.put(2, 5, f"[p] GM Chat       : {'sided' if sided else 'folded'}", "white")
        screen.put(2, 6, f"[a] Auto Pictures : {'ON' if auto_art else 'OFF'}", "white")
        screen.put(
            2, 7, f"[r] Pixel Art     : {'ON' if art_style == 'blocks' else 'OFF'}", "white"
        )
        screen.put(2, 8, f"[n] Narrator AI   : {'ON' if narrator_ai else 'OFF'}", "white")
        screen.put(
            2,
            9,
            preset_line,
            preset_color,
        )
        local_line = (
            f"[l/L] Local Ollama: {'ON' if local_on else 'OFF'} "
            f"({local_model} @ {local_host})"
        )
        screen.put(2, 10, local_line[: max(20, screen.width - 4)], "white")
        screen.put(2, 11, f"[v] Deco Theme    : {deco_label(deco_theme)}", "white")
        dash_y = 12
        summary_shown = screen.height >= 32
        if summary_shown:
            screen.put(2, 13, preset_summary(preset)[: screen.width - 4], "grey")
            dash_y = 15

    screen.put(2, dash_y, "--- AI Budget Dashboard ---", "yellow", bold=True)
    roles = _role_list(budget)
    sel_idx = max(0, min(selected_role_idx, max(0, len(roles) - 1)))

    if budget is None:
        screen.put(2, dash_y + 1, "Offline / no active AI budget tracked.", "grey")
        row = dash_y + 2
        for idx, role in enumerate(roles):
            if row >= screen.height - 2:
                break
            rcfg = roles_cfg.get(role) if isinstance(roles_cfg.get(role), dict) else {}
            mid = str(rcfg.get("model") or (ROLE_DEFAULTS.get(role) or {}).get("model", ""))
            def_tag = " (def)" if mid == effective_smart.get(role) else ""
            marker = ">" if idx == sel_idx else " "
            mtag = _short_model_tag(mid, models_catalog)
            line = f"{marker} {role:<12} {mtag}{def_tag}"
            color = "yellow" if idx == sel_idx else "white"
            screen.put(2, row, line[: max(20, screen.width - 4)], color, bold=(idx == sel_idx))
            row += 1
    else:
        screen.put(
            2,
            dash_y + 1,
            f"Mode: {'OFFLINE (Old Law)' if budget.offline else 'LIVE'}  "
            f"Meter: {budget.divine_attention_bar()}",
            "cyan",
        )
        max_line = max(20, screen.width - 4)
        row = dash_y + 3 if screen.height >= 28 else dash_y + 2
        total_all, local_all = budget.total_tokens_all(), budget.total_local_tokens_all()
        reserve_bottom = 3 if total_all or local_all else 2
        avail_rows = max(1, (screen.height - reserve_bottom) - row)
        start_idx = 0
        if sel_idx >= avail_rows:
            start_idx = sel_idx - avail_rows + 1
        visible_roles = roles[start_idx : start_idx + avail_rows]
        for v_i, role in enumerate(visible_roles):
            idx = start_idx + v_i
            cap = budget.caps.get(role, int((ROLE_DEFAULTS.get(role) or {}).get("cap", 0)))
            used = budget.used.get(role, 0)
            toks = budget.tokens.get(role, 0)
            cached = budget.cached_tokens.get(role, 0)
            rcfg = roles_cfg.get(role) if isinstance(roles_cfg.get(role), dict) else {}
            mid = str(rcfg.get("model") or (ROLE_DEFAULTS.get(role) or {}).get("model", ""))
            is_def = mid == effective_smart.get(role)
            def_tag = "*" if is_def else " "
            mtag = _short_model_tag(mid, models_catalog)
            marker = ">" if idx == sel_idx else " "
            stats_full = f"{used:>3}/{cap:<3} calls  {toks:>7} tokens"
            stats_short = f"{used:>3}/{cap:<3}  {toks:>7} tokens"
            local = budget.local_tokens.get(role, 0)
            extras = [(cached, "cached")] * (cached > 0) + [(local, "local")] * (local > 0)
            if extras:
                extra = ", ".join(f"+{n} {what}" for n, what in extras)
                short = ", ".join(f"+{n}{what[0]}" for n, what in extras)
                candidates = (
                    f"{marker} {role:<12} {mtag:<16}{def_tag} {stats_full}  "
                    f"({extra})",
                    f"{marker} {role:<12} {mtag:<15} {stats_short}  "
                    f"({extra})",
                    f"{marker} {role:<12} {stats_short}  ({extra})",
                    f"{marker} {role:<12} {stats_short} ({short})",
                )
            else:
                candidates = (
                    f"{marker} {role:<12} {mtag:<16}{def_tag} {stats_full}",
                    f"{marker} {role:<12} {mtag:<14} {stats_short}",
                    f"{marker} {role:<12} {stats_full}",
                    f"{marker} {role:<12} {stats_short}",
                )
            line = candidates[-1]
            for cand in candidates:
                if len(cand) <= max_line:
                    line = cand
                    break
            color = "yellow" if idx == sel_idx else "white"
            screen.put(2, row, line[:max_line], color, bold=(idx == sel_idx))
            row += 1
        if total_all or local_all:
            summary_row = row + 1 if row + 1 <= screen.height - 3 else row
            if summary_row <= screen.height - 3:
                cached_all = budget.total_cached_tokens_all()
                summary = f"Total: {total_all} new tokens, plus {cached_all} cached"
                if local_all:
                    summary += f". Local: {local_all}"
                screen.put(4, summary_row, summary[:max_line], "cyan")

    # Tall screens already show the summary under the settings.
    if status_note and not (summary_shown and status_note == preset_summary(preset)):
        screen.put(2, screen.height - 2, status_note[: screen.width - 4], "green")
    screen.put(
        0,
        screen.height - 1,
        format_hint_bar(
            (
                "[ENTER] model",
                "[d] default",
                "[c/x] clear",
                "[s] save",
                "[ESC/q/=] close",
                "[UP/DOWN] task",
                "[o] AI models",
                "[t] theme",
                "[v] deco",
                "[g] glyphs",
                "[l] local",
                "[L] local model",
                "[n] narrator",
                "[p] chat",
                "[a] art",
                "[r] style",
                "[+/-] limit",
            ),
            screen.width,
        ),
        "cyan",
    )
    screen.refresh()


def run_settings_view(
    screen: Screen,
    settings: dict[str, Any],
    *,
    budget: BudgetManager | None = None,
    path: Path | None = None,
    models_catalog: Sequence[tuple[str, str]] | None = None,
    local_models: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Run the interactive settings loop with per-task model switching and counter clearing."""
    pulled_local = (
        list(local_models) if local_models is not None else _probe_local_models(settings)
    )
    cloud_catalog = list(models_catalog) if models_catalog else list(FALLBACK_MODELS)
    sel_idx = 0
    note = ""
    own_roles: dict[str, Any] | None = None

    def _relabel(available: Sequence[str]) -> None:
        nonlocal own_roles
        settings["model_preset"] = match_model_preset(settings, available)
        if settings["model_preset"] == CUSTOM:
            own_roles = copy.deepcopy(settings["roles"])

    # Universes that arrived since the start of the game bring their themes along.
    refresh_world_themes()
    local_enabled = bool((settings.get("local_ai") or {}).get("enabled", True))
    _relabel(pulled_local if local_enabled else [])

    while True:
        roles = _role_list(budget)
        if roles:
            sel_idx = max(0, min(sel_idx, len(roles) - 1))
        lai = settings.get("local_ai") if isinstance(settings.get("local_ai"), dict) else {}
        eff_local = pulled_local if bool(lai.get("enabled", True)) else []
        smart_map = compute_smart_role_models(settings, eff_local)
        render_settings(
            screen,
            settings,
            budget,
            status_note=note,
            selected_role_idx=sel_idx,
            smart_map=smart_map,
            models_catalog=cloud_catalog,
        )
        key = menu_key(screen.get_key())
        note = ""
        if key in ("ESC", "q", "="):
            return settings
        if key in ("DOWN", "SCROLL_DOWN") and roles:
            sel_idx = (sel_idx + 1) % len(roles)
        elif key in ("UP", "SCROLL_UP") and roles:
            sel_idx = (sel_idx - 1) % len(roles)
        elif key == "ENTER" and roles:
            role = roles[sel_idx]
            roles_cfg = settings.setdefault("roles", {})
            rcfg = roles_cfg.setdefault(role, dict(ROLE_DEFAULTS.get(role) or {}))
            cur_mid = str(rcfg.get("model") or (ROLE_DEFAULTS.get(role) or {}).get("model", ""))
            smart_mid = smart_map.get(role, cur_mid)
            picker_items = _picker_entries_for_role(role, smart_mid, eff_local, cloud_catalog)
            picked = run_model_picker(
                screen, picker_items, cur_mid, role_label=role
            )
            if picked is not None:
                chosen = smart_mid if picked == _SMART_DEFAULT_ID else picked
                rcfg["model"] = chosen
                _relabel(eff_local)
                if picked == _SMART_DEFAULT_ID:
                    note = f"{role} -> (default) {model_display_name(chosen, cloud_catalog)}"
                else:
                    note = f"{role} -> {model_display_name(chosen, cloud_catalog)}"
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
        elif key == "x" and roles:
            role = roles[sel_idx]
            if budget is not None:
                budget.reset_counters(role)
                note = f"Cleared counters for '{role}'."
            else:
                note = "No active AI budget counters to clear."
        elif key == "t":
            cur = str(settings.get("theme", DEFAULT_THEME))
            themes = all_themes()
            idx = (themes.index(cur) + 1) % len(themes) if cur in themes else 0
            settings["theme"] = themes[idx]
            set_active_deco(
                resolve_world_deco(
                    setting=str(settings.get("deco_theme", "auto")),
                    color_theme=str(settings.get("theme", DEFAULT_THEME)),
                )
            )
        elif key == "v":
            cur = str(settings.get("deco_theme", "auto"))
            borders = all_deco_themes()
            idx = (borders.index(cur) + 1) % len(borders) if cur in borders else 0
            settings["deco_theme"] = borders[idx]
            set_active_deco(
                resolve_world_deco(
                    setting=str(settings.get("deco_theme", "auto")),
                    color_theme=str(settings.get("theme", DEFAULT_THEME)),
                )
            )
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
        elif key == "r":
            settings["art_style"] = (
                "ascii" if settings.get("art_style", "blocks") == "blocks" else "blocks"
            )
        elif key == "n":
            settings["gm_narrator_ai"] = not bool(settings.get("gm_narrator_ai", True))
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
