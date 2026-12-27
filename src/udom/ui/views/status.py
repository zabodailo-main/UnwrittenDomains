"""Status line view rendered dynamically from ruleset ``define()['stats']``."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from udom.engine.entities import Entity
from udom.engine.level import Level
from udom.engine.needs import NEEDS, levels, tier
from udom.ui.screen import Screen

if TYPE_CHECKING:
    from udom.engine.game import GameState

_MAIN_SCREEN_HINTS: tuple[str, ...] = (
    "[hjkl] move",
    "[@] char",
    "[/] gm",
    "[i] inv",
    "[K] codex",
    "[C] chron",
    "[?] help",
    "[S] save",
    "[\\] pin",
    "[C-w] win",
    "[g] get",
    "[e] equip",
    "[q] use",
    "[D] drink",
    "[Z] sleep",
    "[z] abil",
    "[;] look",
    "[>/<] stairs",
    "[P] pray",
    "[T] talk",
    "[&] act",
    "[M] log",
    "[=] cfg",
    "[m] menu",
    "[L] legends",
    "[d] drop",
    "[t] throw",
    "[.] wait",
    "[Q] quit",
)


def format_hint_bar(items: Sequence[str], max_width: int, *, sep: str = "  ") -> str:
    """Pack as many complete key-hint items as fit within ``max_width`` without slicing labels."""
    if max_width <= 0 or not items:
        return ""
    chosen: list[str] = []
    used = 0
    for item in items:
        cost = len(item) if not chosen else len(sep) + len(item)
        if used + cost <= max_width:
            chosen.append(item)
            used += cost
    if not chosen:
        return items[0][:max_width]
    return sep.join(chosen)


def format_status_lines(state: GameState, rules_def: dict[str, Any]) -> tuple[str, str]:
    """Return the 2-line status HUD built directly from ruleset stat definitions."""
    player = state.entities.get(state.player_id)
    level: Level | None = state.levels.get(state.current_level_id)
    if player is None:
        return "No character.", ""

    xp_table = list(rules_def.get("xp_table", ()))
    parts: list[str] = []
    for sd in rules_def.get("stats", ()):
        display = sd.get("display", "value")
        if display == "hidden":
            continue
        sid = sd["id"]
        abbr = sd.get("abbr", sid[:2].title())
        val = int(round(player.stats.get(sid, 0.0)))
        if display == "current_max":
            max_id = sd.get("max_stat", f"{sid}_max")
            max_v = int(round(player.stats.get(max_id, val)))
            parts.append(f"{abbr}:{val}/{max_v}")
        elif sid == "xp" and xp_table:
            lvl = int(player.stats.get("level", 1))
            cap = f"/{xp_table[lvl]}" if 0 < lvl < len(xp_table) else ""
            parts.append(f"{abbr}:{val}{cap}")
        else:
            parts.append(f"{abbr}:{val}")

    stat_line = " ".join(parts)
    place = level.name if level is not None else "?"
    danger = f" D:{level.danger}" if level is not None and level.danger > 0 else ""
    status_names = {s["id"]: str(s["name"]).lower() for s in rules_def.get("statuses", ())}
    statuses = ",".join(status_names.get(s, s) for s in sorted(player.statuses))
    status_tag = f" [{statuses}]" if statuses else ""
    lvl_tag = ""
    if int(player.state.get("pending_stat_pts", 0) or 0) > 0 or int(
        player.state.get("pending_skill_pts", 0) or 0
    ) > 0:
        lvl_tag = " [+LVL]"
    god_tag = " [GOD]" if getattr(state, "god_mode", False) else ""
    if state.offline_mode:
        div_tag = " [Old Law]"
    elif state.budget:
        from udom.ai.budget import BudgetManager

        div_tag = f" {BudgetManager.from_dict(state.budget).divine_attention_bar()}"
    else:
        div_tag = ""
    meta_line = (
        f"{place}{danger}  T:{state.turn}  {needs_tag(player)}  [{state.world_name}]"
        f"{div_tag}{god_tag}{lvl_tag}{status_tag}"
    )
    return stat_line, meta_line


def needs_tag(player: Entity) -> str:
    """Return the food, water and sleep meters as ``F:80 W:55 S:90``."""
    now = levels(player)
    return " ".join(f"{n.label[0]}:{now[n.id]:.0f}" for n in NEEDS)


def need_color(value: float) -> str:
    return ("green", "yellow", "red", "red")[tier(value)]


_HUD_GLITTER: tuple[str, ...] = (
    ". * . + ",
    "  + . * ",
    ". ~ * . ",
    " + . ~ *",
)


def _vital_color(kind: str, frac: float) -> str:
    if kind == "hp":
        return "green" if frac > 0.6 else ("yellow" if frac > 0.3 else "red")
    if kind == "pp":
        return "cyan" if frac > 0.4 else ("blue" if frac > 0.15 else "magenta")
    # Warm ivory (xterm-256 #ffffd7; maps to white on 8-color terminals).
    return "x230"


def _mini_bar(
    frac: float,
    width: int,
    *,
    glitter: bool = False,
    tick: int = 0,
) -> tuple[str, str]:
    clamped = max(0.0, min(1.0, frac))
    filled_n = max(0, min(width, int(round(clamped * width))))
    if glitter and filled_n > 0:
        pos = tick % filled_n
        filled = "".join("▓" if i == pos else "█" for i in range(filled_n))
    else:
        filled = "█" * filled_n
    return filled, "░" * (width - filled_n)


def put_seg(
    screen: Screen,
    x: int,
    y: int,
    text: str,
    color: str,
    *,
    bold: bool = False,
    dim: bool = False,
    max_x: int,
) -> int:
    if x >= max_x or not text:
        return x
    clipped = text[: max(0, max_x - x)]
    screen.put(x, y, clipped, color, bold=bold, dim=dim)
    return x + len(clipped)


def _build_stat_tokens(
    state: GameState, rules_def: dict[str, Any]
) -> list[tuple[str, str, float | None]]:
    """Return ``(stat_id, label_text, bar_fraction_or_None)`` for visible stats."""
    player = state.entities.get(state.player_id)
    if player is None:
        return []
    xp_table = list(rules_def.get("xp_table", ()))
    out: list[tuple[str, str, float | None]] = []
    for sd in rules_def.get("stats", ()):
        display = sd.get("display", "value")
        if display == "hidden":
            continue
        sid = str(sd["id"])
        abbr = str(sd.get("abbr", sid[:2].title()))
        raw_val = float(player.stats.get(sid, 0.0))
        val = int(round(raw_val))
        if display == "current_max":
            max_id = str(sd.get("max_stat", f"{sid}_max"))
            max_v = max(1, int(round(float(player.stats.get(max_id, val)))))
            frac = max(0.0, min(1.0, raw_val / max_v))
            out.append((sid, f"{abbr}:{val}/{max_v}", frac if sid in ("hp", "pp") else None))
        elif sid == "xp" and xp_table:
            lvl = int(player.stats.get("level", 1))
            if 0 < lvl < len(xp_table):
                prev_xp = int(xp_table[lvl - 1])
                next_xp = int(xp_table[lvl])
                span = max(1, next_xp - prev_xp)
                frac = max(0.0, min(1.0, (raw_val - prev_xp) / span))
                out.append((sid, f"{abbr}:{val}/{next_xp}", frac))
            else:
                out.append((sid, f"{abbr}:{val}", 1.0))
        else:
            out.append((sid, f"{abbr}:{val}", None))
    return out


def render_status(
    screen: Screen,
    state: GameState,
    rules_def: dict[str, Any],
    *,
    max_width: int | None = None,
    tick: int = 0,
) -> None:
    """Render the 2 status rows (with colored mini-bars when wide) and key-hint row."""
    stat_line, meta_line = format_status_lines(state, rules_def)
    max_w = max(10, max_width if max_width is not None else screen.width)
    y0 = max(0, screen.height - 3)

    tokens = _build_stat_tokens(state, rules_def)
    if not tokens:
        screen.put(0, y0, stat_line[:max_w], "white", bold=True)
    else:
        plain_len = sum(len(lbl) for _, lbl, _ in tokens) + max(0, len(tokens) - 1)
        bar_ids = {sid for sid, _, frac in tokens if frac is not None}
        enabled_bars: set[str] = set()
        bar_w = 0
        if "hp" in bar_ids and "pp" in bar_ids and "xp" in bar_ids:
            if plain_len + 3 * 7 <= max_w:
                bar_w, enabled_bars = 6, {"hp", "pp", "xp"}
            elif plain_len + 3 * 5 <= max_w:
                bar_w, enabled_bars = 4, {"hp", "pp", "xp"}
            elif plain_len + 3 * 4 <= max_w:
                bar_w, enabled_bars = 3, {"hp", "pp", "xp"}
            elif plain_len + 2 * 5 <= max_w:
                bar_w, enabled_bars = 4, {"hp", "pp"}
        elif bar_ids and plain_len + len(bar_ids) * 5 <= max_w:
            bar_w, enabled_bars = 4, set(bar_ids)

        cx = 0
        for idx, (sid, lbl, frac) in enumerate(tokens):
            if idx > 0:
                cx = put_seg(screen, cx, y0, " ", "white", max_x=max_w)
            if sid in ("hp", "pp", "xp") and frac is not None:
                vcol = _vital_color(sid, frac)
                cx = put_seg(screen, cx, y0, lbl, vcol, bold=True, max_x=max_w)
                if sid in enabled_bars and bar_w > 0:
                    cx = put_seg(screen, cx, y0, " ", vcol, max_x=max_w)
                    glitter = (sid in ("hp", "pp") and frac >= 0.99) or (
                        sid == "xp" and frac >= 0.85
                    )
                    filled, empty = _mini_bar(frac, bar_w, glitter=glitter, tick=tick)
                    cx = put_seg(screen, cx, y0, filled, vcol, bold=True, max_x=max_w)
                    cx = put_seg(screen, cx, y0, empty, "grey", dim=True, max_x=max_w)
            elif sid == "gold":
                cx = put_seg(screen, cx, y0, lbl, "yellow", bold=True, max_x=max_w)
            else:
                cx = put_seg(screen, cx, y0, lbl, "white", bold=True, max_x=max_w)

    # Meta row: preserve exact text while highlighting badges and trailing ASCII glitter.
    if len(meta_line) > max_w:
        # The name of the world is the least urgent part of the line.
        meta_line = meta_line.replace(f"  [{state.world_name}]", "", 1)
    screen.put(0, y0 + 1, meta_line[:max_w], "cyan")
    player = state.entities.get(state.player_id)
    if player is not None:
        nx = meta_line.index(needs_tag(player))
        now = levels(player)
        for need, part in zip(NEEDS, needs_tag(player).split(), strict=True):
            low = tier(now[need.id]) > 0
            blink = tier(now[need.id]) < 2 or tick % 2 == 0
            put_seg(
                screen,
                nx,
                y0 + 1,
                part,
                need_color(now[need.id]) if low else "cyan",
                bold=low and blink,
                max_x=max_w,
            )
            nx += len(part) + 1
    if "[GOD]" in meta_line:
        gx = meta_line.index("[GOD]")
        if gx < max_w:
            screen.put(gx, y0 + 1, "[GOD]"[: max_w - gx], "magenta", bold=True)
    if "[+LVL]" in meta_line:
        lx = meta_line.index("[+LVL]")
        if lx < max_w:
            screen.put(lx, y0 + 1, "[+LVL]"[: max_w - lx], "yellow", bold=(tick % 2 == 0))
    if len(meta_line) + 12 <= max_w:
        pattern = _HUD_GLITTER[tick % len(_HUD_GLITTER)]
        gx = max_w - len(pattern)
        for i, ch in enumerate(pattern):
            if ch == " ":
                continue
            col = "yellow" if ch == "*" else ("cyan" if ch == "+" else "grey")
            screen.put(gx + i, y0 + 1, ch, col, bold=(ch == "*"), dim=(ch in ".~"))

    hint = format_hint_bar(_MAIN_SCREEN_HINTS, max_w)
    screen.put(0, y0 + 2, hint, "grey", dim=True)
