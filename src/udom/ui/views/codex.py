"""Tabbed Codex UI: [1] Laws, [2] Gods, [3] Races, [4] Classes."""

from __future__ import annotations

import textwrap

from udom.gods.codex import Codex
from udom.gods.piety import deed_label
from udom.ui.screen import Screen

TABS: tuple[str, ...] = ("Laws", "Gods", "Races", "Classes")


def _tab_lines(codex: Codex, tab_idx: int, width: int = 78) -> list[str]:
    lines: list[str] = []
    if tab_idx == 0:
        if not codex.laws:
            lines.append("(No laws recorded.)")
        for law in codex.laws:
            great = " [GREAT]" if law.get("great") else ""
            god = f" (patron: {law['god']})" if law.get("god") else ""
            lines.append(f"* {law.get('title', law.get('id', '?'))}{great}{god}")
            if law.get("text"):
                lines.append(f"    \"{law['text']}\"")
            if law.get("mechanics"):
                lines.append(f"    Mechanics: {law['mechanics']}")
            lines.append("")
        if codex.history:
            lines.append("--- History ---")
            for h in reversed(codex.history[-10:]):
                lines.append(
                    f"  v{h.get('version', 1)} T{h.get('turn', 0)} [{h.get('action', '?')}] "
                    f"{h.get('title', h.get('law_id', '?'))}"
                )
    elif tab_idx == 1:
        if not codex.gods:
            lines.append("(No gods known.)")
        titles = {law.get("id"): law.get("title") for law in codex.laws}
        for god in codex.gods:
            affinities = god.get("law_affinities", ())
            aff = ", ".join(titles.get(a) or a.replace("_", " ") for a in affinities) or "none"
            lines.append(
                f"{god.get('altar_glyph', '_')} {god.get('name', '?')} — "
                f"{god.get('domain', '?')} ({god.get('alignment', '?')}, "
                f"{god.get('temperament', '?')})"
            )
            lines.append(f"    Affinities: {aff}")
            for label, key in (("Likes", "likes"), ("Dislikes", "dislikes")):
                text = ", ".join(map(deed_label, god.get(key, ()))) or "none"
                lines += textwrap.wrap(
                    f"{label}: {text}", width, initial_indent=" " * 4, subsequent_indent=" " * 6
                )
            lines.append("")
    elif tab_idx == 2:
        for race in codex.races:
            mods = " ".join(f"{k}:{v:+d}" for k, v in race.get("stat_mods", {}).items())
            lines.append(f"* {race.get('name', race.get('id', '?'))}  [{mods}]")
            if race.get("desc"):
                lines.append(f"    {race['desc']}")
            lines.append("")
    else:
        ability_names = {a["id"]: a["name"] for a in codex.abilities}
        for cls in codex.classes:
            mods = " ".join(f"{k}:{v:+d}" for k, v in cls.get("stat_mods", {}).items())
            lines.append(f"* {cls.get('name', cls.get('id', '?'))}  [{mods}]")
            if cls.get("desc"):
                lines.append(f"    {cls['desc']}")
            if cls.get("abilities"):
                known = ", ".join(ability_names.get(a, a) for a in cls["abilities"])
                lines.append(f"    Abilities: {known}")
            lines.append("")
    return lines


def render_codex(screen: Screen, codex: Codex, tab_idx: int = 0, offset: int = 0) -> None:
    """Render one tab of the Codex."""
    screen.clear()
    header = "  ".join(
        f"[{i + 1} {name}]" if i != tab_idx else f"*{i + 1} {name}*"
        for i, name in enumerate(TABS)
    )
    screen.put(0, 0, f"=== Codex ===  {header}"[: screen.width], "yellow", bold=True)
    lines = _tab_lines(codex, tab_idx, max(20, screen.width - 2))
    max_rows = max(1, screen.height - 3)
    for row_i, text in enumerate(lines[offset : offset + max_rows]):
        color = "cyan" if text.startswith(("*", "_")) else "white"
        screen.put(1, 2 + row_i, text[: max(1, screen.width - 2)], color)
    screen.put(
        0,
        screen.height - 1,
        "[1-4] tab  [j/k] scroll  [ESC/K] close"[: screen.width],
        "cyan",
    )
    screen.refresh()
