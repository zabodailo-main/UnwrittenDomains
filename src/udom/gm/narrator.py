"""Event-driven and periodic GM sensory narrator (sight, sound, smell, feelings)."""

from __future__ import annotations

import json
import re
import textwrap
import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from udom.ai.budget import BudgetManager
from udom.ai.prompts import render_prompt
from udom.ai.provider import AIProvider, AIRequest
from udom.engine.cues import gm_says
from udom.engine.items import annotate_item_mentions, format_item_stats
from udom.gm.adjudicator import _call_provider
from udom.gm.need_remarks import need_remark
from udom.rules.client import RulesInterface
from udom.rules.content import stat_name
from udom.ui.screen import Screen

if TYPE_CHECKING:
    from udom.engine.game import GameState

PERIODIC_INTERVAL_TURNS = 10
LOW_HP_COOLDOWN_TURNS = 12
AI_COOLDOWN_TURNS = 20
VICTORY_AI_COOLDOWN_TURNS = 8
#: What the GM is told about the last fight.
_RECENT_TURNS = 10
_RECENT_LINES = 12
_FAVOR_RE = re.compile(r" (?:dis)?approves \([+-]")
COMMENT_TTL_TURNS = 6
_AI_WORTHY_TRIGGERS: frozenset[str] = frozenset(
    {"enemy_spotted", "victory", "npc_spotted", "level_enter", "low_hp", "need_joke"}
)

_NOTABLE_FEATURES: frozenset[str] = frozenset(
    {"altar", "stairs_down", "stairs_up", "dungeon_entrance", "town_gate", "lava"}
)

_VICTORY_LINES: tuple[str, ...] = (
    "Well struck—{name} falls silent at your feet!",
    "Clean victory! {name} is laid low.",
    "The dust settles—you bested {name}.",
)

_ENEMY_SENSES: dict[str, tuple[str, str, str]] = {
    "undead": (
        "dry bone clicking in the dark",
        "cold dust and stale graves",
        "a chill locks at the base of your spine",
    ),
    "beast": (
        "a low, wet growl",
        "damp fur and coppery earth",
        "every muscle coils for flight or steel",
    ),
    "orc": (
        "heavy boots and harsh breath",
        "old iron, smoke, and sweat",
        "your pulse hammers a fierce warning",
    ),
    "demon": (
        "a crackling whisper beneath speech",
        "brimstone and scorched wax",
        "dread tightens coldly across your chest",
    ),
    "dragon": (
        "scales scraping like grinding stone",
        "cinders and blistered ash",
        "instinct screams that you are small here",
    ),
    "humanoid": (
        "sharp steel clearing leather",
        "rain-soaked cloth and lamp oil",
        "your eyes lock on every twitch of their hands",
    ),
    "default": (
        "slow footsteps closing in",
        "damp stone and bitter rust",
        "sharp unease pricks the back of your neck",
    ),
}

_NPC_SENSES: tuple[tuple[str, str, str], ...] = (
    (
        "quiet footsteps and a murmured greeting",
        "hearth-smoke and dried herbs",
        "a guarded relief settles in your shoulders",
    ),
    (
        "the soft rustle of travel-worn cloth",
        "parchment dust and old lantern oil",
        "curiosity warms beneath your caution",
    ),
    (
        "a calm breath and tapping fingers",
        "cool rain and cedar shavings",
        "you feel watched, though not unwelcome",
    ),
)

_LEVEL_SENSES: dict[str, tuple[str, str, str]] = {
    "town": (
        "muted voices and creaking shutters",
        "woodsmoke, wet timber, and soup",
        "some of the road's tension ebbs from your jaw",
    ),
    "dungeon": (
        "water dripping into distant blackness",
        "mold, old iron, and sealed air",
        "the darkness feels thick and watchful",
    ),
    "overworld_chunk": (
        "wind combing grass and distant branches",
        "loam, crushed pine, and open sky",
        "the wide horizon feels both free and exposed",
    ),
}

_AMBIENT_SENSES: tuple[tuple[str, str, str], ...] = (
    (
        "a faint draft hums past your ears",
        "the air smells faintly of ozone and ash",
        "something unseen seems to hold its breath",
    ),
    (
        "stone settles softly somewhere out of sight",
        "dust and old tallow hang in the stillness",
        "quiet vigilance keeps your hand near your gear",
    ),
    (
        "a distant chime or echo dies into silence",
        "cold iron and damp earth linger on the breeze",
        "a sudden nostalgia tugs at your thoughts",
    ),
)


