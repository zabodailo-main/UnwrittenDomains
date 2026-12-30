"""Tabbed Codex UI: [1] Laws, [2] Gods, [3] Races, [4] Classes."""

from __future__ import annotations

import re
import textwrap
from typing import Any

from udom.engine.skills import race_can_read
from udom.gods.codex import Codex
from udom.gods.piety import deed_label
from udom.gods.religion import DOMAIN_DESCRIPTIONS, piety_tier, resolve_domain_profile
from udom.rules.gifts import describe_gifts
from udom.ui.screen import Screen
from udom.ui.views.frame import render_fairy_frame
from udom.ui.views.status import format_hint_bar

TABS: tuple[str, ...] = ("Laws", "Gods", "Races", "Classes")


_DONE = {
    "genesis": "the world began with",
    "add": "added",
    "replace": "changed",
    "remove": "removed",
}


def _law_effect(law: dict[str, Any], picks: dict[str, str]) -> str:
    """Return what a law does in plain words, without its verse."""
    text = re.sub(r"^\s*mechanics:\s*", "", str(law.get("mechanics") or ""), flags=re.I)
    text = text.strip() or str(law.get("text") or "").strip()
    if gifts := law.get("gifts"):
        # Without rules, the gifts are all that the law does.
        text = text if law.get("hooks") else ""
        given = "; ".join(describe_gifts(gifts, skill=picks.get(str(law.get("id")), "")))
        text = f"{text} You get: {given}.".strip()
    return text


def _mods(entry: dict[str, Any]) -> str:
    stats = entry.get("stat_mods", {})
    mods = [f"{v:+d} {k.replace('_', ' ').upper()}" for k, v in stats.items() if v]
    return f" ({', '.join(mods)})" if mods else ""


def _tab_lines(codex: Codex, tab_idx: int, width: int = 78) -> list[str]:
    lines: list[str] = []

    def _add(text: str) -> None:
        lines.extend(
            textwrap.wrap(text, width, initial_indent=" " * 4, subsequent_indent=" " * 4)
        )

    if tab_idx == 0:
        if not codex.laws:
            lines.append("(No laws yet.)")
        names = {str(g.get("id", "")): str(g.get("name", "")) for g in codex.gods}
        for law in codex.laws:
            great = ", can't be undone" if law.get("great") else ""
            god = names.get(str(law.get("god") or ""), "")
            giver = f", from {god}" if god else ""
            lines.append(f"* {law.get('title', law.get('id', '?'))}{giver}{great}")
            _add(_law_effect(law, codex.picks))
            lines.append("")
        if codex.history:
            lines.append("What changed:")
            for h in reversed(codex.history[-10:]):
                done = _DONE.get(str(h.get("action")), str(h.get("action", "")))
                title = h.get("title") or h.get("law_id", "?")
                lines.append(f"    Turn {h.get('turn', 0)}: {done} {title}")
    elif tab_idx == 1:
        if not codex.gods:
            lines.append("(No gods known.)")
        for god in codex.gods:
            gid = str(god.get("id", ""))
            score = int(codex.piety.get(gid, 0))
            patron = ", your patron" if codex.patron_god_id and codex.patron_god_id == gid else ""
            lines.append(
                f"{god.get('altar_glyph', '_')} {god.get('name', '?')}, god of "
                f"{god.get('domain', '?')}{patron}"
            )
            _add(f"You are {piety_tier(score).label} ({score:+d})")
            _add(f"In favor: {DOMAIN_DESCRIPTIONS[resolve_domain_profile(god)]}")
            for label, key in (("Likes", "likes"), ("Dislikes", "dislikes")):
                if deeds := ", ".join(map(deed_label, god.get(key, ()))):
                    _add(f"{label}: {deeds}")
            lines.append("")
    else:
        ability_names = {a["id"]: a["name"] for a in codex.abilities}
        for entry in codex.races if tab_idx == 2 else codex.classes:
            lines.append(f"* {entry.get('name', entry.get('id', '?'))}{_mods(entry)}")
            if entry.get("desc"):
                _add(str(entry["desc"]))
            if entry.get("abilities"):
                known = ", ".join(ability_names.get(a, a) for a in entry["abilities"])
                _add(f"Abilities: {known}")
            if tab_idx == 2 and not race_can_read(entry):
                _add("Can't read, unless a god gives the gift")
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
