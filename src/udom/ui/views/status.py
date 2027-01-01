"""Status line view rendered dynamically from ruleset ``define()['stats']``."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, NamedTuple

from udom.engine.entities import Entity
from udom.engine.items import (
    is_launcher,
    item_qty,
    total_matching_ammo,
)
from udom.engine.level import Level
from udom.engine.needs import NEEDS, levels, tier
from udom.ui.deco import get_active_deco
from udom.ui.screen import Screen
from udom.ui.views.console import (
    alert_style,
    classify_affliction_tag,
    folded_chat_height,
    health_color,
    put_divider,
)
from udom.ui.world_theme import world_theme

if TYPE_CHECKING:
    from udom.engine.game import GameState

_MAIN_SCREEN_HINTS: tuple[str, ...] = (
    "[1-9] move",
    "[j] act",
    "[@] char",
    "[/] gm",
    "[b] bag",
    "[C] chron",
    "[?] help",
    "[S] save",
    "[K] killemall",
    "[e] eat",
    "[w] swap",
    "[q] use",
    "[z] abil",
    "[g] go quest",
    "[l] loot",
    "[Z] sleep",
    "[x] look",
    "[J] quests",
    "[&] gm act",
    "[M] log",
    "[c] codex",
    "[=] cfg",
    "[Tab] menu",
    "[H] legends",
    "[d] drop",
    "[t] shoot",
    "[.] wait",
    "[Q] quit",
    "[U] univ",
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
            cap = f"/{xp_table[lvl]}" if 0 < lvl < len(xp_table) else " MAX"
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
        f"{place}{danger}{status_tag}  T:{state.turn}  {needs_tag(player)}  [{state.world_name}]"
        f"{div_tag}{god_tag}{lvl_tag}"
    )
    return stat_line, meta_line


def needs_tag(player: Entity) -> str:
    """Return the food, water and sleep meters as ``F:80 W:55 S:90``."""
    now = levels(player)
    return " ".join(f"{n.label[0]}:{now[n.id]:.0f}" for n in NEEDS)


_NEED_COLORS = {"food": "x94", "water": "x25", "sleep": "x55"}


def need_color(need_id: str, value: float) -> str:
    """Return brown, dark blue or dark purple, or the warning color of a need that is low."""
    return (_NEED_COLORS[need_id], "yellow", "red", "red")[tier(value)]


def _short_name(name: str, limit: int = 18) -> str:
    """Return the last words of a name, which say what the thing is, cut to ``limit``."""
    words = name.split()
    while len(words) > 1 and len(" ".join(words)) > limit:
        words.pop(0)
    return " ".join(words)[:limit]


def ranged_hud_tag(
    player: Entity, store: Any, rules_def: dict[str, Any]
) -> tuple[str, str]:
    """Return ``(text, color)`` with the shots left for what is ready to fire, or ``('', '')``."""
    eq_r = player.equipment.get("ranged")
    if eq_r is not None:
        wpn = store.get(eq_r)
        if wpn is not None and is_launcher(wpn, rules_def):
            total = total_matching_ammo(player, wpn, store, rules_def)
            col = "red" if total == 0 else ("yellow" if total <= 5 else "green")
            return f"{_short_name(wpn.name)} {total}", col
    eq_m = player.equipment.get("missile")
    if eq_m is not None:
        ammo = store.get(eq_m)
        if ammo is not None:
            qty = item_qty(ammo)
            col = "yellow" if qty <= 3 else "white"
            return f"{_short_name(ammo.name)} {qty}", col
    return "", ""


# Warm ivory (xterm-256 #ffffd7; maps to white on 8-color terminals).
_XP_COLOR = "x230"
_HINTS_FROM_HEIGHT = 16
_BAR_MIN, _BAR_MAX = 3, 10
# Bars longer than this give their space to wider gaps between the entries.
_BAR_COMFORT = 4
_GAP_MAX = 3
#: The column with the status, and what stands around it: a margin, a gap, the line, a gap.
_SIDE_MIN, _SIDE_MAX, _SIDE_FRAME = 18, 22, 4
#: The panel right of the map, and its distance from it: a gap, a line, a gap.
_PANEL_MIN, _PANEL_MAX, _SIDE_GAP = 26, 80, 3
#: The rows of ``render_status`` that the columns replace.
BAR_ROWS = 2
# Gold and shots. Both count without a weapon too, so that wielding one moves nothing.
_SUPPLY_ROWS = 2

_HUD_GLITTER: tuple[str, ...] = (
    ". * . + ",
    "  + . * ",
    ". ~ * . ",
    " + . ~ *",
)
_HUD_PIPBOY_ECG: tuple[str, ...] = (
    "__/\\____",
    "___/\\___",
    "____/\\__",
    "_____/\\_",
    "_/\\_/\\__",
    "_/\\_____",
)
_HUD_MOJAVE_RADAR: tuple[str, ...] = (
    "(  ·  )",
    "( ▫·▫ )",
    "(( · ))",
    "‹( · )›",
    "(  :  )",
)
_HUD_VAULT_COG: tuple[str, ...] = (
    "[═▀▄═]",
    "[═▄▀═]",
    "[═█▀═]",
    "[═▀█═]",
)
# The moons Masser (large) and Secunda (small) pass each other.
_HUD_ASHLAND_MOONS: tuple[str, ...] = (
    "(  )   o",
    "(  )  o ",
    "(  ) o  ",
    "(  )o   ",
    "( o)    ",
    "(o )    ",
    "(  )    ",
    "(  )    ",
)
_HUD_CASTLE_BANNER: tuple[str, ...] = (
    "▙█▟ │▀▀▄",
    "▙█▟ │▀▄▄",
    "▙█▟ │▄▄▀",
    "▙█▟ │▄▀▀",
)


def _vital_color(kind: str, frac: float) -> str:
    if kind == "hp":
        return health_color(frac)
    if kind == "pp":
        return "cyan" if frac > 0.4 else ("blue" if frac > 0.15 else "magenta")
    return _XP_COLOR


def _stat_color(stat_id: str) -> str:
    """Return the color of a stat without a bar. The level belongs to the experience."""
    return {"gold": "yellow", "level": _XP_COLOR}.get(stat_id, "white")


def _mini_bar(
    frac: float,
    width: int,
    *,
    glitter: bool = False,
    tick: int = 0,
    blocks: bool = False,
) -> tuple[str, str]:
    """Return the full and the empty part of a bar.

    Thin lines keep bars above each other apart. ``blocks`` are easier to find in a row of text.
    """
    full, glint, empty = "█▓░" if blocks else "━╍─"
    clamped = max(0.0, min(1.0, frac))
    filled_n = max(0, min(width, int(round(clamped * width))))
    if glitter and filled_n > 0:
        pos = tick % filled_n
        filled = "".join(glint if i == pos else full for i in range(filled_n))
    else:
        filled = full * filled_n
    return filled, empty * (width - filled_n)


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
                out.append((sid, f"{abbr}:{val} MAX", 1.0))
        else:
            out.append((sid, f"{abbr}:{val}", None))
    return out


def hud_rows(screen_height: int) -> int:
    """Return how many rows ``render_status`` takes: short terminals go without key hints."""
    return 4 if screen_height >= _HINTS_FROM_HEIGHT else 3


class _Bar(NamedTuple):
    label: str
    short_label: str
    share: float
    color: str
    glitter: bool = False
    bold: bool = True
    quiet: bool = False


def _vital_bars(state: GameState, rules_def: dict[str, Any], tick: int) -> list[_Bar]:
    """Return the bars of life, power and the needs. Needs are quiet until one runs low."""
    player = state.player()
    bars: list[_Bar] = []
    for sid, label, frac in _build_stat_tokens(state, rules_def):
        if sid in ("hp", "pp") and frac is not None:
            bars.append(_Bar(label, label, frac, _vital_color(sid, frac), frac >= 0.99))
    now = levels(player)
    for need in NEEDS:
        value = now[need.id]
        fine = tier(value) == 0
        bars.append(
            _Bar(
                f"{need.label}:{value:.0f}",
                f"{need.label[0]}:{value:.0f}",
                value / 100,
                need_color(need.id, value),
                bold=not fine and (tier(value) < 2 or tick % 2 == 0),
                quiet=fine,
            )
        )
    return bars


def _put_label(screen: Screen, x: int, y: int, label: str, bar: _Bar, max_x: int) -> int:
    """Draw the name of a bar. The dark colors of quiet bars would be hard to read as text."""
    color = "white" if bar.quiet else bar.color
    return put_seg(screen, x, y, label, color, bold=bar.bold, dim=bar.quiet, max_x=max_x)


def _put_bar(
    screen: Screen,
    x: int,
    y: int,
    bar: _Bar,
    width: int,
    tick: int,
    max_x: int,
    *,
    blocks: bool = False,
) -> int:
    # Only a meter that is really empty looks empty.
    shown = max(bar.share, 1 / width) if bar.share > 0 else 0.0
    filled, empty = _mini_bar(shown, width, glitter=bar.glitter, tick=tick, blocks=blocks)
    x = put_seg(screen, x, y, filled, bar.color, bold=bar.bold, max_x=max_x)
    return put_seg(screen, x, y, empty, "grey", dim=True, max_x=max_x)


def render_vitals(
    screen: Screen, state: GameState, rules_def: dict[str, Any], y: int, max_w: int, tick: int = 0
) -> None:
    """Draw one row of bars: life, power, food, water and sleep. They grow with the width."""
    bars = _vital_bars(state, rules_def, tick)

    def _room(names: list[str], gap: int = 1) -> int:
        return (max_w - sum(map(len, names)) + gap) // len(names) - 1 - gap

    labels = [bar.label for bar in bars]
    if _room(labels) < _BAR_MIN:
        labels = [bar.short_label for bar in bars]
    gap = next((g for g in range(_GAP_MAX, 1, -1) if _room(labels, g) >= _BAR_COMFORT), 1)
    room = _room(labels, gap)
    bar_w = min(_BAR_MAX, room) if room >= _BAR_MIN else 0
    x = 0
    for label, bar in zip(labels, bars, strict=True):
        x = _put_label(screen, x, y, label, bar, max_w)
        if bar_w:
            x = _put_bar(screen, x + 1, y, bar, bar_w, tick, max_w, blocks=True)
        x += gap


def render_stats(
    screen: Screen, state: GameState, rules_def: dict[str, Any], y: int, max_w: int, tick: int = 0
) -> None:
    """Draw the stats that have no bar in the row above, and leave out what doesn't fit."""
    tokens = [t for t in _build_stat_tokens(state, rules_def) if t[0] not in ("hp", "pp")]
    used = sum(len(label) for _, label, _ in tokens)
    bar_room = _BAR_COMFORT + 1 if any(frac is not None for _, _, frac in tokens) else 0
    gap = next(
        (g for g in range(_GAP_MAX, 1, -1) if used + g * len(tokens) + bar_room <= max_w), 1
    )
    spare = max_w - used - gap * len(tokens)
    x = 0
    for sid, label, frac in tokens:
        if x + len(label) > max_w:
            continue
        color = _stat_color(sid) if frac is None else _vital_color(sid, frac)
        x = put_seg(screen, x, y, label, color, bold=True, max_x=max_w)
        if frac is not None and spare > _BAR_MIN:
            bar_w = min(_BAR_MAX, spare - 1)
            filled, empty = _mini_bar(
                frac, bar_w, glitter=frac >= 0.85, tick=tick, blocks=True
            )
            x = put_seg(screen, x + 1, y, filled, color, bold=True, max_x=max_w)
            x = put_seg(screen, x, y, empty, "grey", dim=True, max_x=max_w)
        x += gap


