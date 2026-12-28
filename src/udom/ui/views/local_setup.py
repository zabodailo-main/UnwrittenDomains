"""Animated startup wizard for checking, agy-reviewing, and installing local Ollama LLM."""

from __future__ import annotations

import textwrap
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

from udom.ai.local_setup import (
    LocalRequirementReport,
    LocalSetupPlan,
    build_fallback_setup_plan,
    check_local_ai_requirements,
    consult_agy_for_setup_plan,
    run_local_ai_setup,
)
from udom.config import save_settings
from udom.ui.screen import Screen
from udom.ui.views.frame import render_fairy_frame, wait_animated_key
from udom.ui.views.status import format_hint_bar

if TYPE_CHECKING:
    from udom.ai.provider import AIProvider

_SPINNER = "|/-\\"


def _plan_lines(
    report: LocalRequirementReport,
    plan: LocalSetupPlan,
    width: int,
) -> list[tuple[str, str, bool]]:
    wrap_w = max(24, width - 2)
    lines: list[tuple[str, str, bool]] = []

    def _add(text: str, color: str = "white", bold: bool = False, indent: str = "") -> None:
        wrapped = textwrap.wrap(text, width=wrap_w, initial_indent=indent, subsequent_indent=indent)
        for ln in wrapped or [""]:
            lines.append((ln, color, bold))

    badge = "[Plan reviewed by agy]" if plan.consulted_agy else "[Local system assessment]"
    _add(badge, "cyan" if plan.consulted_agy else "grey", bold=True)
    sp = report.specs
    host_line = (
        f"Host: {sp.os_name}/{sp.arch}, {sp.cpu_cores} cores, "
        f"{sp.avail_ram_gb:.1f}/{sp.total_ram_gb:.1f} GB RAM free, "
        f"{sp.free_disk_gb:.1f} GB disk free"
        if sp.total_ram_gb > 0
        else (
            f"Host: {sp.os_name}/{sp.arch}, {sp.cpu_cores} cores, "
            f"{sp.free_disk_gb:.1f} GB disk free"
        )
    )
    _add(host_line, "grey")
    _add(f"Missing: {', '.join(report.missing)}", "yellow")
    lines.append(("", "white", False))
    _add(plan.summary, "white")
    lines.append(("", "white", False))

    _add("What will be done:", "yellow", bold=True)
    for idx, step in enumerate(plan.steps, start=1):
        _add(f"{idx}. {step}", "white", indent="  ")
    lines.append(("", "white", False))

    _add(f"Disk impact: {plan.disk_impact}", "cyan")
    _add(f"RAM impact: {plan.ram_impact}", "cyan")
    _add(f"CPU/GPU impact: {plan.cpu_impact}", "cyan")
    lines.append(("", "white", False))
    _add(f"Recommendation: {plan.recommendation}", "green", bold=True)
    return lines


def render_local_setup_consult(
    screen: Screen,
    report: LocalRequirementReport,
    *,
    tick: int = 0,
) -> None:
    """Render the animated screen shown while consulting ``agy`` about missing local LLM deps."""
    box = render_fairy_frame(
        screen,
        "Local LLM Setup",
        tick=tick,
        motif="stars",
        accent="cyan",
        show_crest=(screen.height >= 28),
        footer=format_hint_bar(("[ESC] skip consultation",), screen.width),
    )
    spin = _SPINNER[tick % len(_SPINNER)]
    cur_y = box.top + 1
    screen.put(
        box.left + 1,
        cur_y,
        f"Consulting agy on local LLM requirements... {spin}"[: box.width - 2],
        "yellow",
        bold=True,
    )
    cur_y += 2
    screen.put(
        box.left + 1,
        cur_y,
        f"Target model: {report.model} @ {report.host}"[: box.width - 2],
        "white",
    )
    cur_y += 1
    screen.put(
        box.left + 1,
        cur_y,
        f"Missing: {', '.join(report.missing)}"[: box.width - 2],
        "cyan",
    )
    screen.refresh()


def render_local_setup_plan(
    screen: Screen,
    report: LocalRequirementReport,
    plan: LocalSetupPlan,
    *,
    offset: int = 0,
    tick: int = 0,
) -> int:
    """Render the scrollable local LLM setup plan and impact report. Returns max scroll offset."""
    footer = format_hint_bar(
        ("[y/ENTER] proceed", "[s/ESC] skip", "[d] disable", "[j/k] scroll"),
        screen.width,
    )
    box = render_fairy_frame(
        screen,
        "Local LLM Setup",
        tick=tick,
        motif="stars",
        accent="cyan",
        show_crest=False,
        footer=footer,
    )
    styled = _plan_lines(report, plan, box.width)
    page_h = max(1, box.height)
    max_off = max(0, len(styled) - page_h)
    cur_off = max(0, min(offset, max_off))
    for i, (text, color, bold) in enumerate(styled[cur_off : cur_off + page_h]):
        if text:
            screen.put(box.left + 1, box.top + i, text[: box.width - 2], color, bold=bold)
    screen.refresh()
    return max_off