def _actor_sense_key(tags: set[str] | tuple[str, ...]) -> str:
    tag_set = {str(t).lower() for t in tags}
    for key in ("undead", "dragon", "demon", "orc", "beast", "humanoid"):
        if key in tag_set:
            return key
    return "default"


_COMPASS_RE = re.compile(r"\b(?:(?:north|south)(?:east|west)?|east|west|here)\b")


def _direction_word(dx: int, dy: int) -> str:
    """Return a compass direction string from player delta ``(dx, dy)``."""
    ns = "north" if dy < 0 else ("south" if dy > 0 else "")
    ew = "west" if dx < 0 else ("east" if dx > 0 else "")
    return f"{ns}{ew}" or "here"


def latest_slain(state: GameState, count: int = 1) -> list[tuple[str, int | None]]:
    """Return ``(name, id)`` of the hero's last ``count`` victims in the Chronicle, newest first."""
    hero = f"e:{state.player_id}"
    slain: list[tuple[str, int | None]] = []
    for ev in reversed(state.chronicle):
        if len(slain) >= count:
            break
        actors = list(ev.get("actors", ()))
        summary = str(ev.get("summary", ""))
        if ev.get("type") != "kill" or " slew " not in summary or (actors and actors[0] != hero):
            continue
        # Runs saved by older versions don't tell the id.
        known = len(actors) > 2 and actors[2].startswith("e:")
        name = summary.split(" slew ", 1)[1].rstrip(".").strip() or "your foe"
        slain.append((name, int(actors[2][2:]) if known else None))
    return slain


def recent_events(state: GameState) -> list[str]:
    """Return the log of the last turns, oldest first, so that the GM needn't guess a fight."""
    return [
        m.text[:160]
        for m in state.story_messages()[-40:]
        if state.turn - m.turn <= _RECENT_TURNS and not _FAVOR_RE.search(m.text)
    ][-_RECENT_LINES:]


def scan_visible_situation(state: GameState, rules_def: dict[str, Any]) -> dict[str, Any]:
    """Summarize player vitals plus only currently visible actors, items, and features."""
    lvl = state.current_level()
    player = state.player()
    life_stat = str(rules_def.get("life_stat", "hp"))
    hp = int(round(float(player.stats.get(life_stat, 1.0))))
    hp_max = max(1, int(round(float(player.stats.get(f"{life_stat}_max", hp)))))
    pp = int(round(float(player.stats.get("pp", 0.0))))
    pp_max = max(0, int(round(float(player.stats.get("pp_max", 0.0)))))
    pending_lvl = (
        int(player.state.get("pending_stat_pts", 0) or 0) > 0
        or int(player.state.get("pending_skill_pts", 0) or 0) > 0
    )

    out: dict[str, Any] = {
        "hp": hp,
        "hp_max": hp_max,
        "hp_pct": round(100.0 * hp / hp_max, 1),
        "pp": pp,
        "pp_max": pp_max,
        "pp_pct": round(100.0 * pp / pp_max, 1) if pp_max > 0 else 100.0,
        "pending_lvl_pts": pending_lvl,
        "hostiles": [],
        "npcs": [],
        "items": [],
        "features": {},
    }
    if rules_def.get("themed"):
        out["names"] = {
            "pp": stat_name(rules_def, "pp"),
            **{t["id"]: t["name"] for t in rules_def["terrain"] if t.get("name")},
        }
    if player.pos is None:
        return out

    px, py = player.pos[1], player.pos[2]
    hostiles: list[tuple[int, dict[str, Any]]] = []
    npcs: list[tuple[int, dict[str, Any]]] = []
    for actor in state.entities.actors_on(lvl.id):
        if actor.id == player.id or actor.pos is None:
            continue
        ax, ay = actor.pos[1], actor.pos[2]
        if (ax, ay) not in lvl.visible:
            continue
        dist = max(abs(ax - px), abs(ay - py))
        entry = {"name": actor.name, "dir": _direction_word(ax - px, ay - py), "dist": dist}
        if actor.faction == "peaceful" or "npc" in actor.tags:
            npcs.append((dist, entry))
        else:
            hostiles.append((dist, entry))
    hostiles.sort(key=lambda t: t[0])
    npcs.sort(key=lambda t: t[0])
    out["hostiles"] = [e for _, e in hostiles]
    out["npcs"] = [e for _, e in npcs]

    items: list[tuple[int, dict[str, Any]]] = []
    for item in state.entities.items_on(lvl.id):
        if item.pos is None:
            continue
        ix, iy = item.pos[1], item.pos[2]
        if (ix, iy) not in lvl.visible:
            continue
        dist = max(abs(ix - px), abs(iy - py))
        item_entry: dict[str, Any] = {
            "name": item.name,
            "dir": _direction_word(ix - px, iy - py),
            "dist": dist,
        }
        st_txt = format_item_stats(item, rules_def=rules_def)
        if st_txt:
            item_entry["stats"] = st_txt
        items.append((dist, item_entry))
    items.sort(key=lambda t: t[0])
    out["items"] = [e for _, e in items]

    nearest_feat: dict[str, tuple[int, dict[str, Any]]] = {}
    for vx, vy in lvl.visible:
        if not lvl.in_bounds(vx, vy):
            continue
        tid = str(lvl.terrain[lvl.index(vx, vy)])
        if tid not in _NOTABLE_FEATURES:
            continue
        dist = max(abs(vx - px), abs(vy - py))
        prev = nearest_feat.get(tid)
        if prev is None or dist < prev[0]:
            nearest_feat[tid] = (dist, {"dir": _direction_word(vx - px, vy - py), "dist": dist})
    out["features"] = {tid: info for tid, (_, info) in nearest_feat.items()}
    return out


