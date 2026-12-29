"""Animated ancient ASCII fairy frames and crests for static text screens.

Uses only pure ASCII punctuation (``.*+~:/\\()_|``) so every terminal font renders
fixed-width cells without hyphen-ligature or East-Asian-ambiguous width drift.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from udom.ui.art import poll_key_or_art
from udom.ui.deco import get_active_deco, normalize_deco_name
from udom.ui.screen import Screen

_CORNER_CYCLE: tuple[str, ...] = ("*", "+", ".", "+")
_SPARKLE_CYCLE: tuple[str, ...] = ("*", ".", "+", ".", "~", ".")

# Layered pixel-art parallel bands for the Tech decoration theme (counter-scrolling parallax).
_TECH_TOP_BAND = "  ░▒▓▀▀▀▓▒░   · "
_TECH_BOT_BAND = "  ░▒▓▄▄▄▓▒░   · "
_TECH_LEFT_BAND = " ░▒▓▌▓▒░  "
_TECH_RIGHT_BAND = " ░▒▓▐▓▒░  "
_TECH_BOLD_GLYPHS = frozenset("▓▀▄▌▐")
_TECH_DIM_GLYPHS = frozenset("░·")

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
    return primary if phase % 2 == 0 else secondary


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
    """Clear ``screen`` and draw an animated Fairy or Tech layered parallax frame.

    Returns the safe interior ``FrameBox`` for content rendering. Row
    ``screen.height - 1`` is reserved for ``footer``.
    """
    active = get_active_deco() if deco_theme is None else None
    eff_theme = normalize_deco_name(
        deco_theme or (active.theme if active is not None else "glitter")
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
    tick_ms: int = 240,
    start_tick: int = 0,
) -> tuple[str, int]:
    """Render ``render_fn(tick)``, animating gently while waiting on live terminals.

    On non-animated test screens (``supports_animation = False``), renders once and
    blocks immediately on ``screen.get_key()`` for deterministic headless tests.
    """
    tick = start_tick
    render_fn(tick)
    poll_fn = getattr(screen, "poll_key", None)
    if getattr(screen, "supports_animation", False) and callable(poll_fn):
        while True:
            key, art_ready = poll_key_or_art(poll_fn, tick_ms)
            if key is not None:
                return key, tick
            tick += not art_ready
            render_fn(tick)
    return screen.get_key(), tick