@dataclass(frozen=True)
class SideStatus:
    """The columns of the map area: the status, a line, the map, and what is around.

    ``panel_width`` is 0 if there is no room for a panel right of the map.
    """

    width: int
    map_left: int
    map_width: int
    panel_left: int
    panel_width: int


def _side_stats(
    state: GameState, rules_def: dict[str, Any], width: int
) -> tuple[list[tuple[str, str, float]], list[list[tuple[str, str]]]]:
    """Return the stats with a bar, and rows of the others, two in a row if they fit.

    Gold is not among them: it stands with the ammunition.
    """
    tokens = [t for t in _build_stat_tokens(state, rules_def) if t[0] not in ("hp", "pp")]
    barred = [(sid, label, frac) for sid, label, frac in tokens if frac is not None]
    plain = [(sid, label) for sid, label, frac in tokens if frac is None and sid != "gold"]
    rows: list[list[tuple[str, str]]] = []
    while plain:
        pair = plain[:2] if all(len(t[1]) < width // 2 for t in plain[:2]) else plain[:1]
        rows.append(pair)
        plain = plain[len(pair) :]
    return barred, rows


def _side_supplies(
    state: GameState, rules_def: dict[str, Any], width: int
) -> list[tuple[str, str]]:
    """Return ``(text, color)`` of the gold, and of the shots left if there is something to fire."""
    rows = [
        (label, _stat_color(sid))
        for sid, label, _ in _build_stat_tokens(state, rules_def)
        if sid == "gold"
    ]
    shots, color = ranged_hud_tag(state.player(), state.entities, rules_def)
    if shots:
        name, count = shots.rsplit(" ", 1)
        rows.append((f"{name[: width - len(count) - 1].rstrip()} {count}", color))
    return rows


def side_status(
    screen: Screen, state: GameState, rules_def: dict[str, Any]
) -> SideStatus | None:
    """Return the columns beside the map, or ``None`` if the status must stand below it.

    The rows of the map during play decide, so that the status doesn't jump in other modes.
    """
    level = state.levels.get(state.current_level_id)
    if level is None or state.entities.get(state.player_id) is None:
        return None
    if screen.height < _HINTS_FROM_HEIGHT:
        return None
    spare = screen.width - level.width - _SIDE_FRAME
    panel = spare - _SIDE_GAP - _SIDE_MIN >= _PANEL_MIN
    width = min(_SIDE_MAX, spare - _SIDE_GAP - _PANEL_MIN if panel else spare)
    if width < _SIDE_MIN:
        return None
    hud = hud_rows(screen.height) - BAR_ROWS
    chat_rows = folded_chat_height(screen.height, level.height, hud)
    if not chat_rows:
        return None
    map_rows = screen.height - hud - chat_rows
    barred, plain = _side_stats(state, rules_def, width)
    stats = len(_vital_bars(state, rules_def, 0)) + len(barred) + len(plain)
    # Look mode takes one row of the map for its header.
    if map_rows - 1 < stats + _SUPPLY_ROWS:
        return None
    map_left = width + _SIDE_FRAME
    panel_left = map_left + level.width + _SIDE_GAP
    panel_width = min(_PANEL_MAX, screen.width - panel_left) if panel else 0
    return SideStatus(width, map_left, level.width, panel_left, panel_width)


def render_side_status(
    screen: Screen,
    state: GameState,
    rules_def: dict[str, Any],
    side: SideStatus,
    *,
    top: int,
    rows: int,
    tick: int = 0,
) -> None:
    """Draw all stats left of the map, and a faint line on each side of the map.

    The bars are never longer than in the row below the map.
    """
    barred, plain = _side_stats(state, rules_def, side.width)
    supplies = _side_supplies(state, rules_def, side.width)
    bars = _vital_bars(state, rules_def, tick)
    bars += [
        _Bar(label, label, frac, _vital_color(sid, frac), frac >= 0.85)
        for sid, label, frac in barred
    ]
    left = 1
    end = left + side.width
    # Spare rows separate the bars, the stats and the supplies, and then the top.
    spare = rows - len(bars) - len(plain) - len(supplies)
    y = top + (spare > 2)
    label_w = max(len(bar.label) for bar in bars) + 1
    bar_w = min(_BAR_MAX, side.width - label_w)
    for bar in bars:
        _put_label(screen, left, y, bar.label, bar, end)
        if bar_w >= _BAR_MIN:
            _put_bar(screen, left + label_w, y, bar, bar_w, tick, end)
        y += 1
    y += spare > 1
    for row in plain:
        for i, (sid, label) in enumerate(row):
            put_seg(screen, left + i * label_w, y, label, _stat_color(sid), bold=True, max_x=end)
        y += 1
    y += spare > 0
    for text, color in supplies:
        put_seg(screen, left, y, text, color, bold=True, max_x=end)
        y += 1
    for x in (side.map_left - 2, side.map_left + side.map_width + 1):
        if x < screen.width:
            put_divider(screen, x, top, rows, get_active_deco(), tick, faint=True)


def meta_without_needs(player: Entity, meta_line: str) -> str:
    """Drop the text form of the meters from the second status line, where bars show them."""
    return meta_line.replace(f"  {needs_tag(player)}", "", 1)


def render_status(
    screen: Screen,
    state: GameState,
    rules_def: dict[str, Any],
    *,
    max_width: int | None = None,
    tick: int = 0,
    bars: bool = True,
) -> None:
    """Render the bars, the other stats, the place, and on tall screens the key hints.

    Without ``bars``, the two rows with the bars and stats stay free, and the shots left are not
    shown either: all that stands beside the map.
    """
    stat_line, meta_line = format_status_lines(state, rules_def)
    max_w = max(10, max_width if max_width is not None else screen.width)
    rows = hud_rows(screen.height)
    y0 = max(0, screen.height - rows) + 1

    player = state.entities.get(state.player_id)
    if player is None:
        screen.put(0, y0, stat_line[:max_w], "white", bold=True)
    else:
        meta_line = meta_without_needs(player, meta_line)
        if bars:
            render_vitals(screen, state, rules_def, y0 - 1, max_w, tick)
            render_stats(screen, state, rules_def, y0, max_w, tick)

    # Meta row: preserve exact text while highlighting badges and trailing ASCII glitter.
    rgd_text, rgd_col = (
        ranged_hud_tag(player, state.entities, rules_def)
        if player is not None and bars
        else ("", "")
    )
    # The shots left always stand at the right end, and the rest of the line makes room.
    full_w = max_w
    if rgd_text:
        max_w = max(0, max_w - len(rgd_text) - 2)
    if len(meta_line) > max_w:
        # The name of the world is the least urgent part of the line.
        meta_line = meta_line.replace(f"  [{state.world_name}]", "", 1)
    screen.put(0, y0 + 1, meta_line[:max_w], "cyan")
    if rgd_text:
        rx = max(0, full_w - len(rgd_text))
        screen.put(rx, y0 + 1, rgd_text[:full_w], rgd_col, bold=True)
    if player is not None and player.statuses:
        harmful = {
            s["id"] for s in rules_def.get("statuses", ()) if "harmful" in s.get("tags", ())
        }
        names = {s["id"]: str(s["name"]).lower() for s in rules_def.get("statuses", ())}
        deco = get_active_deco()
        wc = getattr(state, "world_concept", None)
        for sid in player.statuses:
            sx = meta_line.find(names.get(sid, sid), meta_line.find("["))
            if 0 <= sx < max_w:
                label = names.get(sid, sid)
                stag = classify_affliction_tag(status_id=sid, text_hint=label)
                if sid not in harmful and stag == "damage":
                    stag = "buff"
                col = alert_style(stag, deco, wc).marker_bright
                screen.put(sx, y0 + 1, label[: max_w - sx], col, bold=True)
    if "[GOD]" in meta_line:
        gx = meta_line.index("[GOD]")
        if gx < max_w:
            screen.put(gx, y0 + 1, "[GOD]"[: max_w - gx], "magenta", bold=True)
    if "[+LVL]" in meta_line:
        lx = meta_line.index("[+LVL]")
        if lx < max_w:
            screen.put(lx, y0 + 1, "[+LVL]"[: max_w - lx], "yellow", bold=(tick % 2 == 0))
    deco = get_active_deco()
    dtheme = deco.theme if deco is not None else "glitter"
    if len(meta_line) + 12 <= max_w:
        world = world_theme(dtheme)
        if world is not None and deco is not None:
            pattern = world.hud[tick % len(world.hud)]
            for i, ch in enumerate(pattern):
                accent = ch in world.band
                col = deco.outer_color if accent else deco.inner_color
                if ch != " ":
                    screen.put(max_w - len(pattern) + i, y0 + 1, ch, col, bold=accent)
        elif dtheme == "pipboy":
            pattern = _HUD_PIPBOY_ECG[tick % len(_HUD_PIPBOY_ECG)]
            gx = max_w - len(pattern)
            for i, ch in enumerate(pattern):
                col = deco.outer_color if ch in "/\\" else deco.inner_color
                screen.put(gx + i, y0 + 1, ch, col, bold=(ch in "/\\"), dim=(ch == "_"))
        elif dtheme == "mojave":
            pattern = _HUD_MOJAVE_RADAR[tick % len(_HUD_MOJAVE_RADAR)]
            gx = max_w - len(pattern)
            for i, ch in enumerate(pattern):
                if ch == " ":
                    continue
                col = deco.outer_color if ch in "‹›·" else deco.inner_color
                screen.put(gx + i, y0 + 1, ch, col, bold=(ch in "‹›()"), dim=(ch in "▫:"))
        elif dtheme == "vault":
            pattern = _HUD_VAULT_COG[tick % len(_HUD_VAULT_COG)]
            gx = max_w - len(pattern)
            for i, ch in enumerate(pattern):
                col = deco.outer_color if ch in "▀▄█" else deco.inner_color
                screen.put(gx + i, y0 + 1, ch, col, bold=(ch in "▀▄█"))
        elif dtheme == "ashland":
            pattern = _HUD_ASHLAND_MOONS[tick % len(_HUD_ASHLAND_MOONS)]
            gx = max_w - len(pattern)
            for i, ch in enumerate(pattern):
                if ch != " ":
                    # Masser is red, Secunda is pale.
                    col = "white" if ch == "o" else "brown"
                    screen.put(gx + i, y0 + 1, ch, col, bold=True)
        elif dtheme == "castle":
            pattern = _HUD_CASTLE_BANNER[tick % len(_HUD_CASTLE_BANNER)]
            gx = max_w - len(pattern)
            for i, ch in enumerate(pattern):
                if ch != " ":
                    col = deco.outer_color if i > 4 else deco.inner_color
                    screen.put(gx + i, y0 + 1, ch, col, bold=i > 4)
        else:
            pattern = _HUD_GLITTER[tick % len(_HUD_GLITTER)]
            gx = max_w - len(pattern)
            for i, ch in enumerate(pattern):
                if ch == " ":
                    continue
                col = "yellow" if ch == "*" else ("cyan" if ch == "+" else "grey")
                screen.put(gx + i, y0 + 1, ch, col, bold=(ch == "*"), dim=(ch in ".~"))

    if rows == 4:
        hint = format_hint_bar(_MAIN_SCREEN_HINTS, full_w)
        screen.put(0, y0 + 2, hint, "grey", dim=True)