def _where(direction: str) -> str:
    return "at your feet" if direction == "here" else f"to the {direction}"


def build_tactical_advice(situation: dict[str, Any]) -> str:
    """Return one concise tactical tip grounded strictly in visible map info and vitals."""
    hostiles = situation.get("hostiles") or ()
    items = situation.get("items") or ()
    features = situation.get("features") or {}
    hp_pct = float(situation.get("hp_pct", 100.0))
    pp = int(situation.get("pp", 0))
    pp_max = int(situation.get("pp_max", 0))
    pp_pct = float(situation.get("pp_pct", 100.0))
    names = situation.get("names") or {}
    energy = names.get("pp", "Spirit")

    if hostiles:
        foe = hostiles[0]
        return f"Watch out—{foe['name']} still lurks {_where(foe['dir'])}."

    if hp_pct <= 35.0:
        if "stairs_up" in features:
            return (
                f"Your health is low—heal up or retreat to {names.get('stairs_up', 'the stairs')} "
                f"{features['stairs_up']['dir']}."
            )
        return "Your health is low—tend your wounds before pushing deeper."

    if pp_max > 0 and pp_pct <= 20.0:
        if items:
            it = items[0]
            it_label = f"{it['name']} ({it['stats']})" if it.get("stats") else it["name"]
            return (
                f"{energy} is low ({pp}/{pp_max} PP)—conserve your abilities, "
                f"and grab {it_label} {_where(it['dir'])}."
            )
        return f"{energy} is nearly spent ({pp}/{pp_max} PP)—recover before pushing deeper."

    if items:
        it = items[0]
        it_label = f"{it['name']} ({it['stats']})" if it.get("stats") else it["name"]
        extra = f" (+{len(items) - 1} more)" if len(items) > 1 else ""
        return f"Claim the {it_label}{extra} {_where(it['dir'])} before moving on."

    if "altar" in features:
        return (
            f"{names.get('altar', 'An altar')} stands {_where(features['altar']['dir'])}—"
            "worth a prayer if your piety allows."
        )

    if situation.get("pending_lvl_pts"):
        return "You have unspent level-up points—press @ before the next clash."

    if hp_pct >= 65.0 and "stairs_down" in features:
        down = f"{names['stairs_down']} leads" if "stairs_down" in names else "Stairs"
        verb = "down" if "stairs_down" in names else "descend"
        return f"{down} {verb} {_where(features['stairs_down']['dir'])} when you're ready."
    if hp_pct < 60.0 and "stairs_up" in features:
        up = f"{names['stairs_up']} leads" if "stairs_up" in names else "Stairs lead"
        return f"{up} back up {_where(features['stairs_up']['dir'])} if you need to regroup."
    if "lava" in features:
        hazard = names.get("lava", "lava")
        return f"Mind your footing—{hazard} glows {_where(features['lava']['dir'])}."
    return ""


