"""Mists of the unwritten wait screen and timeout fallback helper (M5.6)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from udom.config import DEFAULT_MISTS_TIMEOUT_S
from udom.ui.screen import Screen
from udom.ui.views.frame import render_fairy_frame


def render_mists(
    screen: Screen,
    target_name: str,
    elapsed_s: float,
    timeout_s: float = DEFAULT_MISTS_TIMEOUT_S,
    *,
    flavor: str = "Pale mists coil where no footstep has yet fallen...",
) -> None:
    """Render the waiting screen while frontier content finishes generating."""
    pct = max(0, min(100, int((elapsed_s / max(0.1, timeout_s)) * 100)))
    bar_w = 20
    filled = round((pct / 100.0) * bar_w)
    bar = f"[{'#' * filled}{'-' * (bar_w - filled)}] {elapsed_s:.1f}s / {timeout_s:.0f}s"
    box = render_fairy_frame(
        screen,
        "Mists of the Unwritten",
        tick=int(elapsed_s * 4),
        motif="portal",
        accent="cyan",
        show_crest=(screen.height >= 25),
    )
    shaping = f"Shaping: {target_name}"
    box = box.centered(max(len(shaping), len(flavor), len(bar)), 4)
    screen.put(box.left, box.top, shaping[: box.width], "white", bold=True)
    screen.put(box.left, box.top + 1, flavor[: box.width], "grey")
    screen.put(box.left, box.top + 3, bar[: box.width], "yellow")
    screen.refresh()


def wait_or_fallback[T](
    screen: Screen,
    target_name: str,
    poll_fn: Callable[[], T | None],
    fallback_fn: Callable[[], T],
    *,
    timeout_s: float = DEFAULT_MISTS_TIMEOUT_S,
    step_s: float = 0.25,
    sleep_fn: Callable[[float], None] | None = None,
) -> tuple[T, bool]:
    """Poll ``poll_fn`` while rendering mists; fall back after ``timeout_s``.

    Returns ``(result, used_fallback)``.
    """
    import time

    sleeper = sleep_fn or time.sleep
    elapsed = 0.0
    while True:
        ready = poll_fn()
        if ready is not None:
            return ready, False
        render_mists(screen, target_name, elapsed, timeout_s)
        if elapsed >= timeout_s:
            return fallback_fn(), True
        sleeper(step_s)
        elapsed += step_s


async def blend_fallback_flavor(
    level: Any,
    provider: Any,
    budget: Any,
    world_summary: str,
    story_brief: str,
) -> bool:
    """Enrich a procedural fallback level with AI-generated name/feeling when budget allows."""
    from udom.ai.prompts import render_prompt
    from udom.ai.provider import AIRequest
    from udom.ui.views.genesis import check_content_ceiling

    if provider is None or budget is None or not budget.can_spend("flavor"):
        return False
    prompt = render_prompt(
        "flavor",
        kind=level.kind,
        world_summary=world_summary,
        story_brief=story_brief,
        current_name=level.name,
    )
    resp = await provider.generate(
        AIRequest(
            role="flavor",
            kind="flavor",
            schema_id="flavor",
            prompt=prompt,
            context={"level_id": level.id},
            max_latency_s=15.0,
        )
    )
    budget.record("flavor", resp.usage)
    if resp.error is None and isinstance(resp.data, dict):
        name = str(resp.data.get("name", "")).strip()
        feeling = str(resp.data.get("feeling", "")).strip()
        ok, _ = check_content_ceiling(f"{name} {feeling}")
        if ok and name:
            level.name = name
        if ok and feeling:
            level.feeling = feeling
        return ok
    return False
