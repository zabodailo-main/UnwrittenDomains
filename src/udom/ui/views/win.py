"""The end of a run that was won: fireworks over the hero and the deeds."""

from __future__ import annotations

import math
import random
import textwrap
from typing import TYPE_CHECKING

from udom.story.chronicle import top_highlights
from udom.ui.screen import Screen

if TYPE_CHECKING:
    from udom.engine.game import GameState
    from udom.story.epilogue import Epilogue

WIN_TICK_MS = 90
_BANNER = (
    r"__   _____  _   _  __        _____  _   _ ",
    r"\ \ / / _ \| | | | \ \      / / _ \| \ | |",
    r" \ V / | | | | | |  \ \ /\ / / | | |  \| |",
    r"  | || |_| | |_| |   \ V  V /| |_| | |\  |",
    r"  |_| \___/ \___/     \_/\_/  \___/|_| \_|",
)
_HERO = (("\\o/", " | ", "/ \\"), (" o ", "/|\\", "/ \\"))
_COLORS = ("yellow", "cyan", "magenta", "green", "red", "white")
_TEXT_WIDTH = 76
_LAUNCH_EVERY = 5
_RISE = 7
_GLOW = 11


def _fireworks(screen: Screen, tick: int) -> None:
    """Draw the rockets of this moment, in mirrored pairs that only depend on their number."""
    width, height = screen.width, screen.height - 1
    now = tick + _RISE + _GLOW  # The first picture is in full swing already.
    newest = now // _LAUNCH_EVERY
    for number in range(newest - (_RISE + _GLOW) // _LAUNCH_EVERY, newest + 1):
        age = now - number * _LAUNCH_EVERY
        if not 0 <= age < _RISE + _GLOW:
            continue
        luck = random.Random(number)
        x, top = luck.randrange(4, max(5, width // 2)), luck.randrange(2, max(3, height // 2))
        color, rays = luck.choice(_COLORS), luck.choice((10, 14, 18))
        if age < _RISE:
            y = height - 1 - (height - 1 - top) * age // _RISE
            for side in (x, width - 1 - x):
                screen.put(side, y, "|", "yellow")
            continue
        burst = age - _RISE + 1
        reach, fading = 1.2 * math.sqrt(burst) * 2, burst > _GLOW * 2 // 3
        for ray in range(rays):
            angle = math.tau * ray / rays
            for part, mark in ((1.0, "." if fading else "*"), (0.6, "." if burst > 3 else "+")):
                px = round(x + math.cos(angle) * reach * part * 2)
                py = round(top + math.sin(angle) * reach * part + burst * burst / 60)
                if 0 <= px < width and 0 <= py < height:
                    for side in (px, width - 1 - px):
                        screen.put(side, py, mark, color, bold=not fading)


def _story(
    state: GameState, money: str, tick: int, epilogue: Epilogue | None, width: int, height: int
) -> list[tuple[str, str, bool]]:
    hero = state.entities.get(state.player_id)
    stats = hero.stats if hero is not None else {}
    name = hero.name if hero is not None else "Wanderer"
    lines = [
        (f"{name} ({state.player_race} {state.player_class})", "white", True),
        (
            f"Level: {int(stats.get('level', 1))}   Turns: {state.turn}   "
            f"{money}: {int(stats.get('gold', 0))}",
            "cyan",
            False,
        ),
        (f"{state.world_name} has no law left that could hold you.", "yellow", False),
    ]
    tale: list[tuple[str, str, bool]] = []
    if epilogue is not None and epilogue.text:
        tale = [("", "white", False), (epilogue.title, "yellow", True)]
        for part in epilogue.text.splitlines():
            tale += [(row, "white", False) for row in textwrap.wrap(part, width)]
    elif epilogue is not None and epilogue.pending:
        dots = "." * (1 + tick // 4 % 3)
        tale = [("", "white", False), (f"The narrator writes the end{dots:<3}", "grey", False)]
    room = min(8, height - len(lines) - len(tale) - 2)
    deeds = top_highlights(state.chronicle, limit=room) if room > 0 else []
    if deeds:
        lines += [("", "white", False), ("Deeds remembered:", "yellow", True)]
        lines += [(f". T{d.get('turn', 0)}: {d.get('summary', '')}", "white", False) for d in deeds]
    return (lines + tale)[:height]


def render_win(
    screen: Screen,
    state: GameState,
    money: str = "Gold",
    *,
    tick: int = 0,
    epilogue: Epilogue | None = None,
) -> None:
    """Draw one picture of the victory, with the narrator's words once they are there."""
    screen.clear()
    _fireworks(screen, tick)
    width = min(_TEXT_WIDTH, screen.width - 4)
    top = max(1, (screen.height - 30) // 4)
    left = max(0, (screen.width - len(_BANNER[0])) // 2)
    for row, text in enumerate(_BANNER):
        screen.put(left, top + row, text, _COLORS[(tick // 3 + row) % 2], bold=True)
    top += len(_BANNER) + 1
    if screen.height >= 30 or epilogue is None or not epilogue.text:
        for row, text in enumerate(_HERO[tick // 4 % 2]):
            screen.put((screen.width - len(text)) // 2, top + row, text, "white", bold=True)
        top += len(_HERO[0]) + 1
    lines = _story(state, money, tick, epilogue, width, screen.height - 2 - top)
    wide = min(width, max(len(text) for text, _, _ in lines))
    left = (screen.width - wide) // 2
    for row, (text, color, bold) in enumerate(lines, top):
        screen.put(left - 1, row, f" {text[:wide]:<{wide}} ", color, bold=bold)
    footer = "This hero is in the Hall of Legends now. [ENTER] close"
    screen.put((screen.width - len(footer)) // 2, screen.height - 1, footer, "cyan")
    screen.refresh()
