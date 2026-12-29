"""Cross-platform pre-launch terminal size checks (macOS & Linux)."""

from __future__ import annotations

import os
import shutil
import sys

from udom.config import (
    MIN_CHAT_PANE_WIDTH,
    MIN_MAP_PANE_WIDTH,
    MIN_TERM_HEIGHT,
    MIN_TERM_WIDTH,
    PANE_DIVIDER_WIDTH,
)


def detect_terminal_size() -> tuple[int, int] | None:
    """Detect ``(cols, rows)`` via POSIX ``TIOCGWINSZ`` or fallback; ``None`` if non-TTY."""
    for stream in (sys.stdout, sys.stdin, sys.stderr):
        try:
            size = os.get_terminal_size(stream.fileno())
            if size.columns > 0 and size.lines > 0:
                return int(size.columns), int(size.lines)
        except (AttributeError, OSError, ValueError):
            continue
    size = shutil.get_terminal_size(fallback=(0, 0))
    if size.columns > 0 and size.lines > 0:
        return int(size.columns), int(size.lines)
    return None


def format_terminal_too_small_error(
    cols: int,
    rows: int,
    *,
    platform: str | None = None,
) -> str:
    """Build a clear, platform-aware error message explaining the minimum terminal size."""
    plat = (platform if platform is not None else sys.platform).lower()
    miss_c = max(0, MIN_TERM_WIDTH - cols)
    miss_r = max(0, MIN_TERM_HEIGHT - rows)
    gap_parts: list[str] = []
    if miss_c:
        gap_parts.append(f"+{miss_c} cols")
    if miss_r:
        gap_parts.append(f"+{miss_r} rows")
    gap = ", ".join(gap_parts) if gap_parts else "none"

    if plat == "darwin":
        tips = (
            "How to fix (macOS Terminal / iTerm2 / Ghostty / WezTerm / Kitty):\n"
            "  - Drag the window larger or press Control+Command+F for full screen\n"
            "  - Press Command+- to zoom the font out until the grid fits\n"
            f"  - In Terminal.app: Settings -> Profiles -> Window -> default >= "
            f"{MIN_TERM_WIDTH}x{MIN_TERM_HEIGHT}\n"
            "  - If using tmux: press Prefix + z to zoom the active pane"
        )
    else:
        tips = (
            "How to fix (Linux / SteamOS / Konsole / Yakuake / kterm):\n"
            "  - Resize or maximize the terminal window (F11 for full screen)\n"
            "  - Press Ctrl+- to decrease font size until the grid fits\n"
            "  - If using tmux: press Prefix + z to zoom the active pane"
        )

    return (
        f"udom: terminal window is too small ({cols}x{rows}).\n"
        f"Required minimum: {MIN_TERM_WIDTH}x{MIN_TERM_HEIGHT} (need {gap}).\n"
        "\n"
        "Layout budget (base scale anchored to minimum size):\n"
        f"  Left pane  ({MIN_MAP_PANE_WIDTH}x{MIN_TERM_HEIGHT}): live map, surroundings, "
        "vitals/stats HUD & core keys\n"
        f"  Divider    ({PANE_DIVIDER_WIDTH} cols) : border & gutter\n"
        f"  Right pane ({MIN_CHAT_PANE_WIDTH}x{MIN_TERM_HEIGHT}): GM chat, log & inline "
        "pixel-art illustrations\n"
        "\n"
        f"{tips}"
    )


def check_terminal_size(*, platform: str | None = None) -> tuple[bool, str]:
    """Return ``(ok, error_message)`` for the current terminal before curses starts."""
    detected = detect_terminal_size()
    if detected is None:
        return True, ""
    cols, rows = detected
    if cols < MIN_TERM_WIDTH or rows < MIN_TERM_HEIGHT:
        return False, format_terminal_too_small_error(cols, rows, platform=platform)
    return True, ""