def build_sensory_commentary(
    state: GameState,
    trigger_kind: str,
    *,
    actors: list[Any] | tuple[Any, ...] = (),
    level_name: str = "",
    level_kind: str = "",
    slain_name: str = "",
    situation: dict[str, Any] | None = None,
    senses: dict[str, Any] | None = None,
    is_new: Callable[[str], bool] = lambda text: True,
) -> str:
    """Build a short deterministic GM observation with sight, sound, smell, feelings, or tips.

    Descriptions for which ``is_new`` is false are left out. Returns an empty string if that
    leaves an ambient moment with nothing to say.
    """
    rng = state.rng.stream("narrator")
    lvl = state.current_level()
    lname = level_name or lvl.name
    lkind = level_kind or lvl.kind
    advice = build_tactical_advice(situation) if situation else ""
    themed = senses or {}
    place_senses = themed.get({"town": "town", "dungeon": "dungeon"}.get(lkind, "wild"))

    if trigger_kind == "victory":
        head = rng.choice(_VICTORY_LINES).format(name=slain_name or "your foe")
        return f"{head} {advice}".strip()

    if trigger_kind == "enemy_spotted" and actors:
        foe = actors[0]
        sound, smell, feeling = themed.get("foe") or _ENEMY_SENSES[_actor_sense_key(foe.tags)]
        extra = f" (+{len(actors) - 1} more)" if len(actors) > 1 else ""
        if not is_new(sound):
            return f"{foe.name}{extra} enters sight."
        return f"{foe.name}{extra} enters sight — {sound}, {smell}; {feeling}."

    if trigger_kind == "npc_spotted" and actors:
        npc = actors[0]
        sound, smell, feeling = themed.get("person") or rng.choice(_NPC_SENSES)
        if not is_new(sound):
            return f"{npc.name} appears nearby."
        return f"{npc.name} appears nearby — {sound}, {smell}; {feeling}."

    if trigger_kind == "low_hp":
        base = (
            "Your own pulse thuds deafeningly in your ears amid the copper tang of blood; "
            "every step begs for caution or shelter."
        )
        return f"{base} {advice}".strip()

    if trigger_kind == "level_enter":
        sound, smell, feeling = place_senses or _LEVEL_SENSES.get(
            lkind, _LEVEL_SENSES["overworld_chunk"]
        )
        if not is_new(sound):
            return f"Entering {lname}. {advice}".strip()
        return f"Entering {lname}: {sound}, {smell}; {feeling}."

    base = ""
    fresh = [t for t in ([place_senses] if place_senses else _AMBIENT_SENSES) if is_new(t[0])]
    if fresh:
        sound, smell, feeling = rng.choice(fresh)
        base = f"In {lname}, {sound}. {smell.capitalize()}, and {feeling}."
    # The way to a thing changes with every step, which does not make the tip a new one.
    # The same tip on another floor is about something else.
    if advice and not is_new(f"{lvl.id}: {_COMPASS_RE.split(advice)[0]}"):
        advice = ""
    return f"{base} {advice}".strip()


_FENCE_RE = re.compile(r"^```[a-zA-Z0-9_-]*\s*(.*?)\s*```$", re.DOTALL)
_TEXT_KEYS = ("commentary", "gm_commentary", "reply", "text", "narration", "message")


def clip_prose(text: str, limit: int) -> str:
    """Shorten ``text`` to ``limit`` characters at the end of a sentence, or else of a word."""
    text = text.strip()
    if len(text) <= limit:
        return text
    ends = [m.end() for m in re.finditer(r"[.!?](?=\s)", text[: limit + 1])]
    return text[: ends[-1]] if ends else text[: limit - 3].rsplit(" ", 1)[0] + "..."


def sanitize_ai_prose(raw: str, *, collapse_whitespace: bool = True) -> str:
    """Strip stray markdown code fences and unwrap accidentally nested JSON prose."""
    text = str(raw).strip()
    for _ in range(3):
        m = _FENCE_RE.match(text)
        if m is not None:
            text = m.group(1).strip()
            continue
        if text.startswith("{") and text.endswith("}"):
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                break
            if isinstance(parsed, dict):
                extracted: str | None = None
                for key in _TEXT_KEYS:
                    val = parsed.get(key)
                    if isinstance(val, str) and val.strip():
                        extracted = val.strip()
                        break
                if extracted is None:
                    for val in parsed.values():
                        if isinstance(val, str) and val.strip():
                            extracted = val.strip()
                            break
                if extracted is not None:
                    text = extracted
                    continue
        break
    if collapse_whitespace:
        text = " ".join(text.split())
    return text


_GM_BORDER_COLORS: dict[str, str] = {
    "frozen": "cyan",
    "drowned": "cyan",
    "clockwork": "yellow",
    "ashen": "red",
    "fungal": "magenta",
    "sky": "cyan",
    "dying_sun": "yellow",
    "feral": "green",
    "default": "cyan",
}

