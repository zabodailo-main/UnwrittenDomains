"""Animated startup wizard for checking, agy-reviewing, and installing local Ollama LLM."""

from __future__ import annotations

import inspect
import textwrap
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

from udom.ai.local_setup import (
    LocalRequirementReport,
    LocalSetupPlan,
    LocalTroubleshootReport,
    SetupProgress,
    SmokeTestResult,
    apply_safe_fix_action,
    build_fallback_setup_plan,
    build_fallback_troubleshoot,
    check_local_ai_requirements,
    consult_agy_for_setup_plan,
    consult_agy_for_troubleshoot,
    format_bytes,
    format_eta,
    format_speed,
    is_local_ai_verified,
    record_local_ai_verified,
    run_local_ai_setup,
    save_code_change_proposal,
    verify_local_inference,
)
from udom.ai.ollama_backend import is_localhost_url
from udom.config import DEFAULT_LOCAL_MODEL, save_settings
from udom.ui.keymap import menu_key
from udom.ui.screen import Screen
from udom.ui.views.frame import render_fairy_frame, wait_animated_key
from udom.ui.views.status import format_hint_bar

if TYPE_CHECKING:
    from udom.ai.provider import AIProvider

_SPINNER = "|/-\\"
# Longer lines are hard to read on a wide terminal.
_READABLE_COLS = 100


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
    box = box.centered(_READABLE_COLS)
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
        ("[y/ENTER] proceed", "[s/ESC] skip", "[d] disable", "[UP/DOWN] scroll"),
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
    box = box.centered(_READABLE_COLS)
    styled = _plan_lines(report, plan, box.width)
    page_h = max(1, box.height)
    max_off = max(0, len(styled) - page_h)
    cur_off = max(0, min(offset, max_off))
    for i, (text, color, bold) in enumerate(styled[cur_off : cur_off + page_h]):
        if text:
            screen.put(box.left + 1, box.top + i, text[: box.width - 2], color, bold=bold)
    screen.refresh()
    return max_off


