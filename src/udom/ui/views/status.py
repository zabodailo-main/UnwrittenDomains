"""Status line view rendered dynamically from ruleset ``define()['stats']``."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from udom.engine.level import Level
from udom.ui.screen import Screen

if TYPE_CHECKING:
    from udom.engine.game import GameState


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
        f"{place}{danger}  T:{state.turn}  [{state.world_name}]"
        f"{div_tag}{god_tag}{lvl_tag}{status_tag}"
    )
    return stat_line, meta_line


def render_status(
    screen: Screen,
    state: GameState,
    rules_def: dict[str, Any],
    *,
    max_width: int | None = None,
) -> None:
    """Render the 2 status rows and bottom key hint row."""
    stat_line, meta_line = format_status_lines(state, rules_def)
    max_w = max(10, max_width if max_width is not None else screen.width)
    y0 = max(0, screen.height - 3)
    screen.put(0, y0, stat_line[:max_w], "white", bold=True)
    screen.put(0, y0 + 1, meta_line[:max_w], "cyan")
    hint = "[hjkl] move  [@] char  [/] gm  [i] inv  [K] codex  [C] chron  [?] help  [S] save"
    screen.put(0, y0 + 2, hint[:max_w], "grey", dim=True)