_BORDER_KEYWORDS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("frost", "ice", "snow", "frozen", "necrop", "rime", "bell", "ossuary", "cold"), "frozen"),
    (("drown", "water", "sea", "ocean", "tide", "salt", "spire", "flood"), "drowned"),
    (("clock", "gear", "brass", "iron", "machine", "theocracy", "debt", "steam"), "clockwork"),
    (("ash", "cinder", "fire", "ember", "volcan", "steppe", "flame", "burn"), "ashen"),
    (("fung", "spore", "mushroom", "mycel", "underdark", "cave"), "fungal"),
    (("sky", "cloud", "island", "archipel", "storm", "wind"), "sky"),
    (("sun", "sand", "desert", "amber", "dusk", "twilight", "dune", "dying"), "dying_sun"),
    (("feral", "forest", "beast", "wild", "blood", "hunt", "jungle"), "feral"),
)


def select_gm_border(theme_text: str) -> tuple[str, str, str]:
    """Return ``(color, top_rule_char, bottom_rule_char)`` tailored subtly to the world theme."""
    low = theme_text.strip().lower()
    for keywords, key in _BORDER_KEYWORDS:
        if any(kw in low for kw in keywords):
            return _GM_BORDER_COLORS[key], "-", "-"
    return _GM_BORDER_COLORS["default"], "-", "-"


def _build_top_border(
    width: int,
    left_label: str,
    right_label: str,
    *,
    tl: str,
    tr: str,
    horiz: str,
) -> str:
    """Build a crisp single-line top frame with left title and right action hint."""
    inner_w = max(2, width - 2)
    l_txt = f"{horiz} {left_label} "
    r_txt = f" {right_label} {horiz}"
    if len(l_txt) + len(r_txt) < inner_w:
        fill = horiz * (inner_w - len(l_txt) - len(r_txt))
        return f"{tl}{l_txt}{fill}{r_txt}{tr}"
    if len(l_txt) < inner_w:
        return f"{tl}{l_txt}{horiz * (inner_w - len(l_txt))}{tr}"
    return f"{tl}{horiz * inner_w}{tr}"


def render_commentary_strip(
    screen: Screen,
    state: GameState,
    *,
    top: int,
    left: int = 0,
    width: int | None = None,
    rows: int = 2,
    framed: bool = True,
    glyph_mode: str = "ascii",
) -> None:
    """Render the GM commentary box with a clean, lightweight, functional border."""
    max_w = max(16, width if width is not None else screen.width)
    text = sanitize_ai_prose(getattr(state, "gm_commentary", "") or "")
    told = state.gm_chat_history[-1] if state.gm_chat_history else {}
    color = "red" if told.get("alarm") and told.get("text") == text else "yellow"

    if framed and rows >= 4:
        wc = state.world_concept if isinstance(state.world_concept, dict) else {}
        aesthetic = wc.get("aesthetic", {}) if isinstance(wc.get("aesthetic"), dict) else {}
        theme_hint = " ".join(
            [
                str(state.world_name or ""),
                str(wc.get("name", "")),
                str(aesthetic.get("motif", "")),
                str(wc.get("premise", "")),
            ]
        )
        border_col = (
            "magenta"
            if getattr(state, "god_mode", False)
            else select_gm_border(theme_hint)[0]
        )
        if glyph_mode == "unicode":
            tl, tr, bl, br, horiz, vert = "┌", "┐", "└", "┘", "─", "│"
        else:
            tl, tr, bl, br, horiz, vert = ".", ".", "'", "'", "-", "|"

        right_hint = "[GOD] [/] chat" if getattr(state, "god_mode", False) else "[/] chat"
        top_line = _build_top_border(
            max_w,
            "Game Master",
            right_hint,
            tl=tl,
            tr=tr,
            horiz=horiz,
        )
        bot_line = f"{bl}{horiz * max(0, max_w - 2)}{br}"
        if 0 <= top < screen.height:
            screen.put(left, top, top_line[:max_w], border_col, dim=True)

        inner_rows = rows - 2
        inner_w = max(8, max_w - 4)
        lines = textwrap.wrap(text, width=inner_w)
        for i in range(inner_rows):
            ry = top + 1 + i
            if not (0 <= ry < screen.height):
                break
            screen.put(left, ry, vert, border_col, dim=True)
            screen.put(left + max_w - 1, ry, vert, border_col, dim=True)
            if i < len(lines):
                screen.put(left + 2, ry, lines[i][:inner_w], color)

        bot_y = top + rows - 1
        if 0 <= bot_y < screen.height:
            screen.put(left, bot_y, bot_line[:max_w], border_col, dim=True)
        return

    prefix = "GM: "
    lines = textwrap.wrap(text, width=max(10, max_w - len(prefix)))
    for i in range(max(1, rows)):
        if top + i >= screen.height or top + i < 0:
            break
        if i < len(lines):
            if i == 0:
                screen.put(left, top + i, prefix, color, bold=True)
                screen.put(
                    left + len(prefix),
                    top + i,
                    lines[i][: max(0, max_w - len(prefix))],
                    color,
                )
            else:
                pad = " " * len(prefix)
                screen.put(left, top + i, f"{pad}{lines[i]}"[:max_w], color)


