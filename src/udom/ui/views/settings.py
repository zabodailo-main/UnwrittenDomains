"""Interactive settings view and AI budget/token dashboard."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from udom.ai.budget import BudgetManager
from udom.config import save_settings
from udom.ui.screen import Screen
from udom.ui.themes import GLYPH_MODES, THEMES
from udom.ui.views.status import format_hint_bar


def render_settings(
    screen: Screen,
    settings: dict[str, Any],
    budget: BudgetManager | None = None,
    *,
    status_note: str = "",
) -> None:
    """Render display/accessibility settings alongside AI budget usage."""
    screen.clear()
    screen.put(2, 0, "=== Settings & AI Budget ===", "yellow", bold=True)

    theme = str(settings.get("theme", "default"))
    glyph_mode = str(settings.get("glyph_mode", "ascii"))
    timeout_s = float(settings.get("mists_timeout_s", 20.0))
    pinned = bool(settings.get("gm_chat_pinned", False))
    auto_art = bool(settings.get("auto_illustrate_mentions", True))
    art_style = str(settings.get("art_style", "ascii"))
    narrator_ai = bool(settings.get("gm_narrator_ai", True))
    local_ai = settings.get("local_ai") if isinstance(settings.get("local_ai"), dict) else {}
    local_on = bool(local_ai.get("enabled", True))
    local_model = str(local_ai.get("model", "phi4-mini"))
    local_host = str(local_ai.get("host", "http://localhost:11434"))

    screen.put(2, 2, f"[t] Color Theme   : {theme}", "white")
    screen.put(2, 3, f"[g] Glyph Mode    : {glyph_mode}", "white")
    screen.put(2, 4, f"[+/-] Mists Limit : {timeout_s:.1f} s", "white")
    screen.put(2, 5, f"[p] Keep GM Chat  : {'ON' if pinned else 'OFF'}", "white")
    screen.put(2, 6, f"[a] Auto Pictures : {'ON' if auto_art else 'OFF'}", "white")
    screen.put(
        2, 7, f"[r] Pixel Art     : {'ON' if art_style == 'blocks' else 'OFF'}", "white"
    )
    screen.put(2, 8, f"[n] Narrator AI   : {'ON' if narrator_ai else 'OFF'}", "white")
    local_line = (
        f"[l] Local Ollama  : {'ON' if local_on else 'OFF'} ({local_model} @ {local_host})"
    )
    screen.put(2, 9, local_line[: max(20, screen.width - 4)], "white")

    screen.put(2, 11, "--- AI Budget Dashboard ---", "yellow", bold=True)
    if budget is None:
        screen.put(2, 12, "Offline / no active AI budget tracked.", "grey")
    else:
        screen.put(
            2,
            12,
            f"Mode: {'OFFLINE (Old Law)' if budget.offline else 'LIVE'}  "
            f"Meter: {budget.divine_attention_bar()}",
            "cyan",
        )
        max_line = max(20, screen.width - 4)
        row = 14 if screen.height >= 28 else 13
        for role in sorted(budget.caps.keys()):
            if row >= screen.height - 3:
                break
            cap = budget.caps[role]
            used = budget.used.get(role, 0)
            toks = budget.tokens.get(role, 0)
            cached = budget.cached_tokens.get(role, 0)
            uncached = budget.uncached_tokens(role)
            base = f"{role:<12} {used:>3}/{cap:<3} calls  {toks:>7} tokens"
            line = base
            if cached > 0:
                for cand in (
                    f"{base}  ({uncached} uncached, {cached} cached)",
                    f"{base}  ({uncached} new, {cached} cached)",
                    f"{base} ({uncached}u/{cached}c)",
                ):
                    if len(cand) <= max_line:
                        line = cand
                        break
            screen.put(4, row, line[:max_line], "white")
            row += 1
        total_all = budget.total_tokens_all()
        if total_all > 0:
            summary_row = row + 1 if row + 1 <= screen.height - 3 else row
            if summary_row <= screen.height - 3:
                uncached_all = budget.total_uncached_tokens_all()
                cached_all = budget.total_cached_tokens_all()
                summary = (
                    f"Total: {total_all} tokens ({uncached_all} uncached, {cached_all} cached)"
                )
                screen.put(4, summary_row, summary[:max_line], "cyan")

    if status_note:
        screen.put(2, screen.height - 2, status_note[: screen.width - 4], "green")
    screen.put(
        0,
        screen.height - 1,
        format_hint_bar(
            (
                "[t] theme",
                "[g] glyphs",
                "[p] pin",
                "[a] art",
                "[s] save",
                "[ESC/q/=] close",
                "[n] narrator",
                "[r] style",
                "[l] local",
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
) -> dict[str, Any]:
    """Run the interactive settings loop, saving to JSON on ``s``."""
    note = ""
    while True:
        render_settings(screen, settings, budget, status_note=note)
        key = screen.get_key()
        note = ""
        if key in ("ESC", "q", "="):
            return settings
        if key == "t":
            cur = str(settings.get("theme", "default"))
            idx = (THEMES.index(cur) + 1) % len(THEMES) if cur in THEMES else 0
            settings["theme"] = THEMES[idx]
        elif key == "g":
            cur = str(settings.get("glyph_mode", "ascii"))
            idx = (GLYPH_MODES.index(cur) + 1) % len(GLYPH_MODES) if cur in GLYPH_MODES else 0
            settings["glyph_mode"] = GLYPH_MODES[idx]
        elif key == "p":
            settings["gm_chat_pinned"] = not bool(settings.get("gm_chat_pinned", False))
        elif key == "a":
            settings["auto_illustrate_mentions"] = not bool(
                settings.get("auto_illustrate_mentions", True)
            )
        elif key == "r":
            settings["art_style"] = (
                "ascii" if settings.get("art_style", "ascii") == "blocks" else "blocks"
            )
        elif key == "n":
            settings["gm_narrator_ai"] = not bool(settings.get("gm_narrator_ai", True))
        elif key == "l":
            lai = settings.setdefault("local_ai", {})
            if isinstance(lai, dict):
                lai["enabled"] = not bool(lai.get("enabled", True))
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
