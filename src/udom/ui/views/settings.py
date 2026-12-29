"""Interactive settings view, per-task model allocator, and AI budget/token dashboard."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from udom.ai.agy_info import FALLBACK_MODELS, model_display_name
from udom.ai.budget import BudgetManager
from udom.ai.ollama_backend import (
    DEFAULT_LOCAL_HOST,
    IMAGE_ROLES,
    check_ollama_health,
    format_local_model_id,
    is_local_model,
    strip_local_prefix,
)
from udom.config import (
    LOCAL_AI_DEFAULTS,
    ROLE_DEFAULTS,
    apply_smart_role_defaults,
    compute_smart_role_models,
    roles_match_smart_defaults,
    save_settings,
)
from udom.ui.deco import DECO_THEMES
from udom.ui.screen import Screen
from udom.ui.themes import GLYPH_MODES, THEMES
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
            for tag in ("phi4-mini", "qwen3.5:4b"):
                mid = format_local_model_id(tag)
                if mid not in seen:
                    entries.append((mid, f"Local: {tag} (pull)"))
                    seen.add(mid)
    for mid, label in cloud_catalog:
        if mid not in seen:
            entries.append((mid, label))
            seen.add(mid)
    return entries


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
    screen.clear()
    screen.put(2, 0, "=== Settings & AI Budget ===", "yellow", bold=True)

    theme = str(settings.get("theme", "default"))
    deco_theme = str(settings.get("deco_theme", "auto"))
    glyph_mode = str(settings.get("glyph_mode", "ascii"))
    timeout_s = float(settings.get("mists_timeout_s", 20.0))
    pinned = bool(settings.get("gm_chat_pinned", True))
    auto_art = bool(settings.get("auto_illustrate_mentions", True))
    art_style = str(settings.get("art_style", "blocks"))
    narrator_ai = bool(settings.get("gm_narrator_ai", True))
    smart_on = bool(settings.get("smart_model_defaults", True))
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
        screen.put(2, 2, f"[t] Color Theme   : {theme}", "white")
        screen.put(2, 3, f"[g] Glyph Mode    : {glyph_mode}", "white")
        screen.put(2, 4, f"[+/-] Mists Limit : {timeout_s:.1f} s", "white")
        screen.put(2, 5, f"[p] Keep GM Chat  : {'ON' if pinned else 'OFF'}", "white")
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
            f"[d] Smart Models  : {'ON (default)' if smart_on else 'OFF (custom)'}",
            "green" if smart_on else "yellow",
        )
        short_host = local_host.replace("http://", "").replace("https://", "")
        state_lbl = "ON" if local_on else "OFF"
        local_line = f"[l] Local Ollama  : {state_lbl} ({local_model} @ {short_host})"
        if len(local_line) > max_col2:
            local_line = f"[l] Local Ollama  : {state_lbl} ({local_model})"
        screen.put(col2, 5, local_line[:max_col2], "white")
        screen.put(col2, 6, f"[v] Deco Theme    : {deco_theme}", "white")
        dash_y = 8
    else:
        screen.put(2, 2, f"[t] Color Theme   : {theme}", "white")
        screen.put(2, 3, f"[g] Glyph Mode    : {glyph_mode}", "white")
        screen.put(2, 4, f"[+/-] Mists Limit : {timeout_s:.1f} s", "white")
        screen.put(2, 5, f"[p] Keep GM Chat  : {'ON' if pinned else 'OFF'}", "white")
        screen.put(2, 6, f"[a] Auto Pictures : {'ON' if auto_art else 'OFF'}", "white")
        screen.put(
            2, 7, f"[r] Pixel Art     : {'ON' if art_style == 'blocks' else 'OFF'}", "white"
        )
        screen.put(2, 8, f"[n] Narrator AI   : {'ON' if narrator_ai else 'OFF'}", "white")
        screen.put(
            2,
            9,
            f"[d] Smart Models  : {'ON (default)' if smart_on else 'OFF (custom)'}",
            "green" if smart_on else "yellow",
        )
        local_line = (
            f"[l] Local Ollama  : {'ON' if local_on else 'OFF'} "
            f"({local_model} @ {local_host})"
        )
        screen.put(2, 10, local_line[: max(20, screen.width - 4)], "white")
        screen.put(2, 11, f"[v] Deco Theme    : {deco_theme}", "white")
        dash_y = 12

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

    if status_note:
        screen.put(2, screen.height - 2, status_note[: screen.width - 4], "green")
    screen.put(
        0,
        screen.height - 1,
        format_hint_bar(
            (
                "[ENTER/m] model",
                "[d] default",
                "[c/x] clear",
                "[s] save",
                "[ESC/q/=] close",
                "[j/k] task",
                "[t] theme",
                "[v] deco",
                "[g] glyphs",
                "[l] local",
                "[n] narrator",
                "[p] pin",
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
        key = screen.get_key()
        note = ""
        if key in ("ESC", "q", "="):
            return settings
        if key in ("j", "DOWN", "SCROLL_DOWN") and roles:
            sel_idx = (sel_idx + 1) % len(roles)
        elif key in ("k", "UP", "SCROLL_UP") and roles:
            sel_idx = (sel_idx - 1) % len(roles)
        elif key in ("ENTER", "m") and roles:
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
                settings["smart_model_defaults"] = roles_match_smart_defaults(
                    settings, eff_local
                )
                if picked == _SMART_DEFAULT_ID:
                    note = f"{role} -> (default) {model_display_name(chosen, cloud_catalog)}"
                else:
                    note = f"{role} -> {model_display_name(chosen, cloud_catalog)}"
        elif key == "d":
            apply_smart_role_defaults(settings, eff_local)
            note = "Applied smart (default) model allocation."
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
            cur = str(settings.get("theme", "default"))
            idx = (THEMES.index(cur) + 1) % len(THEMES) if cur in THEMES else 0
            settings["theme"] = THEMES[idx]
        elif key == "v":
            cur = str(settings.get("deco_theme", "auto"))
            idx = (DECO_THEMES.index(cur) + 1) % len(DECO_THEMES) if cur in DECO_THEMES else 0
            settings["deco_theme"] = DECO_THEMES[idx]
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
                if settings.get("smart_model_defaults", True):
                    apply_smart_role_defaults(settings, pulled_local if new_state else ())
                    note = (
                        "Local Ollama ON; smart defaults updated."
                        if new_state
                        else "Local Ollama OFF; smart defaults moved to agy."
                    )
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