class GMNarrator:
    """Tracks visible actors and triggers short GM sensory commentary on events/cadence."""

    def __init__(self) -> None:
        self.seen_actors: dict[str, set[int]] = {}
        self.last_level_id: str = ""
        self.last_comment_turn: int = -999
        self.last_ai_turn: int = -999
        self.last_low_hp_turn: int = -999
        self.last_kills: int | None = None
        self.subject_ids: list[int] = []
        self._seq = 0
        self._lock = threading.Lock()
        self._ai_busy = False
        # An AI line for a moment that had no text of its own, until the game thread takes it.
        self._late: tuple[int, str] | None = None

    @staticmethod
    def _is_new(state: GameState, text: str) -> bool:
        """Return whether ``text`` was never told in this run, and remember it as told."""
        key = text.lower()
        told = state.player().state.setdefault("gm_told", [])
        # Runs saved by older versions have only the chat to tell.
        if key in told or any(
            m.get("kind") == "narrator" and key in str(m.get("text", "")).lower()
            for m in state.gm_chat_history
        ):
            return False
        told.append(key)
        return True

    def _take_late(self, state: GameState, stream_to_chat: bool) -> str | None:
        """Show an AI line that arrived for a moment without text, unless something happened."""
        with self._lock:
            late, self._late = self._late, None
        if late is None or late[0] != self._seq:
            return None
        self.last_comment_turn = state.turn
        state.gm_commentary = late[1]
        gm_says(state, late[1])
        if stream_to_chat:
            self._push_chat_commentary(state, late[1])
        return late[1]

    def _clear(self, state: GameState) -> None:
        """Drop stale commentary and invalidate any in-flight AI upgrade."""
        self._seq += 1
        self.subject_ids = []
        state.gm_commentary = ""

    def _push_chat_commentary(
        self, state: GameState, text: str, npc: int | None = None, *, alarm: bool = False
    ) -> dict[str, Any] | None:
        """Append a live narrator entry to GM chat history without creating a circular import."""
        from udom.gm.chat import _append_chat

        before_len = len(state.gm_chat_history)
        before_last = state.gm_chat_history[-1] if state.gm_chat_history else None
        _append_chat(state, "gm", text, kind="narrator", npc=npc)
        if not state.gm_chat_history:
            return None
        after_last = state.gm_chat_history[-1]
        if len(state.gm_chat_history) == before_len and after_last is before_last:
            return None
        if alarm:
            after_last["alarm"] = True
        return after_last

    def seed_commentary_to_chat(self, state: GameState) -> None:
        """Copy the current commentary into the chat unless it stands there."""
        text = sanitize_ai_prose(getattr(state, "gm_commentary", "") or "")
        if not text:
            return
        told = (m for m in reversed(state.gm_chat_history) if m.get("kind") == "narrator")
        if next(told, {}).get("text") == text:
            return
        self._push_chat_commentary(state, text)

    def _subject_gone(self, state: GameState) -> bool:
        """True if every actor the commentary was about is dead or out of sight."""
        if not self.subject_ids:
            return False
        lvl = state.current_level()
        for eid in self.subject_ids:
            actor = state.entities.get(eid)
            if (
                actor is not None
                and actor.pos is not None
                and actor.pos[0] == lvl.id
                and (actor.pos[1], actor.pos[2]) in lvl.visible
            ):
                return False
        return True

    def _spawn_ai_upgrade(
        self,
        state: GameState,
        trigger_desc: str,
        provider: AIProvider,
        budget: BudgetManager | None,
        model: str,
        *,
        situation: dict[str, Any] | None = None,
        chat_entry: dict[str, Any] | None = None,
        rules_def: dict[str, Any] | None = None,
        ending: str = "",
        aloud: str = "",
    ) -> None:
        """Let the AI write a better line. ``ending`` is advice that must stay as it is.

        The better line is read instead of ``aloud``. Without ``aloud``, neither is read.
        """
        with self._lock:
            if self._ai_busy:
                gm_says(state, aloud)
                return
            self._ai_busy = True
        self.last_ai_turn = state.turn
        seq = self._seq
        wordless = not state.gm_commentary

        lvl = state.current_level()
        tone = str(state.world_concept.get("tone", "grim"))
        ctx_compact: dict[str, Any] = {
            "level": lvl.name,
            "kind": lvl.kind,
            "danger": lvl.danger,
            "turn": state.turn,
            "recent": recent_events(state),
        }
        weapon = state.entities.get(state.player().equipment.get("main_hand", -1))
        if weapon is not None:
            ctx_compact["wielded"] = weapon.name
        said = [m["text"][:160] for m in state.gm_chat_history if m.get("kind") == "narrator"]
        if said:
            ctx_compact["already_said"] = said[-4:]
        if situation is not None:
            ctx_compact["hp"] = f"{situation['hp']}/{situation['hp_max']}"
            if situation["pp_max"] > 0:
                ctx_compact["pp"] = f"{situation['pp']}/{situation['pp_max']}"
            if situation["hostiles"]:
                ctx_compact["visible_hostiles"] = situation["hostiles"][:3]
            if situation["items"]:
                ctx_compact["visible_items"] = situation["items"][:3]
            if situation["features"]:
                names = situation.get("names", {})
                ctx_compact["visible_features"] = {
                    names.get(tid, tid): info for tid, info in situation["features"].items()
                }
            if situation["pending_lvl_pts"]:
                ctx_compact["pending_lvl_pts"] = True
            hint = build_tactical_advice(situation)
            if hint:
                ctx_compact["advice_hint"] = hint
        prompt = render_prompt(
            "gm_commentary",
            world_name=state.world_name,
            tone=tone,
            trigger=trigger_desc,
            context=json.dumps(ctx_compact, sort_keys=True),
        )
        req = AIRequest(
            role="flavor",
            kind="gm_commentary",
            schema_id="gm_commentary",
            prompt=prompt,
            model=model,
            max_latency_s=15.0,
        )

        def _worker() -> None:
            heard = aloud
            try:
                resp = _call_provider(provider, req)
                if budget is not None:
                    budget.record("flavor", resp.usage)
                    state.budget = budget.to_dict()
                if resp.error is None and isinstance(resp.data, dict):
                    line = sanitize_ai_prose(str(resp.data.get("commentary", "")))
                    if line:
                        line = annotate_item_mentions(line, state, rules_def)
                    if line:
                        trimmed = f"{clip_prose(line, 400)} {ending}".strip()
                        heard = trimmed if aloud else ""
                        # The entry keeps its place in the chat, so it may be replaced late.
                        if chat_entry is not None:
                            chat_entry["text"] = trimmed
                        if wordless:
                            with self._lock:
                                self._late = (seq, trimmed)
                        elif seq == self._seq:
                            state.gm_commentary = trimmed
            except Exception:
                pass
            finally:
                with self._lock:
                    self._ai_busy = False
                if seq == self._seq:  # Otherwise, something else has happened since.
                    gm_says(state, heard)

        threading.Thread(target=_worker, name="udom-narrator", daemon=True).start()

    def observe(
        self,
        state: GameState,
        rules: RulesInterface,
        *,
        provider: AIProvider | None = None,
        budget: BudgetManager | None = None,
        model: str = "gemini-4-hydrogen-low",
        stream_to_chat: bool = False,
        ai_enabled: bool = True,
    ) -> str | None:
        """Inspect current FOV/state and update ``state.gm_commentary`` if triggered."""
        lvl = state.current_level()
        player = state.player()
        seen = self.seen_actors.setdefault(lvl.id, set())

        new_enemies: list[Any] = []
        new_npcs: list[Any] = []
        for actor in state.entities.actors_on(lvl.id):
            if actor.id == player.id or actor.pos is None:
                continue
            if (actor.pos[1], actor.pos[2]) not in lvl.visible:
                continue
            if actor.id in seen:
                continue
            seen.add(actor.id)
            if actor.faction == "peaceful" or "npc" in actor.tags:
                new_npcs.append(actor)
            else:
                new_enemies.append(actor)

        rdef = rules.define()
        life_stat = str(rdef.get("life_stat", "hp"))
        hp = float(player.stats.get(life_stat, 1.0))
        hp_max = max(1.0, float(player.stats.get(f"{life_stat}_max", hp)))
        cur_kills = int(player.state.get("kills", 0) or 0)
        if self.last_kills is None:
            self.last_kills = cur_kills
        just_killed = cur_kills > self.last_kills
        self.last_kills = cur_kills
        situation = scan_visible_situation(state, rdef)

        trigger_kind: str | None = None
        trigger_desc = ""
        remark = need_remark(state, rdef, alarms_only=True)
        slain_name = ""
        slain_id: int | None = None
        actors: list[Any] = []
        if remark is not None:
            trigger_kind = "alarm"
        elif new_enemies:
            trigger_kind = "enemy_spotted"
            actors = new_enemies
            trigger_desc = f"Hostile spotted: {new_enemies[0].name}"
        elif just_killed:
            trigger_kind = "victory"
            slain_name, slain_id = next(iter(latest_slain(state)), ("your foe", None))
            trigger_desc = f"Victory: defeated {slain_name}"
        elif new_npcs:
            trigger_kind = "npc_spotted"
            actors = new_npcs
            trigger_desc = f"NPC spotted: {new_npcs[0].name}"
        elif lvl.id != self.last_level_id:
            trigger_kind = "level_enter"
            trigger_desc = f"Entered {lvl.name} ({lvl.kind})"
        elif hp <= hp_max * 0.3 and (state.turn - self.last_low_hp_turn) >= LOW_HP_COOLDOWN_TURNS:
            trigger_kind = "low_hp"
            self.last_low_hp_turn = state.turn
            trigger_desc = f"Badly wounded ({int(hp)}/{int(hp_max)} HP)"
        elif (remark := need_remark(state, rdef)) is not None:
            trigger_kind = "need_joke" if remark.tier == 1 else "need"
            trigger_desc = (
                f"The hero begins to feel a need: {remark.need} is getting low. Tease the hero "
                "about it in ONE humorous sentence, 120 characters at most. Give no advice, "
                "the game adds it."
            )
        elif (state.turn - self.last_comment_turn) >= PERIODIC_INTERVAL_TURNS:
            trigger_kind = "periodic"
            trigger_desc = f"Ambient moment in {lvl.name}"

        self.last_level_id = lvl.id
        if trigger_kind is None or trigger_kind == "periodic":
            late = self._take_late(state, stream_to_chat)
            if late is not None:
                return late
        if trigger_kind is None:
            # Retire outdated commentary: subject slain/out of sight, or simply too old.
            if state.gm_commentary and (
                self._subject_gone(state)
                or (state.turn - self.last_comment_turn) >= COMMENT_TTL_TURNS
            ):
                self._clear(state)
            return None

        self.last_comment_turn = state.turn
        text = remark.text if remark is not None else build_sensory_commentary(
            state,
            trigger_kind,
            actors=actors,
            level_name=lvl.name,
            level_kind=lvl.kind,
            slain_name=slain_name,
            situation=situation,
            senses=rdef.get("places", {}).get("senses"),
            is_new=lambda told: self._is_new(state, told),
        )
        # A moment without text must not outdate an AI line that is still being written.
        if text:
            self._seq += 1
        self.subject_ids = [a.id for a in actors]
        state.gm_commentary = text
        about = actors[0].id if actors else slain_id
        # Hints about loot and ways are for the eyes.
        tip = build_tactical_advice(situation) if remark is None else ""
        aloud = text.removesuffix(tip).strip() if tip else text
        chat_entry = (
            self._push_chat_commentary(state, text, about, alarm=trigger_kind == "alarm")
            if text and stream_to_chat
            else None
        )

        ai_cooldown = VICTORY_AI_COOLDOWN_TURNS if trigger_kind == "victory" else AI_COOLDOWN_TURNS
        can_ai = (
            ai_enabled
            and trigger_kind in _AI_WORTHY_TRIGGERS
            and provider is not None
            and not state.offline_mode
            and (budget is None or budget.can_spend("flavor"))
            and (state.turn - self.last_ai_turn) >= ai_cooldown
        )
        if can_ai and provider is not None:
            self._spawn_ai_upgrade(
                state,
                trigger_desc,
                provider,
                budget,
                model,
                situation=situation,
                chat_entry=chat_entry,
                rules_def=rdef,
                ending=remark.advice if remark is not None else "",
                aloud=aloud,
            )
        else:
            gm_says(state, aloud)
        return text or None