def render_local_setup_progress(
    screen: Screen,
    report: LocalRequirementReport,
    lines: list[str],
    *,
    done: bool = False,
    ok: bool = True,
    tick: int = 0,
) -> None:
    """Render live installation progress inside a fairy frame."""
    footer = (
        format_hint_bar(("[ENTER] continue",), screen.width)
        if done
        else format_hint_bar(("[ESC] cancel",), screen.width)
    )
    box = render_fairy_frame(
        screen,
        "Installing Local LLM",
        tick=tick,
        motif="stars",
        accent=("green" if (done and ok) else ("red" if done else "cyan")),
        show_crest=False,
        footer=footer,
    )
    spin = _SPINNER[tick % len(_SPINNER)]
    if done:
        head = (
            f"Local LLM '{report.model}' is ready."
            if ok
            else f"Local LLM setup stopped for '{report.model}'."
        )
        head_col = "green" if ok else "red"
    else:
        head = f"Setting up Ollama & '{report.model}'... {spin}"
        head_col = "yellow"
    screen.put(box.left + 1, box.top, head[: box.width - 2], head_col, bold=True)
    max_rows = max(1, box.height - 2)
    tail = lines[-max_rows:]
    for i, line in enumerate(tail):
        screen.put(box.left + 1, box.top + 2 + i, line[: box.width - 2], "white")
    screen.refresh()


def _consult_with_ui(
    screen: Screen,
    report: LocalRequirementReport,
    agy_backend: AIProvider | None,
) -> LocalSetupPlan:
    if agy_backend is None or not bool(getattr(screen, "supports_animation", False)):
        return consult_agy_for_setup_plan(report, agy_backend)

    box: dict[str, LocalSetupPlan | None] = {"plan": None}
    skipped = {"yes": False}

    def _worker() -> None:
        box["plan"] = consult_agy_for_setup_plan(report, agy_backend)

    thread = threading.Thread(target=_worker, name="udom-local-ai-consult", daemon=True)
    thread.start()
    poll_fn = getattr(screen, "poll_key", None)
    tick = 0
    while thread.is_alive():
        render_local_setup_consult(screen, report, tick=tick)
        tick += 1
        key = poll_fn(120) if callable(poll_fn) else None
        if key == "ESC":
            skipped["yes"] = True
            cancel_fn = getattr(agy_backend, "cancel", None)
            if callable(cancel_fn):
                cancel_fn()
            break
    if skipped["yes"]:
        return build_fallback_setup_plan(report)
    thread.join()
    return box["plan"] or build_fallback_setup_plan(report)


def _install_with_ui(
    screen: Screen,
    report: LocalRequirementReport,
) -> tuple[bool, str]:
    lines: list[str] = []
    lock = threading.Lock()

    def _emit(msg: str) -> None:
        with lock:
            lines.append(msg)
            if len(lines) > 200:
                del lines[:-200]

    if not bool(getattr(screen, "supports_animation", False)):
        ok, msg = run_local_ai_setup(report, on_progress=_emit)
        _emit(msg)
        render_local_setup_progress(screen, report, list(lines), done=True, ok=ok, tick=0)
        return ok, msg

    cancel_event = threading.Event()
    result_box: dict[str, tuple[bool, str]] = {"res": (False, "Setup did not finish.")}

    def _worker() -> None:
        result_box["res"] = run_local_ai_setup(
            report, on_progress=_emit, cancel_event=cancel_event
        )

    thread = threading.Thread(target=_worker, name="udom-local-ai-install", daemon=True)
    thread.start()
    poll_fn = getattr(screen, "poll_key", None)
    tick = 0
    while thread.is_alive():
        with lock:
            snap = list(lines)
        render_local_setup_progress(screen, report, snap, done=False, ok=True, tick=tick)
        tick += 1
        key = poll_fn(120) if callable(poll_fn) else None
        if key == "ESC":
            cancel_event.set()
    thread.join()
    ok, msg = result_box["res"]
    _emit(msg)
    tick = 0
    while True:
        with lock:
            snap = list(lines)
        key, tick = wait_animated_key(
            screen,
            lambda t, _snap=snap: render_local_setup_progress(
                screen, report, _snap, done=True, ok=ok, tick=t
            ),
            start_tick=tick,
        )
        if key in ("ENTER", "ESC", " "):
            break
    return ok, msg


def run_local_setup_wizard(
    screen: Screen,
    settings: dict[str, Any],
    *,
    agy_backend: AIProvider | None = None,
    settings_path: Path | None = None,
) -> tuple[str, str]:
    """Check local LLM requirements on startup, consult ``agy``, prompt, and install if approved.

    Returns ``(status, message)`` where ``status`` is one of
    ``"ready"``, ``"skipped"``, ``"disabled"``, or ``"failed"``.
    """
    lai = settings.get("local_ai") if isinstance(settings.get("local_ai"), dict) else {}
    host = str(lai.get("host") or "http://localhost:11434")
    model = str(lai.get("model") or "phi4-mini")
    report = check_local_ai_requirements(host, model)
    if not report.needs_setup:
        return "ready", ""

    plan = _consult_with_ui(screen, report, agy_backend)
    offset = 0
    tick = 0
    while True:
        max_off = render_local_setup_plan(screen, report, plan, offset=offset, tick=tick)
        key, tick = wait_animated_key(
            screen,
            lambda t, _off=offset: render_local_setup_plan(
                screen, report, plan, offset=_off, tick=t
            ),
            start_tick=tick,
        )
        if key in ("j", "DOWN", "SCROLL_DOWN"):
            offset = min(max_off, offset + 1)
        elif key in ("k", "UP", "SCROLL_UP"):
            offset = max(0, offset - 1)
        elif key in ("s", "S", "ESC", "n", "N"):
            return "skipped", ""
        elif key in ("d", "D"):
            lai_mut = settings.setdefault("local_ai", {})
            if isinstance(lai_mut, dict):
                lai_mut["enabled"] = False
            save_settings(settings, path=settings_path)
            return "disabled", ""
        elif key in ("y", "Y", "ENTER"):
            ok, msg = _install_with_ui(screen, report)
            return ("ready" if ok else "failed"), msg
