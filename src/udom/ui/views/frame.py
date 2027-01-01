"""Animated ancient ASCII fairy frames and crests for static text screens.

Uses only pure ASCII punctuation (``.*+~:/\\()_|``) so every terminal font renders
fixed-width cells without hyphen-ligature or East-Asian-ambiguous width drift.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass

from udom.ui.art import poll_key_or_art
from udom.ui.deco import deco_tick_ms, get_active_deco, normalize_deco_name
from udom.ui.health_glow import HEALTH
from udom.ui.screen import Screen
from udom.ui.world_theme import WorldTheme, border_cells, world_theme

_CORNER_CYCLE: tuple[str, ...] = ("*", "+", ".", "+")
_SPARKLE_CYCLE: tuple[str, ...] = ("*", ".", "+", ".", "~", ".")

# Layered pixel-art parallel bands for the Tech decoration theme (counter-scrolling parallax).
_TECH_TOP_BAND = "  ░▒▓▀▀▀▓▒░   · "
_TECH_BOT_BAND = "  ░▒▓▄▄▄▓▒░   · "
_TECH_LEFT_BAND = " ░▒▓▌▓▒░  "
_TECH_RIGHT_BAND = " ░▒▓▐▓▒░  "
_TECH_BOLD_GLYPHS = frozenset("▓▀▄▌▐")
_TECH_DIM_GLYPHS = frozenset("░·")

# 3-row multi-frame crests for the three Fallout decoration themes.
_PIPBOY_CRESTS: dict[str, tuple[tuple[str, str, str], ...]] = {
    "default": (
        (
            "  ┌──┬──────────┬──┐  ",
            "  │__│_/\\_______│__│  ",
            "  └──┴──────────┴──┘  ",
        ),
        (
            "  ┌──┬──────────┬──┐  ",
            "  │__│___/\\_____│__│  ",
            "  └──┴──────────┴──┘  ",
        ),
        (
            "  ┌──┬──────────┬──┐  ",
            "  │__│_____/\\___│__│  ",
            "  └──┴──────────┴──┘  ",
        ),
        (
            "  ┌──┬──────────┬──┐  ",
            "  │__│_______/\\_│__│  ",
            "  └──┴──────────┴──┘  ",
        ),
        (
            "  ┌──┬──────────┬──┐  ",
            "  │__│_/\\__/\\___│__│  ",
            "  └──┴──────────┴──┘  ",
        ),
        (
            "  ┌──┬──────────┬──┐  ",
            "  │__│____/\\____│__│  ",
            "  └──┴──────────┴──┘  ",
        ),
    ),
}
_MOJAVE_CRESTS: dict[str, tuple[tuple[str, str, str], ...]] = {
    "default": (
        (
            "  ▛━━  (   ·   )  ━━▜  ",
            "  ┃  ▫   ‹ · ›   ▫  ┃  ",
            "  ▙━━  (   ·   )  ━━▟  ",
        ),
        (
            "  ▛━━  (  ▫·▫  )  ━━▜  ",
            "  ┃  ∶  «( · )»  ∶  ┃  ",
            "  ▙━━  (  ▫·▫  )  ━━▟  ",
        ),
        (
            "  ▛━━  ((  ·  ))  ━━▜  ",
            "  ┃  ▪ ‹«( · )»› ▪  ┃  ",
            "  ▙━━  ((  ·  ))  ━━▟  ",
        ),
        (
            "  ▛━━  (   :   )  ━━▜  ",
            "  ┃  ·   ( · )   ·  ┃  ",
            "  ▙━━  (   :   )  ━━▟  ",
        ),
    ),
}
_VAULT_CRESTS: dict[str, tuple[tuple[str, str, str], ...]] = {
    "default": (
        (
            "  ╔═╦═▀▄▀▄▀▄▀▄═╦═╗  ",
            "  ╠═╣ ▌ [VAULT] ▐ ╠═╣  ",
            "  ╚═╩═▄▀▄▀▄▀▄▀═╩═╝  ",
        ),
        (
            "  ╔═╦═▄▄▀▀▄▄▀▀═╦═╗  ",
            "  ╠═╣ ▐ [VAULT] ▌ ╠═╣  ",
            "  ╚═╩═▀▀▄▄▀▀▄▄═╩═╝  ",
        ),
        (
            "  ╔═╦═▄▀▄▀▄▀▄▀═╦═╗  ",
            "  ╠═╣ █ [VAULT] █ ╠═╣  ",
            "  ╚═╩═▀▄▀▄▀▄▀▄═╩═╝  ",
        ),
        (
            "  ╔═╦═▀▀▄▄▀▀▄▄═╦═╗  ",
            "  ╠═╣ ▐ [VAULT] ▌ ╠═╣  ",
            "  ╚═╩═▄▄▀▀▄▄▀▀═╩═╝  ",
        ),
    ),
}

_VAULT_TOP_RACKS: tuple[str, ...] = (
    "▀▄▀▄▀ █ ",
    "▄▀▄▀▄ ▓ ",
    "▀▀▄▄▀ ▒ ",
    "▄▄▀▀▄ █ ",
)
_VAULT_BOT_RACKS: tuple[str, ...] = (
    "▄▀▄▀▄ █ ",
    "▀▄▀▄▀ ▓ ",
    "▄▄▀▀▄ ▒ ",
    "▀▀▄▄▀ █ ",
)
_VAULT_SIDE_FRAMES: tuple[str, ...] = ("▌", "▐", "█", "║")
_GEIGER_SPARKS: tuple[str, ...] = ("▪", "▫", "∶")

# The Moon-and-Star of Nerevar between Dwemer pillars.
_ASHLAND_CRESTS: tuple[tuple[str, str, str], ...] = tuple(
    (
        f"  ╓─╥──  {a}  .-~~-.  {b}  ──╥─╖  ",
        f"  ║▒║  {b}  (  ({star})  )  {a}  ║▒║  ",
        f"  ╙─╨──  {b}  `-..-´  {a}  ──╨─╜  ",
    )
    for star, a, b in (("*", "·", " "), ("+", " ", "·"), ("·", "·", " "), ("+", " ", "·"))
)
# A castle with a banner on both towers.
_CASTLE_CRESTS: tuple[tuple[str, str, str], ...] = tuple(
    (
        f"  ╒═══   │{flag}     │{flag}   ═══╕  ",
        "  │     ▙█▟▄▟▀▙▄▙█▟     │  ",
        "  ╘═══  ███▌▐█▌▐███  ═══╛  ",
    )
    for flag in ("▀▄", "▄▀", "▄▄", "▀▀")
)
_ASH_GUST = "·    ░▒▓▓▒░  ·  .    ░▒░   · .   "
_ASH_DRIFT = " .   ·  ░░▒░   .     ·   ░  "
_ASH_FALL = "· . ░   ·   "
_ASH_SPECKS = frozenset("·.")

# 3-row x 4-frame subtle geometric/circuit crests for Tech worlds.
_TECH_CRESTS: dict[str, tuple[tuple[str, str, str], ...]] = {
    "tome": (
        (
            "  ░▒ [══╬══] ▒░  ",
            " ▓═╢  ◈ ║ ◈  ╟═▓ ",
            "  ▒░ [══╩══] ░▒  ",
        ),
        (
            "  ▒▓ [══╬══] ▓▒  ",
            " ░═╢  ◇ ║ ◇  ╟═░ ",
            "  ▓▒ [══╩══] ▒▓  ",
        ),
        (
            "  ▓░ [══╬══] ░▓  ",
            " ▒═╢  ◈ ║ ◈  ╟═▒ ",
            "  ░▓ [══╩══] ▓░  ",
        ),
        (
            "  ░▓ [══╬══] ▓░  ",
            " ▓═╢  ◇ ║ ◇  ╟═▓ ",
            "  ▒░ [══╩══] ░▒  ",
        ),
    ),
    "portal": (
        (
            "  ░▒ ╔══╦══╗ ▒░  ",
            " ▓═╣ ║▓▓║▓▓║ ╠═▓ ",
            "  ▒░ ╚══╩══╝ ░▒  ",
        ),
        (
            "  ▒▓ ╔══╦══╗ ▓▒  ",
            " ░═╣ ║▒▒║▒▒║ ╠═░ ",
            "  ▓▒ ╚══╩══╝ ▒▓  ",
        ),
        (
            "  ▓░ ╔══╦══╗ ░▓  ",
            " ▒═╣ ║░░║░░║ ╠═▒ ",
            "  ░▓ ╚══╩══╝ ▓░  ",
        ),
        (
            "  ░▓ ╔══╦══╗ ▓░  ",
            " ▓═╣ ║▒▒║▒▒║ ╠═▓ ",
            "  ▒░ ╚══╩══╝ ░▒  ",
        ),
    ),
    "lantern": (
        (
            "  ░▒ ══[═╬═]══ ▒░ ",
            " ▓═╢   ║▓╬▓║   ╟═▓",
            "  ▒░ ══[═╩═]══ ░▒ ",
        ),
        (
            "  ▒▓ ══[═╬═]══ ▓▒ ",
            " ░═╢   ║▒╬▒║   ╟═░",
            "  ▓▒ ══[═╩═]══ ▒▓ ",
        ),
        (
            "  ▓░ ══[═╬═]══ ░▓ ",
            " ▒═╢   ║░╬░║   ╟═▒",
            "  ░▓ ══[═╩═]══ ▓░ ",
        ),
        (
            "  ░▓ ══[═╬═]══ ▓░ ",
            " ▓═╢   ║▒╬▒║   ╟═▓",
            "  ▒░ ══[═╩═]══ ░▒ ",
        ),
    ),
}

# 3-row x 4-frame subtle ancient crests.
_CRESTS: dict[str, tuple[tuple[str, str, str], ...]] = {
    "tome": (
        (
            "   .   *   ___..___   +   .   ",
            "  +  ~   .(  _||_  ).   *  ~  ",
            "    .   (___/ || \\___)   .    ",
        ),
        (
            "   *   +   ___..___   .   *   ",
            "  .  *   .(  _||_  ).   ~  +  ",
            "    +   (___/ || \\___)   *    ",
        ),
        (
            "   +   .   ___..___   *   +   ",
            "  ~  .   .(  _||_  ).   +  .  ",
            "    *   (___/ || \\___)   ~    ",
        ),
        (
            "   ~   *   ___..___   +   .   ",
            "  .  +   .(  _||_  ).   .  *  ",
            "    .   (___/ || \\___)   +    ",
        ),
    ),
    "grave": (
        (
            "    .     *   __   +     .    ",
            "   ~    .   _(  )_   .    *   ",
            "    ..::.  |  ++  |  .::..    ",
        ),
        (
            "    *     .   __   *     +    ",
            "   .    +   _(  )_   ~    .   ",
            "    ..::.  |  ++  |  .::..    ",
        ),
        (
            "    +     ~   __   .     .    ",
            "   *    .   _(  )_   +    ~   ",
            "    ..::.  |  ++  |  .::..    ",
        ),
        (
            "    .     +   __   ~     *    ",
            "   .    *   _(  )_   .    +   ",
            "    ..::.  |  ++  |  .::..    ",
        ),
    ),
    "stars": (
        (
            "  *   .    +  /\\  .    *   +  ",
            "    ~   .    <  >    +   .    ",
            "  .   +   *   \\/   ~   .   *  ",
        ),
        (
            "  +   *    .  /\\  +    .   *  ",
            "    .   +    <  >    *   ~    ",
            "  *   .   ~   \\/   .   +   .  ",
        ),
        (
            "  .   +    *  /\\  ~    +   .  ",
            "    *   .    <  >    .   +    ",
            "  +   ~   .   \\/   *   .   +  ",
        ),
        (
            "  ~   .    +  /\\  *    .   ~  ",
            "    +   *    <  >    ~   .    ",
            "  .   *   +   \\/   +   *   .  ",
        ),
    ),
    "portal": (
        (
            "    .   *  ._..__.._.  +   .  ",
            "   +   ~  (  .****.  )  *   ~ ",
            "    .    __|  ++++  |__    .  ",
        ),
        (
            "    *   +  ._..__.._.  .   *  ",
            "   .   *  (  +....+  )  ~   + ",
            "    +    __|  ****  |__    *  ",
        ),
        (
            "    +   .  ._..__.._.  *   +  ",
            "   ~   .  (  *++++*  )  +   . ",
            "    *    __|  ....  |__    ~  ",
        ),
        (
            "    ~   *  ._..__.._.  +   .  ",
            "   .   +  (  .~~~~.  )  .   * ",
            "    .    __|  ++++  |__    +  ",
        ),
    ),
    "lantern": (
        (
            "    .   *    _||_    +   .    ",
            "   +   .    ( ** )    .   *   ",
            "    ~   .    \\__/    *   ~    ",
        ),
        (
            "    *   +    _||_    .   +    ",
            "   .   ~    ( ++ )    *   .   ",
            "    +   *    \\__/    .   +    ",
        ),
        (
            "    +   .    _||_    *   ~    ",
            "   *   .    ( .. )    +   .   ",
            "    .   +    \\__/    ~   *    ",
        ),
        (
            "    ~   *    _||_    +   .    ",
            "   .   +    ( ** )    .   *   ",
            "    *   .    \\__/    +   .    ",
        ),
    ),
    "altar": (
        (
            "   *    .    ~  ~    .    *   ",
            "  (|)  ..  __/__\\__  ..  (|)  ",
            "  [|] ::: |________| ::: [|]  ",
        ),
        (
            "   +    ~    .  *    ~    +   ",
            "  (|)  ..  __/__\\__  ..  (|)  ",
            "  [|] ::: |________| ::: [|]  ",
        ),
        (
            "   ^    .    +  ~    .    ^   ",
            "  (|)  ..  __/__\\__  ..  (|)  ",
            "  [|] ::: |________| ::: [|]  ",
        ),
        (
            "   *    ~    ^  .    ~    *   ",
            "  (|)  ..  __/__\\__  ..  (|)  ",
            "  [|] ::: |________| ::: [|]  ",
        ),
    ),
}


@dataclass(frozen=True)
class FrameBox:
    """Safe interior text rectangle inside a rendered fairy frame."""

    left: int
    top: int
    width: int
    height: int

    def centered(self, width: int, height: int | None = None) -> FrameBox:
        """Return the part in the middle that holds a block of ``width`` columns.

        With ``height`` the block is also centered between top and bottom. Lists that scroll
        leave it out, so that they start at the top and use all rows.
        """
        w = max(1, min(width, self.width))
        h = self.height if height is None else max(1, min(height, self.height))
        return FrameBox(
            self.left + (self.width - w) // 2, self.top + (self.height - h) // 2, w, h
        )


def _sparkle_color(primary: str, phase: int, secondary: str = "cyan") -> str:
    return primary if phase % 2 == 0 and secondary != HEALTH else secondary


def _render_tech_frame(
    screen: Screen,
    title: str,
    *,
    tick: int = 0,
    motif: str = "tome",
    inner_color: str = "cyan",
    outer_color: str = "yellow",
    show_crest: bool = False,
    footer: str = "",
    footer_color: str = "cyan",
    bottom_margin: int = 1,
) -> FrameBox:
    """Draw a Tech layered parallel-line border: solid inner frame + moving outer parallax."""
    w = screen.width
    h = screen.height
    bottom_y = max(3, h - 1 - bottom_margin)
    screen.clear()

    # --- Layer 1 (outer): moving pixel-art counter-scrolling parallax bands ---
    top_n = len(_TECH_TOP_BAND)
    bot_n = len(_TECH_BOT_BAND)
    left_n = len(_TECH_LEFT_BAND)
    right_n = len(_TECH_RIGHT_BAND)

    for x in range(w):
        ch_t = _TECH_TOP_BAND[(x - tick) % top_n]
        if ch_t == " " and (x - (tick // 2)) % 9 == 0:
            ch_t = "·"
        if ch_t != " ":
            screen.put(
                x,
                0,
                ch_t,
                outer_color,
                bold=(ch_t in _TECH_BOLD_GLYPHS),
                dim=(ch_t in _TECH_DIM_GLYPHS),
            )
        ch_b = _TECH_BOT_BAND[(x + tick) % bot_n]
        if ch_b == " " and (x + (tick // 2)) % 9 == 0:
            ch_b = "·"
        if ch_b != " " and bottom_y < h:
            screen.put(
                x,
                bottom_y,
                ch_b,
                outer_color,
                bold=(ch_b in _TECH_BOLD_GLYPHS),
                dim=(ch_b in _TECH_DIM_GLYPHS),
            )

    for y in range(1, bottom_y):
        ch_l = _TECH_LEFT_BAND[(y - tick) % left_n]
        if ch_l != " ":
            screen.put(
                0,
                y,
                ch_l,
                outer_color,
                bold=(ch_l in _TECH_BOLD_GLYPHS),
                dim=(ch_l in _TECH_DIM_GLYPHS),
            )
        if w > 1:
            ch_r = _TECH_RIGHT_BAND[(y + tick) % right_n]
            if ch_r != " ":
                screen.put(
                    w - 1,
                    y,
                    ch_r,
                    outer_color,
                    bold=(ch_r in _TECH_BOLD_GLYPHS),
                    dim=(ch_r in _TECH_DIM_GLYPHS),
                )

    # --- Layer 2 (inner): solid stationary double-line border ---
    if w >= 4 and bottom_y >= 3:
        inner_w = max(0, w - 4)
        top_row = "╔" + ("═" * inner_w) + "╗"
        bot_row = "╚" + ("═" * inner_w) + "╝"
        screen.put(1, 1, top_row, inner_color, bold=True)
        screen.put(1, bottom_y - 1, bot_row, inner_color, bold=True)
        for y in range(2, bottom_y - 1):
            screen.put(1, y, "║", inner_color, bold=True)
            screen.put(w - 2, y, "║", inner_color, bold=True)

        clean_title = " ".join(title.split())
        if clean_title:
            max_inner = max(4, w - 10)
            if len(clean_title) > max_inner:
                clean_title = clean_title[: max(1, max_inner - 3)].rstrip() + "..."
            banner = f"[ {clean_title} ]"
            tx = max(2, (w - len(banner)) // 2)
            screen.put(tx, 1, banner[: max(0, w - tx - 2)], inner_color, bold=True)

    crest_frames = _TECH_CRESTS.get(motif, _TECH_CRESTS["tome"])
    if show_crest and h >= 25 and w >= 36:
        crest = crest_frames[(tick // 2) % len(crest_frames)]
        for dy, line in enumerate(crest):
            lx = max(3, (w - len(line)) // 2)
            color = inner_color if dy == 1 else outer_color
            screen.put(lx, 3 + dy, line[: max(0, w - lx - 3)], color, bold=(dy == 1))
        box = FrameBox(left=3, top=7, width=max(20, w - 6), height=max(4, bottom_y - 8))
    else:
        box = FrameBox(left=3, top=3, width=max(20, w - 6), height=max(4, bottom_y - 4))

    if footer and h >= 2:
        x = max(0, (w - len(footer)) // 2)
        screen.put(x, h - 1, footer[:w], footer_color, bold=(footer_color == "yellow"))

    return box


def _ping_pong(tick: int, span: int) -> int:
    if span <= 1:
        return 0
    cycle = 2 * (span - 1)
    pos = tick % cycle
    return pos if pos < span else cycle - pos


def _render_pipboy_frame(
    screen: Screen,
    title: str,
    *,
    tick: int = 0,
    motif: str = "tome",
    inner_color: str = "green",
    outer_color: str = "yellow",
    show_crest: bool = False,
    footer: str = "",
    footer_color: str = "cyan",
    bottom_margin: int = 1,
) -> FrameBox:
    """Pip-Boy CRT bezel: single-line calibrated frame + fast ping-pong phosphor scan-head."""
    _ = motif
    w, h = screen.width, screen.height
    bottom_y = max(3, h - 1 - bottom_margin)
    screen.clear()

    # Outer CRT phosphor scan-head (ping-pong horizontally, vertical retrace downward).
    head_w = max(1, w)
    head_t = _ping_pong(tick * 3, head_w)
    head_b = (w - 1) - _ping_pong(tick * 3 + 2, head_w)
    for x in range(w):
        if x == head_t:
            screen.put(x, 0, "█", outer_color, bold=True)
        elif abs(x - head_t) == 1:
            screen.put(x, 0, "▓", outer_color, bold=True)
        elif abs(x - head_t) == 2:
            screen.put(x, 0, "▒", outer_color)
        elif abs(x - head_t) == 3:
            screen.put(x, 0, "░", outer_color, dim=True)
        elif x % 8 == 0:
            screen.put(x, 0, "·", outer_color, dim=True)

        if bottom_y < h:
            if x == head_b:
                screen.put(x, bottom_y, "█", outer_color, bold=True)
            elif abs(x - head_b) == 1:
                screen.put(x, bottom_y, "▓", outer_color, bold=True)
            elif abs(x - head_b) == 2:
                screen.put(x, bottom_y, "▒", outer_color)
            elif abs(x - head_b) == 3:
                screen.put(x, bottom_y, "░", outer_color, dim=True)
            elif x % 8 == 0:
                screen.put(x, bottom_y, "·", outer_color, dim=True)

    v_span = max(1, bottom_y - 1)
    retrace_y = 1 + (tick % v_span)
    for y in range(1, bottom_y):
        dist = (y - retrace_y) % v_span
        ch = "┃" if dist == 0 else ("│" if dist == 1 else ("·" if y % 4 == 0 else " "))
        if ch != " ":
            screen.put(0, y, ch, outer_color, bold=(dist == 0), dim=(ch == "·"))
            if w > 1:
                screen.put(w - 1, y, ch, outer_color, bold=(dist == 0), dim=(ch == "·"))

    # Inner stationary single-line calibrated bezel.
    if w >= 4 and bottom_y >= 3:
        inner_w = max(0, w - 4)
        top_chars = ["─"] * inner_w
        bot_chars = ["─"] * inner_w
        for idx in range(0, inner_w):
            if (idx + 1) % 10 == 0:
                top_chars[idx] = "┬"
                bot_chars[idx] = "┴"
        screen.put(1, 1, "┌" + "".join(top_chars) + "┐", inner_color, bold=True)
        screen.put(1, bottom_y - 1, "└" + "".join(bot_chars) + "┘", inner_color, bold=True)
        for y in range(2, bottom_y - 1):
            lc = "├" if y % 5 == 0 else "│"
            rc = "┤" if y % 5 == 0 else "│"
            screen.put(1, y, lc, inner_color, bold=True)
            screen.put(w - 2, y, rc, inner_color, bold=True)

        clean_title = " ".join(title.split())
        if clean_title:
            max_inner = max(4, w - 12)
            if len(clean_title) > max_inner:
                clean_title = clean_title[: max(1, max_inner - 3)].rstrip() + "..."
            banner = f"┤ [ {clean_title} ] ├"
            tx = max(2, (w - len(banner)) // 2)
            screen.put(tx, 1, banner[: max(0, w - tx - 2)], inner_color, bold=True)

    crest_frames = _PIPBOY_CRESTS["default"]
    if show_crest and h >= 25 and w >= 36:
        crest = crest_frames[tick % len(crest_frames)]
        for dy, line in enumerate(crest):
            lx = max(3, (w - len(line)) // 2)
            screen.put(lx, 3 + dy, line[: max(0, w - lx - 3)], inner_color, bold=(dy == 1))
        box = FrameBox(left=3, top=7, width=max(20, w - 6), height=max(4, bottom_y - 8))
    else:
        box = FrameBox(left=3, top=3, width=max(20, w - 6), height=max(4, bottom_y - 4))

    if footer and h >= 2:
        x = max(0, (w - len(footer)) // 2)
        screen.put(x, h - 1, footer[:w], footer_color)
    return box


def _render_mojave_frame(
    screen: Screen,
    title: str,
    *,
    tick: int = 0,
    motif: str = "tome",
    inner_color: str = "yellow",
    outer_color: str = "red",
    show_crest: bool = False,
    footer: str = "",
    footer_color: str = "yellow",
    bottom_margin: int = 1,
) -> FrameBox:
    """New Vegas Mojave chassis: heavy block corners + expanding center-outward radar pings."""
    _ = motif
    w, h = screen.width, screen.height
    bottom_y = max(3, h - 1 - bottom_margin)
    screen.clear()

    # Outer symmetrical center-outward radar ping + deterministic Geiger sparks.
    cx = w // 2
    half_w = max(1, cx)
    wave1 = (tick * 2) % half_w
    wave2 = (tick * 2 + half_w // 2) % half_w
    for x in range(w):
        dist = abs(x - cx)
        ch = " "
        if dist in (wave1, wave2):
            ch = "‹" if x < cx else ("›" if x > cx else "◈")
        elif dist - 1 in (wave1, wave2):
            ch = "«" if x < cx else "»"
        elif (x * 7 + tick * 13) % 29 == 0:
            ch = _GEIGER_SPARKS[(x + tick) % len(_GEIGER_SPARKS)]
        if ch != " ":
            bold = ch in ("‹", "›", "◈")
            dim = ch in _GEIGER_SPARKS
            screen.put(x, 0, ch, outer_color, bold=bold, dim=dim)
            if bottom_y < h:
                screen.put(x, bottom_y, ch, outer_color, bold=bold, dim=dim)

    cy = bottom_y // 2
    half_h = max(1, cy)
    vwave = tick % half_h
    for y in range(1, bottom_y):
        vdist = abs(y - cy)
        vch = " "
        if vdist == vwave:
            vch = "▲" if y < cy else ("▼" if y > cy else "◈")
        elif vdist == vwave + 1:
            vch = "▴" if y < cy else "▾"
        elif (y * 11 + tick * 5) % 13 == 0:
            vch = _GEIGER_SPARKS[(y + tick) % len(_GEIGER_SPARKS)]
        if vch != " ":
            bold = vch in ("▲", "▼", "◈")
            dim = vch in _GEIGER_SPARKS
            screen.put(0, y, vch, outer_color, bold=bold, dim=dim)
            if w > 1:
                screen.put(w - 1, y, vch, outer_color, bold=bold, dim=dim)

    # Inner stationary riveted heavy block-corner chassis.
    if w >= 4 and bottom_y >= 3:
        inner_w = max(0, w - 4)
        screen.put(1, 1, "▛" + ("━" * inner_w) + "▜", inner_color, bold=True)
        screen.put(1, bottom_y - 1, "▙" + ("━" * inner_w) + "▟", inner_color, bold=True)
        for y in range(2, bottom_y - 1):
            lc = "┣" if y % 6 == 0 else "┃"
            rc = "┫" if y % 6 == 0 else "┃"
            screen.put(1, y, lc, inner_color, bold=True)
            screen.put(w - 2, y, rc, inner_color, bold=True)

        clean_title = " ".join(title.split())
        if clean_title:
            max_inner = max(4, w - 12)
            if len(clean_title) > max_inner:
                clean_title = clean_title[: max(1, max_inner - 3)].rstrip() + "..."
            banner = f"◀━ {clean_title} ━▶"
            tx = max(2, (w - len(banner)) // 2)
            screen.put(tx, 1, banner[: max(0, w - tx - 2)], inner_color, bold=True)

    crest_frames = _MOJAVE_CRESTS["default"]
    if show_crest and h >= 25 and w >= 36:
        crest = crest_frames[tick % len(crest_frames)]
        for dy, line in enumerate(crest):
            lx = max(3, (w - len(line)) // 2)
            screen.put(lx, 3 + dy, line[: max(0, w - lx - 3)], inner_color, bold=(dy == 1))
        box = FrameBox(left=3, top=7, width=max(20, w - 6), height=max(4, bottom_y - 8))
    else:
        box = FrameBox(left=3, top=3, width=max(20, w - 6), height=max(4, bottom_y - 4))

    if footer and h >= 2:
        x = max(0, (w - len(footer)) // 2)
        screen.put(x, h - 1, footer[:w], footer_color)
    return box


def _render_vault_frame(
    screen: Screen,
    title: str,
    *,
    tick: int = 0,
    motif: str = "tome",
    inner_color: str = "cyan",
    outer_color: str = "yellow",
    show_crest: bool = False,
    footer: str = "",
    footer_color: str = "yellow",
    bottom_margin: int = 1,
) -> FrameBox:
    """Vault-Tec blast bulkhead: armored double-line frame + ratcheting cog teeth & pistons."""
    _ = motif
    w, h = screen.width, screen.height
    bottom_y = max(3, h - 1 - bottom_margin)
    screen.clear()

    # Outer heavy mechanical gear-tooth ratchet across distinct 8-column rack frames.
    top_rack = _VAULT_TOP_RACKS[tick % len(_VAULT_TOP_RACKS)]
    bot_rack = _VAULT_BOT_RACKS[tick % len(_VAULT_BOT_RACKS)]
    for x in range(w):
        ch_t = top_rack[x % len(top_rack)]
        ch_b = bot_rack[x % len(bot_rack)]
        if ch_t != " ":
            screen.put(
                x,
                0,
                ch_t,
                outer_color,
                bold=(ch_t in ("█", "▓")),
                dim=(ch_t == "▒"),
            )
        if ch_b != " " and bottom_y < h:
            screen.put(
                x,
                bottom_y,
                ch_b,
                outer_color,
                bold=(ch_b in ("█", "▓")),
                dim=(ch_b == "▒"),
            )

    side_idx = tick % len(_VAULT_SIDE_FRAMES)
    for y in range(1, bottom_y):
        lch = _VAULT_SIDE_FRAMES[(y + side_idx) % len(_VAULT_SIDE_FRAMES)]
        rch = _VAULT_SIDE_FRAMES[(y - side_idx) % len(_VAULT_SIDE_FRAMES)]
        screen.put(0, y, lch, outer_color, bold=(lch == "█"))
        if w > 1:
            screen.put(w - 1, y, rch, outer_color, bold=(rch == "█"))

    # Inner stationary armored bulkhead.
    if w >= 4 and bottom_y >= 3:
        inner_w = max(0, w - 4)
        top_chars = ["═"] * inner_w
        bot_chars = ["═"] * inner_w
        for idx in range(0, inner_w):
            if (idx + 1) % 12 == 0:
                top_chars[idx] = "╦"
                bot_chars[idx] = "╩"
        screen.put(1, 1, "╔" + "".join(top_chars) + "╗", inner_color, bold=True)
        screen.put(1, bottom_y - 1, "╚" + "".join(bot_chars) + "╝", inner_color, bold=True)
        for y in range(2, bottom_y - 1):
            lc = "╠" if y % 4 == 0 else "║"
            rc = "╣" if y % 4 == 0 else "║"
            screen.put(1, y, lc, inner_color, bold=True)
            screen.put(w - 2, y, rc, inner_color, bold=True)

        clean_title = " ".join(title.split())
        if clean_title:
            max_inner = max(4, w - 12)
            if len(clean_title) > max_inner:
                clean_title = clean_title[: max(1, max_inner - 3)].rstrip() + "..."
            banner = f"╟═╣ {clean_title} ╠═╢"
            tx = max(2, (w - len(banner)) // 2)
            screen.put(tx, 1, banner[: max(0, w - tx - 2)], inner_color, bold=True)

    crest_frames = _VAULT_CRESTS["default"]
    if show_crest and h >= 25 and w >= 36:
        crest = crest_frames[tick % len(crest_frames)]
        for dy, line in enumerate(crest):
            lx = max(3, (w - len(line)) // 2)
            screen.put(lx, 3 + dy, line[: max(0, w - lx - 3)], inner_color, bold=(dy == 1))
        box = FrameBox(left=3, top=7, width=max(20, w - 6), height=max(4, bottom_y - 8))
    else:
        box = FrameBox(left=3, top=3, width=max(20, w - 6), height=max(4, bottom_y - 4))

    if footer and h >= 2:
        x = max(0, (w - len(footer)) // 2)
        screen.put(x, h - 1, footer[:w], footer_color, bold=True)
    return box


def _frame_layout(
    screen: Screen,
    title: str,
    *,
    glyphs: str,
    tick_every: tuple[int, int],
    caps: tuple[str, str],
    crest: tuple[str, str, str],
    inner_color: str,
    show_crest: bool,
    footer: str,
    footer_color: str,
    bottom_y: int,
) -> FrameBox:
    """Draw the still inner border, title, crest and footer; return the space for the text.

    ``glyphs`` are the top left, horizontal, top right, vertical, bottom left and bottom right
    glyphs, then the marks on the top, bottom, left and right side, one per ``tick_every``.
    """
    w, h = screen.width, screen.height
    tl, hz, tr, vt, bl, br, mark_t, mark_b, mark_l, mark_r = glyphs
    every_x, every_y = tick_every
    if w >= 4:
        for y, left, mark, right in ((1, tl, mark_t, tr), (bottom_y - 1, bl, mark_b, br)):
            row = "".join(mark if i % every_x == 0 else hz for i in range(1, w - 3))
            screen.put(1, y, left + row + right, inner_color, bold=True)
        for y in range(2, bottom_y - 1):
            marked = y % every_y == 0
            screen.put(1, y, mark_l if marked else vt, inner_color, bold=True)
            screen.put(w - 2, y, mark_r if marked else vt, inner_color, bold=True)
        clean_title = " ".join(title.split())
        if clean_title:
            max_inner = max(4, w - 12)
            if len(clean_title) > max_inner:
                clean_title = clean_title[: max(1, max_inner - 3)].rstrip() + "..."
            banner = f"{caps[0]} {clean_title} {caps[1]}"
            tx = max(2, (w - len(banner)) // 2)
            screen.put(tx, 1, banner[: max(0, w - tx - 2)], inner_color, bold=True)

    top = 3
    if show_crest and h >= 25 and w >= 36:
        for dy, line in enumerate(crest):
            screen.put((w - len(line)) // 2, 3 + dy, line, inner_color, bold=(dy == 1))
        top = 7
    if footer and h >= 2:
        screen.put(max(0, (w - len(footer)) // 2), h - 1, footer[:w], footer_color)
    return FrameBox(
        left=3, top=top, width=max(20, w - 6), height=max(4, bottom_y - top - 1)
    )


def _render_ashland_frame(
    screen: Screen,
    title: str,
    *,
    tick: int = 0,
    inner_color: str = "yellow",
    outer_color: str = "grey",
    show_crest: bool = False,
    footer: str = "",
    footer_color: str = "yellow",
    bottom_margin: int = 1,
) -> FrameBox:
    """Morrowind: Dwemer brass border in an ash storm that blows to the right and settles."""
    w, h = screen.width, screen.height
    bottom_y = max(3, h - 1 - bottom_margin)
    screen.clear()

    def ash(x: int, y: int, ch: str) -> None:
        if ch != " ":
            screen.put(x, y, ch, outer_color, bold=(ch == "▓"), dim=(ch in _ASH_SPECKS))

    for x in range(w):
        ash(x, 0, _ASH_GUST[(x - tick * 2) % len(_ASH_GUST)])
        if bottom_y < h:
            ash(x, bottom_y, _ASH_DRIFT[(x - tick) % len(_ASH_DRIFT)])
    for y in range(1, bottom_y):
        ash(0, y, _ASH_FALL[(y - tick) % len(_ASH_FALL)])
        if w > 1:
            ash(w - 1, y, _ASH_FALL[(y - tick + 5) % len(_ASH_FALL)])

    return _frame_layout(
        screen,
        title,
        glyphs="╓─╖║╙╜╥╨╟╢",
        tick_every=(14, 7),
        caps=("╢░", "░╟"),
        crest=_ASHLAND_CRESTS[tick % len(_ASHLAND_CRESTS)],
        inner_color=inner_color,
        show_crest=show_crest,
        footer=footer,
        footer_color=footer_color,
        bottom_y=bottom_y,
    )


def _render_castle_frame(
    screen: Screen,
    title: str,
    *,
    tick: int = 0,
    inner_color: str = "yellow",
    outer_color: str = "blue",
    show_crest: bool = False,
    footer: str = "",
    footer_color: str = "yellow",
    bottom_margin: int = 1,
) -> FrameBox:
    """Heroes of M&M: gilded border inside battlements that a hero's path arrows circle."""
    w, h = screen.width, screen.height
    bottom_y = max(3, h - 1 - bottom_margin)
    screen.clear()

    path = [(x, 0, "►", "▄") for x in range(w)]
    path += [(w - 1, y, "▼", "▐") for y in range(1, bottom_y)]
    path += [(x, bottom_y, "◄", "▀") for x in range(w - 1, -1, -1)]
    path += [(0, y, "▲", "▌") for y in range(bottom_y - 1, 0, -1)]
    for i, (x, y, arrow, stone) in enumerate(path):
        if y >= h:
            continue
        # Three steps in a row, then a pause, like the path of a hero on the adventure map.
        step = (i - tick) % 18
        if step in (0, 3, 6):
            screen.put(x, y, arrow, outer_color, bold=True)
        elif (x + y) % 4 < 2:
            screen.put(x, y, stone, outer_color, dim=True)

    return _frame_layout(
        screen,
        title,
        glyphs="╒═╕│╘╛╤╧╞╡",
        tick_every=(8, 3),
        caps=("╡▌", "▐╞"),
        crest=_CASTLE_CRESTS[tick % len(_CASTLE_CRESTS)],
        inner_color=inner_color,
        show_crest=show_crest,
        footer=footer,
        footer_color=footer_color,
        bottom_y=bottom_y,
    )


