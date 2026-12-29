"""Tabbed Codex UI: [1] Laws, [2] Gods, [3] Races, [4] Classes."""

from __future__ import annotations

import textwrap

from udom.gods.codex import Codex
from udom.gods.piety import deed_label
from udom.gods.religion import DOMAIN_DESCRIPTIONS, piety_tier, resolve_domain_profile
from udom.ui.screen import Screen
from udom.ui.views.frame import render_fairy_frame
from udom.ui.views.status import format_hint_bar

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
            gid = str(god.get("id", ""))
            score = int(codex.piety.get(gid, 0))
            tier = piety_tier(score)
            profile = resolve_domain_profile(god)
            patron = " [PATRON]" if codex.patron_god_id and codex.patron_god_id == gid else ""
            affinities = god.get("law_affinities", ())
            aff = ", ".join(titles.get(a) or a.replace("_", " ") for a in affinities) or "none"
            lines.append(
                f"{god.get('altar_glyph', '_')} {god.get('name', '?')} — "
                f"{god.get('domain', '?')} ({god.get('alignment', '?')}, "
                f"{god.get('temperament', '?')}){patron}"
            )
            lines.append(
                f"    Standing: {tier.label} ({score:+d}) | "
                f"Profile: {profile} ({DOMAIN_DESCRIPTIONS[profile]})"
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


def render_codex(
    screen: Screen,
    codex: Codex,
    tab_idx: int = 0,
    offset: int = 0,
    *,
    tick: int = 0,
) -> None:
    """Render one tab of the Codex inside an animated fairy frame."""
    footer = format_hint_bar(("[1-4] tab", "[j/k/UP/DN] scroll", "[ESC/q/K] close"), screen.width)
    box = render_fairy_frame(
        screen,
        "Codex",
        tick=tick,
        motif="tome",
        accent="yellow",
        show_crest=(screen.height >= 30),
        footer=footer,
    )
    header = "  ".join(
        f"[{i + 1} {name}]" if i != tab_idx else f"*{i + 1} {name}*"
        for i, name in enumerate(TABS)
    )
    tabs = [_tab_lines(codex, i, max(20, box.width)) for i in range(len(TABS))]
    # As wide as the widest tab, so that the tabs stay in place when you switch.
    box = box.centered(max(len(line) for line in [header, *sum(tabs, [])]))
    screen.put(box.left, box.top, header[: box.width], "yellow", bold=True)
    lines = tabs[tab_idx]
    max_rows = max(1, box.height - 2)
    for row_i, text in enumerate(lines[offset : offset + max_rows]):
        color = "cyan" if text.startswith(("*", "_")) else "white"
        screen.put(box.left, box.top + 2 + row_i, text[: box.width], color)
    screen.refresh()
