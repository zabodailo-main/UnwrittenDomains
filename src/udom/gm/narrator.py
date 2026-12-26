"""Event-driven and periodic GM sensory narrator (sight, sound, smell, feelings)."""

from __future__ import annotations

import json
import re
import textwrap
import threading
from typing import TYPE_CHECKING, Any

from udom.ai.budget import BudgetManager
from udom.ai.prompts import render_prompt
from udom.ai.provider import AIProvider, AIRequest
from udom.gm.adjudicator import _call_provider
from udom.rules.client import RulesInterface
from udom.ui.screen import Screen

if TYPE_CHECKING:
    from udom.engine.game import GameState

PERIODIC_INTERVAL_TURNS = 10
LOW_HP_COOLDOWN_TURNS = 6
AI_COOLDOWN_TURNS = 6
COMMENT_TTL_TURNS = 6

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


def build_sensory_commentary(
    state: GameState,
    trigger_kind: str,
    *,
    actors: list[Any] | tuple[Any, ...] = (),
    level_name: str = "",
    level_kind: str = "",
) -> str:
    """Build a short deterministic GM observation including sound, smell, and feelings."""
    rng = state.rng.stream("narrator")
    lvl = state.current_level()
    lname = level_name or lvl.name
    lkind = level_kind or lvl.kind

    if trigger_kind == "enemy_spotted" and actors:
        foe = actors[0]
        sound, smell, feeling = _ENEMY_SENSES[_actor_sense_key(foe.tags)]
        extra = f" (+{len(actors) - 1} more)" if len(actors) > 1 else ""
        return f"{foe.name}{extra} enters sight — {sound}, {smell}; {feeling}."

    if trigger_kind == "npc_spotted" and actors:
        npc = actors[0]
        sound, smell, feeling = rng.choice(_NPC_SENSES)
        return f"{npc.name} appears nearby — {sound}, {smell}; {feeling}."

    if trigger_kind == "low_hp":
        return (
            "Your own pulse thuds deafeningly in your ears amid the copper tang of blood; "
            "every step begs for caution or shelter."
        )

    if trigger_kind == "level_enter":
        sound, smell, feeling = _LEVEL_SENSES.get(lkind, _LEVEL_SENSES["overworld_chunk"])
        return f"Entering {lname}: {sound}, {smell}; {feeling}."

    sound, smell, feeling = rng.choice(_AMBIENT_SENSES)
    return f"In {lname}, {sound}. {smell.capitalize()}, and {feeling}."


_FENCE_RE = re.compile(r"^```[a-zA-Z0-9_-]*\s*(.*?)\s*```$", re.DOTALL)
_TEXT_KEYS = ("commentary", "gm_commentary", "reply", "text", "narration", "message")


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
    if not text:
        text = "Quiet settles around you as the world waits for your next step."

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
                screen.put(left + 2, ry, lines[i][:inner_w], "yellow")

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
                screen.put(left, top + i, prefix, "yellow", bold=True)
                screen.put(
                    left + len(prefix),
                    top + i,
                    lines[i][: max(0, max_w - len(prefix))],
                    "yellow",
                )
            else:
                pad = " " * len(prefix)
                screen.put(left, top + i, f"{pad}{lines[i]}"[:max_w], "yellow")


class GMNarrator:
    """Tracks visible actors and triggers short GM sensory commentary on events/cadence."""

    def __init__(self) -> None:
        self.seen_actors: dict[str, set[int]] = {}
        self.last_level_id: str = ""
        self.last_comment_turn: int = -999
        self.last_ai_turn: int = -999
        self.last_low_hp_turn: int = -999
        self.subject_ids: list[int] = []
        self._seq = 0
        self._lock = threading.Lock()
        self._ai_busy = False

    def _clear(self, state: GameState) -> None:
        """Drop stale commentary and invalidate any in-flight AI upgrade."""
        self._seq += 1
        self.subject_ids = []
        state.gm_commentary = ""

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
    ) -> None:
        with self._lock:
            if self._ai_busy:
                return
            self._ai_busy = True
        self.last_ai_turn = state.turn
        seq = self._seq

        lvl = state.current_level()
        tone = str(state.world_concept.get("tone", "grim"))
        ctx_compact = {
            "level": lvl.name,
            "kind": lvl.kind,
            "danger": lvl.danger,
            "turn": state.turn,
            "recent": state.messages[-1].text if state.messages else "",
        }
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
            try:
                resp = _call_provider(provider, req)
                if budget is not None:
                    budget.record("flavor", resp.usage)
                    state.budget = budget.to_dict()
                if resp.error is None and isinstance(resp.data, dict):
                    line = sanitize_ai_prose(str(resp.data.get("commentary", "")))
                    if line and seq == self._seq:
                        state.gm_commentary = line[:200]
            except Exception:
                pass
            finally:
                with self._lock:
                    self._ai_busy = False

        threading.Thread(target=_worker, name="udom-narrator", daemon=True).start()

    def observe(
        self,
        state: GameState,
        rules: RulesInterface,
        *,
        provider: AIProvider | None = None,
        budget: BudgetManager | None = None,
        model: str = "gemini-4-hydrogen-low",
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

        trigger_kind: str | None = None
        trigger_desc = ""
        actors: list[Any] = []
        if new_enemies:
            trigger_kind = "enemy_spotted"
            actors = new_enemies
            trigger_desc = f"Hostile spotted: {new_enemies[0].name}"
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
        elif (state.turn - self.last_comment_turn) >= PERIODIC_INTERVAL_TURNS:
            trigger_kind = "periodic"
            trigger_desc = f"Ambient moment in {lvl.name}"

        self.last_level_id = lvl.id
        if trigger_kind is None:
            # Retire outdated commentary: subject slain/out of sight, or simply too old.
            if state.gm_commentary and (
                self._subject_gone(state)
                or (state.turn - self.last_comment_turn) >= COMMENT_TTL_TURNS
            ):
                self._clear(state)
            return None

        self.last_comment_turn = state.turn
        self._seq += 1
        self.subject_ids = [a.id for a in actors]
        text = build_sensory_commentary(
            state,
            trigger_kind,
            actors=actors,
            level_name=lvl.name,
            level_kind=lvl.kind,
        )
        state.gm_commentary = text

        can_ai = (
            provider is not None
            and not state.offline_mode
            and (budget is None or budget.can_spend("flavor"))
            and (state.turn - self.last_ai_turn) >= AI_COOLDOWN_TURNS
        )
        if can_ai and provider is not None:
            self._spawn_ai_upgrade(state, trigger_desc, provider, budget, model)
        return text