def _render_world_frame(
    screen: Screen,
    title: str,
    theme: WorldTheme,
    *,
    tick: int,
    inner_color: str,
    outer_color: str,
    show_crest: bool,
    footer: str,
    footer_color: str,
    bottom_margin: int,
) -> FrameBox:
    """Draw the frame a generated universe brought along."""
    bottom_y = max(3, screen.height - 1 - bottom_margin)
    screen.clear()
    for x, y, ch in border_cells(theme, screen.width, bottom_y, tick):
        if ch != " " and y < screen.height:
            screen.put(x, y, ch, outer_color, dim=ch in "·.░,'`")
    return _frame_layout(
        screen,
        title,
        glyphs=theme.frame.glyphs,
        tick_every=theme.frame.marks_every,
        caps=theme.frame.caps,
        crest=theme.crest[tick % len(theme.crest)],
        inner_color=inner_color,
        show_crest=show_crest,
        footer=footer,
        footer_color=footer_color,
        bottom_y=bottom_y,
    )


def render_fairy_frame(
    screen: Screen,
    title: str,
    *,
    tick: int = 0,
    motif: str = "tome",
    accent: str = "yellow",
    show_crest: bool = False,
    footer: str = "",
    footer_color: str = "cyan",
    deco_theme: str | None = None,
    inner_color: str | None = None,
    outer_color: str | None = None,
    bottom_margin: int = 1,
) -> FrameBox:
    """Clear ``screen`` and draw an animated frame in the active decoration theme.

    Returns the safe interior ``FrameBox`` for content rendering. Row
    ``screen.height - 1`` is reserved for ``footer``.
    """
    active = get_active_deco() if deco_theme is None else None
    eff_theme = normalize_deco_name(
        deco_theme or (active.theme if active is not None else "glitter")
    )
    world = world_theme(eff_theme)
    if world is not None:
        return _render_world_frame(
            screen,
            title,
            world,
            tick=tick,
            inner_color=inner_color or world.inner_color,
            outer_color=outer_color
            or (active.outer_color if active is not None else world.outer_color),
            show_crest=show_crest,
            footer=footer,
            footer_color=footer_color,
            bottom_margin=bottom_margin,
        )
    if eff_theme == "tech":
        eff_inner = inner_color or (active.inner_color if active is not None else "cyan")
        eff_outer = outer_color or (active.outer_color if active is not None else "yellow")
        return _render_tech_frame(
            screen,
            title,
            tick=tick,
            motif=motif,
            inner_color=eff_inner,
            outer_color=eff_outer,
            show_crest=show_crest,
            footer=footer,
            footer_color=footer_color,
            bottom_margin=bottom_margin,
        )
    if eff_theme in ("ashland", "castle"):
        render = _render_ashland_frame if eff_theme == "ashland" else _render_castle_frame
        default_outer = "grey" if eff_theme == "ashland" else "blue"
        return render(
            screen,
            title,
            tick=tick,
            inner_color=inner_color or (active.inner_color if active is not None else "yellow"),
            outer_color=outer_color
            or (active.outer_color if active is not None else default_outer),
            show_crest=show_crest,
            footer=footer,
            footer_color=footer_color,
            bottom_margin=bottom_margin,
        )
    if eff_theme == "pipboy":
        return _render_pipboy_frame(
            screen,
            title,
            tick=tick,
            motif=motif,
            inner_color=inner_color or (active.inner_color if active is not None else "green"),
            outer_color=outer_color or (active.outer_color if active is not None else "yellow"),
            show_crest=show_crest,
            footer=footer,
            footer_color=footer_color,
            bottom_margin=bottom_margin,
        )
    if eff_theme == "mojave":
        return _render_mojave_frame(
            screen,
            title,
            tick=tick,
            motif=motif,
            inner_color=inner_color or (active.inner_color if active is not None else "yellow"),
            outer_color=outer_color or (active.outer_color if active is not None else "red"),
            show_crest=show_crest,
            footer=footer,
            footer_color=footer_color,
            bottom_margin=bottom_margin,
        )
    if eff_theme == "vault":
        return _render_vault_frame(
            screen,
            title,
            tick=tick,
            motif=motif,
            inner_color=inner_color or (active.inner_color if active is not None else "cyan"),
            outer_color=outer_color or (active.outer_color if active is not None else "yellow"),
            show_crest=show_crest,
            footer=footer,
            footer_color=footer_color,
            bottom_margin=bottom_margin,
        )

    eff_accent = inner_color or (
        accent
        if accent != "yellow"
        else (active.inner_color if active is not None else "yellow")
    )
    eff_outer = outer_color or (active.outer_color if active is not None else "cyan")
    w = screen.width
    h = screen.height
    bottom_y = max(1, h - 1 - bottom_margin)
    screen.clear()

    # Base top and bottom dot rails (dim grey '.', never hyphen ligatures).
    rail = "." * w
    screen.put(0, 0, rail, "grey", dim=True)
    if bottom_y < h:
        screen.put(0, bottom_y, rail, "grey", dim=True)

    # Drifting glitter motes along top and bottom rails.
    for idx in range(0, max(1, w // 14)):
        mx = (idx * 17 + tick * 2 + 3) % max(1, w - 2) + 1
        glyph = _SPARKLE_CYCLE[(tick + idx) % len(_SPARKLE_CYCLE)]
        if glyph != ".":
            screen.put(
                mx,
                0,
                glyph,
                _sparkle_color(eff_accent, idx + tick, eff_outer),
                bold=(glyph == "*"),
            )
        bx = (w - 2 - ((idx * 19 + tick * 2 + 5) % max(1, w - 2)))
        if 0 < bx < w - 1 and bottom_y < h:
            bglyph = _SPARKLE_CYCLE[(tick + idx + 2) % len(_SPARKLE_CYCLE)]
            if bglyph != ".":
                screen.put(
                    bx,
                    bottom_y,
                    bglyph,
                    _sparkle_color(eff_accent, idx + tick + 1, eff_outer),
                    bold=(bglyph == "*"),
                )

    # Left and right filigree rails with sparse twinkling starlight.
    for y in range(1, bottom_y):
        left_ch = ":" if y % 3 == 0 else "."
        right_ch = ":" if y % 3 == 0 else "."
        screen.put(0, y, left_ch, "grey", dim=True)
        if w > 1:
            screen.put(w - 1, y, right_ch, "grey", dim=True)
        if (y + tick) % 6 == 0:
            star = "*" if (y + tick) % 12 == 0 else "+"
            screen.put(
                0, y, star, _sparkle_color(eff_accent, y + tick, eff_outer), bold=(star == "*")
            )
        if w > 1 and (y + tick + 3) % 6 == 0:
            star = "*" if (y + tick + 3) % 12 == 0 else "+"
            screen.put(
                w - 1,
                y,
                star,
                _sparkle_color(eff_accent, y + tick + 1, eff_outer),
                bold=(star == "*"),
            )

    # Twinkling corner ornaments.
    for i, (cx, cy) in enumerate(((0, 0), (w - 1, 0), (0, bottom_y), (w - 1, bottom_y))):
        if 0 <= cx < w and 0 <= cy < h:
            c_glyph = _CORNER_CYCLE[(tick + i) % len(_CORNER_CYCLE)]
            screen.put(
                cx, cy, c_glyph, _sparkle_color(eff_accent, i + tick, eff_outer), bold=True
            )

    # Centered title with animated flanking stars.
    clean_title = " ".join(title.split())
    if clean_title:
        orn = "*" if tick % 2 == 0 else "+"
        max_inner = max(4, w - 10)
        if len(clean_title) > max_inner:
            clean_title = clean_title[: max(1, max_inner - 3)].rstrip() + "..."
        banner = f" {orn} {clean_title} {orn} "
        tx = max(1, (w - len(banner)) // 2)
        screen.put(tx, 0, banner[: max(0, w - tx - 1)], eff_accent, bold=True)

    # Optional 3-row animated crest inside top of the frame.
    crest_frames = _CRESTS.get(motif, _CRESTS["tome"])
    if show_crest and h >= 25 and w >= 36:
        crest = crest_frames[(tick // 2) % len(crest_frames)]
        for dy, line in enumerate(crest):
            lx = max(2, (w - len(line)) // 2)
            color = eff_accent if dy == 1 else eff_outer
            screen.put(lx, 2 + dy, line[: max(0, w - lx - 2)], color, bold=(dy == 1))
        box = FrameBox(left=3, top=6, width=max(20, w - 6), height=max(4, bottom_y - 6))
    else:
        box = FrameBox(left=3, top=2, width=max(20, w - 6), height=max(4, bottom_y - 2))

    if footer and h >= 2:
        x = max(0, (w - len(footer)) // 2)
        screen.put(x, h - 1, footer[:w], footer_color, bold=(footer_color == "yellow"))

    return box


render_screen_frame = render_fairy_frame


def wait_animated_key(
    screen: Screen,
    render_fn: Callable[[int], None],
    *,
    tick_ms: int | None = None,
    start_tick: int = 0,
    due: float | None = None,
) -> tuple[str, int]:
    """Render ``render_fn(tick)``, animating gently while waiting on live terminals.

    ``due`` is a ``time.monotonic()`` at which it renders once more in between.

    On non-animated test screens (``supports_animation = False``), renders once and
    blocks immediately on ``screen.get_key()`` for deterministic headless tests.
    """
    tick = start_tick
    render_fn(tick)
    poll_fn = getattr(screen, "poll_key", None)
    if getattr(screen, "supports_animation", False) and callable(poll_fn):
        while True:
            wait_ms = tick_ms if tick_ms is not None else deco_tick_ms()
            left_ms = wait_ms if due is None else math.ceil((due - time.monotonic()) * 1000)
            early = left_ms < wait_ms
            key, art_ready = poll_key_or_art(poll_fn, max(0, min(wait_ms, left_ms)))
            if key is not None:
                return key, tick
            if due is not None and time.monotonic() >= due:
                due = None
            tick += not (art_ready or early)
            render_fn(tick)
    return screen.get_key(), tick
