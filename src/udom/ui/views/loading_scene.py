"""Animated ASCII scene for the world-creation screen.

The AI draws one still scene and lists what moves in it. The motion is computed here, so static
parts never jitter, the loop never jumps, and a single short AI reply is enough.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from udom.ui.screen import Screen

COLORS = ("red", "green", "yellow", "blue", "magenta", "cyan", "white")
MIN_ROWS = 6
MIN_INK = 60
MAX_WIDTH = 78
MAX_ROWS = 20
# Rows the loading screen needs for its header, story text and status lines.
RESERVED_ROWS = 12
# Changing these would make walls and outlines flicker.
_STRUCTURE = frozenset("/\\|_[](){}<>#")


@dataclass(frozen=True)
class Drifter:
    art: tuple[str, ...]
    row: int
    step: float
    color: str


@dataclass(frozen=True)
class Particles:
    glyphs: str
    step: int
    count: int
    color: str


@dataclass(frozen=True)
class LoadingScene:
    rows: tuple[str, ...]
    color: str
    drifters: tuple[Drifter, ...]
    shimmer: dict[str, tuple[str, str]]
    particles: Particles | None
    air: frozenset[tuple[int, int]]


def scene_size(screen: Screen) -> tuple[int, int]:
    """Return the ``(width, height)`` of a scene that fits the loading screen."""
    width = min(MAX_WIDTH, max(20, screen.width - 2))
    return width, min(MAX_ROWS, max(MIN_ROWS, screen.height - RESERVED_ROWS))


def _clean(text: Any) -> str:
    return "".join(c if " " <= c <= "~" else " " for c in str(text).expandtabs(4))


def _lines(value: Any) -> list[str]:
    parts = value if isinstance(value, list) else [value]
    return [_clean(line).rstrip() for part in parts for line in (str(part).splitlines() or [""])]


def _color(value: Any) -> str:
    return value if value in COLORS else "white"


def _dicts(value: Any) -> list[dict[str, Any]]:
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _open_air(rows: tuple[str, ...], width: int) -> frozenset[tuple[int, int]]:
    """Return the blank cells connected to the top row, so nothing flies inside buildings."""
    todo = [(x, 0) for x in range(width) if rows[0][x] == " "]
    air = set(todo)
    while todo:
        x, y = todo.pop()
        for cell in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            cx, cy = cell
            if 0 <= cx < width and 0 <= cy < len(rows) and cell not in air and rows[cy][cx] == " ":
                air.add(cell)
                todo.append(cell)
    return frozenset(air)


def parse_scene(data: Any, width: int, height: int) -> LoadingScene | None:
    """Turn an AI reply into a scene cropped and padded to the size, or ``None`` if unusable."""
    if not isinstance(data, dict):
        return None
    lines = _lines(data.get("scene", []))
    while lines and not lines[-1]:
        lines.pop()
    lines = lines[-height:]  # The ground matters more than extra sky.
    if len(lines) < MIN_ROWS or sum(len(ln.replace(" ", "")) for ln in lines) < MIN_INK:
        return None
    pad = max(0, width - max(map(len, lines))) // 2
    rows = tuple((" " * pad + ln)[:width].ljust(width) for ln in lines)

    drifters = []
    for raw in _dicts(data.get("drifters"))[:3]:
        art = [ln[:14] for ln in _lines(raw.get("art", []))[:3]]
        if not any(art):
            continue
        row = raw.get("row")
        speed = 1.0 if raw.get("speed") == "fast" else 0.34
        drifters.append(
            Drifter(
                art=tuple(art),
                row=max(0, min(len(rows) - 1, row)) if isinstance(row, int) else 0,
                step=-speed if raw.get("dir") == "left" else speed,
                color=_color(raw.get("color")),
            )
        )

    shimmer = {}
    for raw in _dicts(data.get("shimmer"))[:3]:
        char, cycle = _clean(raw.get("char", "")), _clean(raw.get("cycle", ""))[:4]
        if len(char) == 1 and char != " " and char not in _STRUCTURE and len(cycle) > 1:
            shimmer[char] = (cycle, _color(raw.get("color")))

    particles = None
    raw_p = data.get("particles")
    if isinstance(raw_p, dict):
        glyphs = _clean(raw_p.get("glyphs", "")).replace(" ", "")[:3]
        if glyphs:
            area = width * len(rows)
            particles = Particles(
                glyphs=glyphs,
                step={"down": 1, "up": -1}.get(str(raw_p.get("dir")), 0),
                count=area // (30 if raw_p.get("amount") == "many" else 80),
                color=_color(raw_p.get("color")),
            )
    return LoadingScene(
        rows=rows,
        color=_color(data.get("color")),
        drifters=tuple(drifters),
        shimmer=shimmer,
        particles=particles,
        air=_open_air(rows, width),
    )


def scene_frame(scene: LoadingScene, tick: int) -> list[list[tuple[str, str]]]:
    """Return the ``(character, color)`` cells of the scene at animation step ``tick``."""
    width, height = len(scene.rows[0]), len(scene.rows)
    cells = [[(ch, scene.color) for ch in row] for row in scene.rows]
    for y, row in enumerate(scene.rows):
        for x, ch in enumerate(row):
            if ch in scene.shimmer:
                cycle, color = scene.shimmer[ch]
                cells[y][x] = (cycle[(tick // 2 + x * 7 + y * 3) % len(cycle)], color)

    if scene.particles is not None:
        p = scene.particles
        for i in range(p.count):
            x = (i * 7919 + 13) % width
            y = (i * 104729 + p.step * (tick // (2 + i % 3))) % height
            hidden = p.step == 0 and (tick // 4 + i) % 5 == 0
            if (x, y) in scene.air and not hidden:
                cells[y][x] = (p.glyphs[i % len(p.glyphs)], p.color)

    for i, d in enumerate(scene.drifters):
        art_w = max(map(len, d.art))
        start = (2 * i + 1) * width // (2 * len(scene.drifters))
        left = int(start + d.step * tick) % (width + art_w) - art_w
        for dy, line in enumerate(d.art):
            for dx, ch in enumerate(line):
                x, y = left + dx, d.row + dy
                if ch != " " and (x, y) in scene.air:
                    cells[y][x] = (ch, d.color)
    return cells


def draw_scene(screen: Screen, scene: LoadingScene, tick: int, top: int, max_rows: int) -> int:
    """Draw the scene centered from row ``top`` and return how many rows it used."""
    rows = scene_frame(scene, tick)[-max(1, max_rows) :]
    left = max(0, (screen.width - len(rows[0])) // 2)
    for y, row in enumerate(rows):
        x = 0
        while x < len(row):
            end = x + 1
            while end < len(row) and row[end][1] == row[x][1]:
                end += 1
            screen.put(left + x, top + y, "".join(c for c, _ in row[x:end]), row[x][1])
            x = end
    return len(rows)
