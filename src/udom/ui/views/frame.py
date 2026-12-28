"""Animated ancient ASCII fairy frames and crests for static text screens.

Uses only pure ASCII punctuation (``.*+~:/\\()_|``) so every terminal font renders
fixed-width cells without hyphen-ligature or East-Asian-ambiguous width drift.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from udom.ui.screen import Screen

_CORNER_CYCLE: tuple[str, ...] = ("*", "+", ".", "+")
_SPARKLE_CYCLE: tuple[str, ...] = ("*", ".", "+", ".", "~", ".")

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


def _sparkle_color(accent: str, phase: int) -> str:
    return accent if phase % 2 == 0 else "cyan"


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
) -> FrameBox:
    """Clear ``screen`` and draw an animated fairy-tale dot/starlight frame.

    Returns the safe interior ``FrameBox`` for content rendering. Row
    ``screen.height - 1`` is reserved for ``footer``.
    """
    w = screen.width
    h = screen.height
    bottom_y = max(1, h - 2)
    screen.clear()

    # Base top and bottom dot rails (dim grey '.', never hyphen ligatures).
    rail = "." * w
    screen.put(0, 0, rail, "grey", dim=True)
    if bottom_y < h:
        screen.put(0, bottom_y, rail, "grey", dim=True)

    # Drifting fairy motes along top and bottom rails.
    for idx in range(0, max(1, w // 14)):
        mx = (idx * 17 + tick * 2 + 3) % max(1, w - 2) + 1
        glyph = _SPARKLE_CYCLE[(tick + idx) % len(_SPARKLE_CYCLE)]
        if glyph != ".":
            screen.put(mx, 0, glyph, _sparkle_color(accent, idx + tick), bold=(glyph == "*"))
        bx = (w - 2 - ((idx * 19 + tick * 2 + 5) % max(1, w - 2)))
        if 0 < bx < w - 1 and bottom_y < h:
            bglyph = _SPARKLE_CYCLE[(tick + idx + 2) % len(_SPARKLE_CYCLE)]
            if bglyph != ".":
                screen.put(
                    bx,
                    bottom_y,
                    bglyph,
                    _sparkle_color(accent, idx + tick + 1),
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
            screen.put(0, y, star, _sparkle_color(accent, y + tick), bold=(star == "*"))
        if w > 1 and (y + tick + 3) % 6 == 0:
            star = "*" if (y + tick + 3) % 12 == 0 else "+"
            screen.put(w - 1, y, star, _sparkle_color(accent, y + tick + 1), bold=(star == "*"))

    # Twinkling corner ornaments.
    for i, (cx, cy) in enumerate(((0, 0), (w - 1, 0), (0, bottom_y), (w - 1, bottom_y))):
        if 0 <= cx < w and 0 <= cy < h:
            c_glyph = _CORNER_CYCLE[(tick + i) % len(_CORNER_CYCLE)]
            screen.put(cx, cy, c_glyph, _sparkle_color(accent, i + tick), bold=True)

    # Centered title with animated flanking stars.
    clean_title = " ".join(title.split())
    if clean_title:
        orn = "*" if tick % 2 == 0 else "+"
        max_inner = max(4, w - 10)
        if len(clean_title) > max_inner:
            clean_title = clean_title[: max(1, max_inner - 3)].rstrip() + "..."
        banner = f" {orn} {clean_title} {orn} "
        tx = max(1, (w - len(banner)) // 2)
        screen.put(tx, 0, banner[: max(0, w - tx - 1)], accent, bold=True)

    # Optional 3-row animated crest inside top of the frame.
    crest_frames = _CRESTS.get(motif, _CRESTS["tome"])
    if show_crest and h >= 25 and w >= 36:
        crest = crest_frames[(tick // 2) % len(crest_frames)]
        for dy, line in enumerate(crest):
            lx = max(2, (w - len(line)) // 2)
            color = accent if dy == 1 else "cyan"
            screen.put(lx, 2 + dy, line[: max(0, w - lx - 2)], color, bold=(dy == 1))
        box = FrameBox(left=3, top=6, width=max(20, w - 6), height=max(4, h - 8))
    else:
        box = FrameBox(left=3, top=2, width=max(20, w - 6), height=max(4, h - 4))

    if footer and h >= 2:
        screen.put(0, h - 1, footer[:w], footer_color, bold=(footer_color == "yellow"))

    return box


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
            key = poll_fn(tick_ms)
            if key is not None:
                return key, tick
            tick += 1
            render_fn(tick)
    return screen.get_key(), tick