def _render_progress_bar(
    screen: Screen,
    x: int,
    y: int,
    width: int,
    progress: SetupProgress,
    *,
    done: bool,
    ok: bool,
    tick: int,
) -> None:
    if width < 18:
        return
    if progress.total > 0:
        ratio = max(0.0, min(1.0, progress.completed / progress.total))
        pct_txt = f"{ratio * 100:5.1f}%"
        is_bytes = progress.stage in ("download", "pull") and progress.total > 100
        parts = [pct_txt]
        if is_bytes:
            parts.append(f"{format_bytes(progress.completed)} / {format_bytes(progress.total)}")
        spd = format_speed(progress.speed_bps)
        if spd and not done:
            parts.append(spd)
        eta = format_eta(progress.eta_s)
        if eta and not done and ratio < 1.0:
            parts.append(f"ETA {eta}")
        stats = "  ".join(parts)
        while len(stats) > width - 16 and len(parts) > 1:
            parts.pop()
            stats = "  ".join(parts)
        bar_w = max(12, min(34, width - len(stats) - 4))
        if bar_w + 2 + 2 + len(stats) > width:
            bar_w = max(8, width - len(stats) - 4)
        filled = int(round(ratio * bar_w))
        empty = max(0, bar_w - filled)
        fill_col = "green" if done and ok else ("red" if done else "cyan")
        screen.put(x, y, "[", "grey")
        if filled:
            screen.put(x + 1, y, "#" * filled, fill_col, bold=True)
        if empty:
            screen.put(x + 1 + filled, y, "." * empty, "grey")
        screen.put(x + 1 + bar_w, y, "]", "grey")
        screen.put(x + bar_w + 3, y, stats[: max(0, width - bar_w - 3)], "white")
        return

    bar_w = max(12, min(30, width // 2))
    if done:
        fill_col = "green" if ok else "red"
        screen.put(x, y, "[", "grey")
        screen.put(x + 1, y, "#" * bar_w, fill_col, bold=True)
        screen.put(x + 1 + bar_w, y, "]", "grey")
        return
    pulse_w = max(3, bar_w // 4)
    pos = tick % max(1, bar_w - pulse_w + 1)
    screen.put(x, y, "[", "grey")
    if pos:
        screen.put(x + 1, y, "." * pos, "grey")
    screen.put(x + 1 + pos, y, "=" * pulse_w, "cyan", bold=True)
    rem = bar_w - pos - pulse_w
    if rem > 0:
        screen.put(x + 1 + pos + pulse_w, y, "." * rem, "grey")
    screen.put(x + 1 + bar_w, y, "]", "grey")
    if progress.detail:
        tail_x = x + bar_w + 3
        max_tail = max(0, width - bar_w - 3)
        if max_tail > 0:
            screen.put(tail_x, y, progress.detail[:max_tail], "grey")


def render_local_setup_progress(
    screen: Screen,
    report: LocalRequirementReport,
    lines: list[str],
    *,
    progress: SetupProgress | None = None,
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
    box = box.centered(_READABLE_COLS)
    inner_w = max(1, box.width - 2)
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
    screen.put(box.left + 1, box.top, head[:inner_w], head_col, bold=True)

    log_top = box.top + 2
    if progress is not None:
        if progress.stage_total > 0 and progress.stage_index > 0:
            stage_head = f"Step {progress.stage_index}/{progress.stage_total}: {progress.label}"
        else:
            stage_head = progress.label or "Working"
        detail_suffix = (
            f" ({progress.detail})"
            if progress.detail and progress.total > 0
            else ""
        )
        screen.put(box.left + 1, box.top + 2, stage_head[:inner_w], "white", bold=True)
        if detail_suffix and len(stage_head) + len(detail_suffix) <= inner_w:
            screen.put(
                box.left + 1 + len(stage_head),
                box.top + 2,
                detail_suffix[: inner_w - len(stage_head)],
                "grey",
            )
        _render_progress_bar(
            screen,
            box.left + 1,
            box.top + 3,
            inner_w,
            progress,
            done=done,
            ok=ok,
            tick=tick,
        )
        if box.height >= 6:
            screen.put(box.left + 1, box.top + 5, "." * inner_w, "grey")
            log_top = box.top + 6
        else:
            log_top = box.top + 5

    max_rows = max(1, (box.top + box.height) - log_top)
    if log_top < box.top + box.height:
        tail = lines[-max_rows:]
        for i, line in enumerate(tail):
            color = "green" if line.startswith("[ok]") else "white"
            screen.put(box.left + 1, log_top + i, line[:inner_w], color)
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


def _accepts_kwarg(fn: Any, kw: str) -> bool:
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    if kw in params:
        return True
    return any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())


def _troubleshoot_lines(
    report: LocalRequirementReport,
    diag: LocalTroubleshootReport,
    width: int,
    *,
    proposal_path: Path | None = None,
) -> list[tuple[str, str, bool]]:
    wrap_w = max(24, width - 2)
    lines: list[tuple[str, str, bool]] = []

    def _add(text: str, color: str = "white", bold: bool = False, indent: str = "") -> None:
        wrapped = textwrap.wrap(text, width=wrap_w, initial_indent=indent, subsequent_indent=indent)
        for ln in wrapped or [""]:
            lines.append((ln, color, bold))

    badge = "[Diagnosed by agy]" if diag.consulted_agy else "[Local diagnostics]"
    _add(badge, "cyan" if diag.consulted_agy else "grey", bold=True)
    _add(f"Phase: {diag.phase} | Cause: {diag.likely_cause_type}", "grey")
    _add(f"Target: {report.model} @ {report.host}", "grey")
    _add(f"Error: {diag.error}", "red")
    lines.append(("", "white", False))
    _add("Diagnosis:", "yellow", bold=True)
    _add(diag.diagnosis, "white")
    lines.append(("", "white", False))

    _add("Checks & Evidence:", "yellow", bold=True)
    for step in diag.steps_documented:
        _add(f"- {step}", "white", indent="  ")

    if diag.safe_fix_action != "none":
        lines.append(("", "white", False))
        _add(f"Suggested Runtime Fix: {diag.safe_fix_action}", "green", bold=True)
        _add(diag.fix_explanation, "white")
    else:
        lines.append(("", "white", False))
        _add(diag.fix_explanation, "grey")

    prop = diag.code_change_proposal
    if prop.has_flaw:
        lines.append(("", "white", False))
        _add(f"Code Change Proposal: {prop.title}", "magenta", bold=True)
        if prop.files:
            _add(f"Files: {', '.join(prop.files)}", "cyan")
        if prop.explanation:
            _add(prop.explanation, "white")
        if prop.proposed_diff_notes:
            _add(f"Proposed change: {prop.proposed_diff_notes}", "cyan")
        if proposal_path is not None:
            _add(f"Saved proposal: {proposal_path}", "green")
    return lines


def render_local_setup_troubleshoot(
    screen: Screen,
    report: LocalRequirementReport,
    diag: LocalTroubleshootReport,
    *,
    proposal_path: Path | None = None,
    offset: int = 0,
    tick: int = 0,
) -> int:
    """Render scrollable diagnostics, runtime fix options, and any code change proposal."""
    hints: list[str] = []
    if diag.safe_fix_action != "none":
        hints.append("[y/ENTER] apply fix")
    hints.extend(("[s/ESC] skip (use agy)", "[d] disable", "[UP/DOWN] scroll"))
    footer = format_hint_bar(tuple(hints), screen.width)
    box = render_fairy_frame(
        screen,
        "Local LLM Diagnostics",
        tick=tick,
        motif="stars",
        accent="yellow" if diag.safe_fix_action != "none" else "red",
        show_crest=False,
        footer=footer,
    )
    box = box.centered(_READABLE_COLS)
    styled = _troubleshoot_lines(report, diag, box.width, proposal_path=proposal_path)
    page_h = max(1, box.height)
    max_off = max(0, len(styled) - page_h)
    cur_off = max(0, min(offset, max_off))
    for i, (text, color, bold) in enumerate(styled[cur_off : cur_off + page_h]):
        if text:
            screen.put(box.left + 1, box.top + i, text[: box.width - 2], color, bold=bold)
    screen.refresh()
    return max_off


def _consult_troubleshoot_with_ui(
    screen: Screen,
    report: LocalRequirementReport,
    phase: str,
    error: str,
    *,
    log_tail: str = "",
    agy_backend: AIProvider | None = None,
) -> LocalTroubleshootReport:
    if agy_backend is None or not bool(getattr(screen, "supports_animation", False)):
        return consult_agy_for_troubleshoot(
            report, phase, error, log_tail=log_tail, agy_backend=agy_backend
        )

    box: dict[str, LocalTroubleshootReport | None] = {"diag": None}
    skipped = {"yes": False}

    def _worker() -> None:
        box["diag"] = consult_agy_for_troubleshoot(
            report, phase, error, log_tail=log_tail, agy_backend=agy_backend
        )

    thread = threading.Thread(target=_worker, name="udom-local-ai-diag", daemon=True)
    thread.start()
    poll_fn = getattr(screen, "poll_key", None)
    tick = 0
    while thread.is_alive():
        frame = render_fairy_frame(
            screen,
            "Local LLM Diagnostics",
            tick=tick,
            motif="stars",
            accent="yellow",
            show_crest=(screen.height >= 28),
            footer=format_hint_bar(("[ESC] skip consultation",), screen.width),
        ).centered(_READABLE_COLS)
        spin = _SPINNER[tick % len(_SPINNER)]
        screen.put(
            frame.left + 1,
            frame.top + 1,
            f"Consulting agy to troubleshoot {phase}... {spin}"[: frame.width - 2],
            "yellow",
            bold=True,
        )
        screen.put(
            frame.left + 1,
            frame.top + 3,
            f"Error: {error}"[: frame.width - 2],
            "red",
        )
        screen.refresh()
        tick += 1
        key = poll_fn(120) if callable(poll_fn) else None
        if key == "ESC":
            skipped["yes"] = True
            cancel_fn = getattr(agy_backend, "cancel", None)
            if callable(cancel_fn):
                cancel_fn()
            break
    if skipped["yes"]:
        return build_fallback_troubleshoot(report, phase, error, log_tail=log_tail)
    thread.join()
    return box["diag"] or build_fallback_troubleshoot(report, phase, error, log_tail=log_tail)


def _verify_with_ui(screen: Screen, report: LocalRequirementReport) -> SmokeTestResult:
    if not bool(getattr(screen, "supports_animation", False)):
        return verify_local_inference(report.host, report.model)

    box: dict[str, SmokeTestResult | None] = {"res": None}

    def _worker() -> None:
        box["res"] = verify_local_inference(report.host, report.model)

    thread = threading.Thread(target=_worker, name="udom-local-ai-verify", daemon=True)
    thread.start()
    poll_fn = getattr(screen, "poll_key", None)
    tick = 0
    prog = SetupProgress(
        stage="server",
        stage_index=1,
        stage_total=1,
        label=f"Verifying '{report.model}' inference",
        detail="sending tiny JSON probe...",
    )
    while thread.is_alive():
        render_local_setup_progress(
            screen,
            report,
            ["Checking live JSON reply and GPU/CPU accelerator..."],
            progress=prog,
            done=False,
            ok=True,
            tick=tick,
        )
        tick += 1
        if callable(poll_fn):
            poll_fn(120)
    thread.join()
    return box["res"] or SmokeTestResult(ok=False, error="Smoke test did not finish.")


def _run_action_with_ui(
    screen: Screen,
    report: LocalRequirementReport,
    action_fn: Any,
) -> tuple[bool, str]:
    lines: list[str] = []
    state: dict[str, SetupProgress | None] = {"progress": None}
    lock = threading.Lock()

    def _emit(msg: str) -> None:
        with lock:
            if not lines or lines[-1] != msg:
                lines.append(msg)
            if len(lines) > 200:
                del lines[:-200]

    def _on_update(prog: SetupProgress) -> None:
        with lock:
            state["progress"] = prog

    call_kwargs: dict[str, Any] = {"on_progress": _emit}
    if _accepts_kwarg(action_fn, "on_update"):
        call_kwargs["on_update"] = _on_update

    if not bool(getattr(screen, "supports_animation", False)):
        ok, msg = action_fn(**call_kwargs)
        _emit(msg)
        with lock:
            snap = list(lines)
            prog = state["progress"]
        render_local_setup_progress(
            screen, report, snap, progress=prog, done=True, ok=ok, tick=0
        )
        return ok, msg

    cancel_event = threading.Event()
    if _accepts_kwarg(action_fn, "cancel_event"):
        call_kwargs["cancel_event"] = cancel_event
    result_box: dict[str, tuple[bool, str]] = {"res": (False, "Operation did not finish.")}

    def _worker() -> None:
        result_box["res"] = action_fn(**call_kwargs)

    thread = threading.Thread(target=_worker, name="udom-local-ai-install", daemon=True)
    thread.start()
    poll_fn = getattr(screen, "poll_key", None)
    tick = 0
    while thread.is_alive():
        with lock:
            snap = list(lines)
            prog = state["progress"]
        render_local_setup_progress(
            screen, report, snap, progress=prog, done=False, ok=True, tick=tick
        )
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
            prog = state["progress"]
        key, tick = wait_animated_key(
            screen,
            lambda t, _snap=snap, _prog=prog: render_local_setup_progress(
                screen, report, _snap, progress=_prog, done=True, ok=ok, tick=t
            ),
            start_tick=tick,
        )
        if key in ("ENTER", "ESC", " "):
            break
    return ok, msg


def _install_with_ui(
    screen: Screen,
    report: LocalRequirementReport,
) -> tuple[bool, str]:
    target = run_local_ai_setup
    if _accepts_kwarg(target, "on_update") and _accepts_kwarg(target, "cancel_event"):
        return _run_action_with_ui(
            screen,
            report,
            lambda *, on_progress=None, on_update=None, cancel_event=None: target(
                report,
                on_progress=on_progress,
                on_update=on_update,
                cancel_event=cancel_event,
            ),
        )
    return _run_action_with_ui(
        screen,
        report,
        lambda *, on_progress=None: target(report, on_progress=on_progress),
    )


def _troubleshoot_loop(
    screen: Screen,
    settings: dict[str, Any],
    report: LocalRequirementReport,
    phase: str,
    error: str,
    *,
    log_tail: str = "",
    agy_backend: AIProvider | None = None,
    settings_path: Path | None = None,
    max_attempts: int = 2,
) -> tuple[str, str]:
    cur_report = report
    cur_phase = phase
    cur_error = error
    cur_tail = log_tail
    for attempt in range(max_attempts + 1):
        diag = _consult_troubleshoot_with_ui(
            screen,
            cur_report,
            cur_phase,
            cur_error,
            log_tail=cur_tail,
            agy_backend=agy_backend,
        )
        proposal_path: Path | None = None
        if diag.code_change_proposal.has_flaw:
            try:
                proposal_path = save_code_change_proposal(
                    diag.code_change_proposal, diag, cur_report
                )
            except OSError:
                proposal_path = None

        offset = 0
        tick = 0
        choice = "skip"
        while True:
            max_off = render_local_setup_troubleshoot(
                screen,
                cur_report,
                diag,
                proposal_path=proposal_path,
                offset=offset,
                tick=tick,
            )
            key, tick = wait_animated_key(
                screen,
                lambda t, _off=offset, _d=diag, _p=proposal_path, _r=cur_report: (
                    render_local_setup_troubleshoot(
                        screen, _r, _d, proposal_path=_p, offset=_off, tick=t
                    )
                ),
                start_tick=tick,
            )
            key = menu_key(key)
            if key in ("DOWN", "SCROLL_DOWN"):
                offset = min(max_off, offset + 1)
            elif key in ("UP", "SCROLL_UP"):
                offset = max(0, offset - 1)
            elif key in ("d", "D"):
                choice = "disable"
                break
            elif key in ("s", "S", "ESC", "n", "N"):
                choice = "skip"
                break
            elif key in ("y", "Y", "ENTER") and diag.safe_fix_action != "none":
                choice = "apply"
                break

        if choice == "disable":
            lai_mut = settings.setdefault("local_ai", {})
            if isinstance(lai_mut, dict):
                lai_mut["enabled"] = False
            save_settings(settings, path=settings_path)
            return "disabled", diag.diagnosis
        if choice == "skip" or attempt >= max_attempts:
            return "skipped" if choice == "skip" else "failed", diag.diagnosis

        if diag.safe_fix_action == "disable_local_ai":
            ok_fix, msg_fix = apply_safe_fix_action(
                diag.safe_fix_action, cur_report, settings, settings_path=settings_path
            )
            return ("disabled" if ok_fix else "failed"), msg_fix

        def _run_fix(
            *,
            on_progress: Any = None,
            on_update: Any = None,
            cancel_event: Any = None,
            _a: str = diag.safe_fix_action,
            _r: LocalRequirementReport = cur_report,
        ) -> tuple[bool, str]:
            return apply_safe_fix_action(
                _a,
                _r,
                settings,
                settings_path=settings_path,
                on_progress=on_progress,
                on_update=on_update,
                cancel_event=cancel_event,
            )

        ok_fix, msg_fix = _run_action_with_ui(screen, cur_report, _run_fix)
        if not ok_fix:
            cur_phase = f"fix:{diag.safe_fix_action}"
            cur_error = msg_fix
            cur_tail = ""
            continue

        cur_report = check_local_ai_requirements(cur_report.host, cur_report.model)
        smoke = _verify_with_ui(screen, cur_report)
        if smoke.ok:
            record_local_ai_verified(cur_report, smoke)
            return (
                "ready",
                f"Verified '{cur_report.model}': {smoke.tokens_per_s:.1f} tok/s "
                f"({smoke.accelerator})",
            )
        cur_phase = "smoke_test"
        cur_error = smoke.error
        cur_tail = smoke.log_tail
    return "failed", cur_error


def run_local_setup_wizard(
    screen: Screen,
    settings: dict[str, Any],
    *,
    agy_backend: AIProvider | None = None,
    settings_path: Path | None = None,
) -> tuple[str, str]:
    """Check requirements, consult ``agy``, install/restart, smoke-verify, and troubleshoot.

    Returns ``(status, message)`` where ``status`` is one of
    ``"ready"``, ``"skipped"``, ``"disabled"``, or ``"failed"``.
    """
    lai = settings.get("local_ai") if isinstance(settings.get("local_ai"), dict) else {}
    host = str(lai.get("host") or "http://localhost:11434")
    model = str(lai.get("model") or DEFAULT_LOCAL_MODEL)
    report = check_local_ai_requirements(host, model)

    if not report.needs_setup:
        if report.daemon_online and is_localhost_url(host) and not is_local_ai_verified(report):
            smoke = _verify_with_ui(screen, report)
            if smoke.ok:
                record_local_ai_verified(report, smoke)
                return (
                    "ready",
                    f"Verified '{model}': {smoke.tokens_per_s:.1f} tok/s ({smoke.accelerator})",
                )
            return _troubleshoot_loop(
                screen,
                settings,
                report,
                "smoke_test",
                smoke.error,
                log_tail=smoke.log_tail,
                agy_backend=agy_backend,
                settings_path=settings_path,
            )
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
        key = menu_key(key)
        if key in ("DOWN", "SCROLL_DOWN"):
            offset = min(max_off, offset + 1)
        elif key in ("UP", "SCROLL_UP"):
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
            if not ok:
                if "cancel" in msg.lower():
                    return "failed", msg
                return _troubleshoot_loop(
                    screen,
                    settings,
                    check_local_ai_requirements(host, model),
                    "setup",
                    msg,
                    agy_backend=agy_backend,
                    settings_path=settings_path,
                )
            fresh = check_local_ai_requirements(host, model)
            if fresh.daemon_online and is_localhost_url(host):
                smoke = _verify_with_ui(screen, fresh)
                if smoke.ok:
                    record_local_ai_verified(fresh, smoke)
                    return (
                        "ready",
                        f"Verified '{model}': {smoke.tokens_per_s:.1f} tok/s "
                        f"({smoke.accelerator})",
                    )
                return _troubleshoot_loop(
                    screen,
                    settings,
                    fresh,
                    "smoke_test",
                    smoke.error,
                    log_tail=smoke.log_tail,
                    agy_backend=agy_backend,
                    settings_path=settings_path,
                )
            return "ready", msg
