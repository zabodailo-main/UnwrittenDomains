"""Main game loop, GameState container, character creation, and UI turn driver."""

from __future__ import annotations

import time
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from udom.ai.agy_info import AgyStatusCache
from udom.ai.language import set_content_language
from udom.config import (
    DEFAULT_FOV_RADIUS,
    OVERWORLD_CHUNK_HEIGHT,
    OVERWORLD_CHUNK_WIDTH,
    ROLE_DEFAULTS,
    SOUND_DEFAULTS,
    load_settings,
    save_settings,
    save_sound,
)
from udom.engine import feats
from udom.engine.actions import (
    ascend_or_leave,
    descend_or_enter,
    drop,
    enemies_to_shoot,
    equip,
    explain_problem,
    kick_lock,
    move_or_bump,
    pickup,
    ranged_in_hand,
    shot_problem,
    swap_weapon,
    terrain_map,
    throw_or_shoot,
    tick_actor_turn,
    unequip,
    use_ability,
    use_item,
    wait,
)
from udom.engine.cues import cue
from udom.engine.entities import Entity, EntityStore
from udom.engine.fov import compute_fov
from udom.engine.interact import Interaction, interactions
from udom.engine.items import (
    ammo_type_label,
    can_shoot_now,
    food_value,
    held_weapon,
    is_ammo_item,
    is_launcher,
    is_lockpick,
    item_ammo_type,
    item_slot,
    mend_launchers,
    migrate_ranged_slots,
    total_matching_ammo,
    weapon_to_swap_to,
    wear_kit_item,
)
from udom.engine.level import (
    Overworld,
    ensure_overworld_chunk,
    handle_overworld_edge,
    provide_location_level,
)
from udom.engine.loot import is_container
from udom.engine.luck import all_tricks, settle_luck
from udom.engine.monster_ai import run_monster_turn
from udom.engine.needs import drink, drink_label, sleep, tick_needs
from udom.engine.pinnacles import settle_pinnacles, shuffle_pinnacles
from udom.engine.priests import ensure_priests, is_priest
from udom.engine.recognition import learn_kinds
from udom.engine.rng import RngManager, derive_seed
from udom.engine.scheduler import ACTION_COST, grant_energy, next_ready, spend_energy
from udom.engine.skills import (
    ability_cost,
    drop_invented_skills,
    init_character_skills,
    pending_points,
    refund_old_skills,
    settle_literacy,
    skill_ranks,
)
from udom.engine.trade import ensure_merchants, greet, merchant_at
from udom.engine.universe import count_objects, save_universe, why_nothing_new
from udom.engine.wilds import roam, settle_chunk
from udom.gen.fallback._common import spawn_entity_from_template
from udom.gen.level_growth import UniverseGrowth
from udom.gm.adjudicator import GMRateLimiter, adjudicate_action
from udom.gm.autopilot import (
    Autopilot,
    Order,
    approach_order,
    first_step,
    log_words,
    loot_order,
    order_for_item,
    quest_order,
    spree_order,
    visit_order,
    walk_order,
)
from udom.gm.chat import compact_gm_session
from udom.gm.chat_subjects import message_subject
from udom.gm.dialogue import (
    DialogueResponse,
    Line,
    greeting,
    run_dialogue_turn,
    tell_chat,
)
from udom.gm.illustrator import Illustrator, hero_subject
from udom.gm.narrator import GMNarrator
from udom.gm.quests import choose, current_quest, give_up, goal, open_quests, stock_hunts
from udom.gm.quests import settle as settle_quests
from udom.gm.tricks import TrickMaker
from udom.gm.weapon_hands import WeaponHands, stored_hands
from udom.gods.codex import Codex
from udom.gods.pantheon import (
    altar_god_for_pos,
    convert_altar,
    desecrate_altar,
    is_altar_shattered,
    swear_patron,
)
from udom.gods.piety import PietyTracker
from udom.gods.religion import sync_player_divine_state
from udom.legacy.legends import load_legends
from udom.rules.api import Rng as ApiRng
from udom.rules.api import chebyshev
from udom.rules.client import STOCK_DIR, RulesInterface, load_rules, snapshot_entity
from udom.rules.content import stat_name
from udom.rules.gifts import gift, sync_gifts
from udom.sound.ai import SoundAI
from udom.sound.board import SoundBoard
from udom.sound.composer import Composer, delete_piece
from udom.sound.desk import MusicDesk
from udom.sound.music import styles
from udom.sound.scenery import Scenery
from udom.sound.shelf import MOST_STRIKES
from udom.sound.voices import CreatureVoices
from udom.story.chronicle import append_event
from udom.story.epilogue import Epilogue
from udom.ui.art import ART_FRAME_MS, art_pending, art_wait, is_moving, poll_key_or_art
from udom.ui.cursor_glitter import CursorGlitterGenerator, fallback_cursor_glitter
from udom.ui.deco import (
    deco_tick_ms,
    get_active_deco,
    is_visual_deco,
    resolve_world_deco,
    set_active_deco,
)
from udom.ui.health_glow import GLOW
from udom.ui.keymap import MOVE_DELTAS, ROW_LETTERS, Keymap, letter_row, menu_key, row_letter
from udom.ui.mouse import CHAT_CLICK, HOVER, clicked_tile, hovered_tile
from udom.ui.screen import Screen
from udom.ui.themes import DEFAULT_THEME
from udom.ui.tint import apply_tint
from udom.ui.views.altar import run_altar_menu, run_altar_prompt, run_altar_wait
from udom.ui.views.chronicle import render_chronicle
from udom.ui.views.codex import render_codex
from udom.ui.views.console import (
    has_active_damage_alert,
    health_color,
)
from udom.ui.views.death import render_death
from udom.ui.views.dialogue import Portraits, run_dialogue
from udom.ui.views.frame import render_fairy_frame, wait_animated_key
from udom.ui.views.genesis import prompt_line
from udom.ui.views.gm_chat import (
    ChatScroll,
    chat_shows_pictures,
    compute_chat_layout,
    has_moving_art,
    render_gm_chat,
    render_page_chat,
    run_gm_chat,
)
from udom.ui.views.inventory import (
    WATER_ROW,
    ItemPage,
    ItemPane,
    flash_item,
    pack_ids,
    pick_item,
    run_item_detail,
)
from udom.ui.views.legends import render_legends
from udom.ui.views.levelup import run_character_sheet, run_levelup_picker
from udom.ui.views.log import render_message_history
from udom.ui.views.look import format_look_header, look_card, look_subject, look_targets
from udom.ui.views.menu import pick_option
from udom.ui.views.needs import render_sleep
from udom.ui.views.quest_log import render_quest_log
from udom.ui.views.quit import ask_to_leave, confirm_quit
from udom.ui.views.radial import run_radial_menu
from udom.ui.views.settings import run_settings_view
from udom.ui.views.sound import SoundMenu, choice_note, run_sound_view
from udom.ui.views.status import (
    format_hint_bar,
)
from udom.ui.views.trade import run_trade
from udom.ui.views.win import WIN_TICK_MS, render_win

# Autopilot pace: a walk to a known place lasts about three seconds.
_KIT_LOCKPICKS = 3
_WALK_TOTAL_MS = 3000
_WALK_MIN_MS = 100
_WALK_MAX_MS = 400
_EXPLORE_MS = 120
CARD_DELAY_S = 0.5  # How long the mouse rests on something before the chat shows it.
_EXPLORE_FAST_MS = 60
_EXPLORE_SLOW_STEPS = 30

MAX_LOG = 500  # Messages that a game keeps.


@dataclass
class GameMessage:
    """A single message in the game log."""

    turn: int
    text: str
    importance: str = "normal"
    tag: str = ""
    # What it is about: a creature, or an item if ``npc`` is ``None``.
    npc: int | None = None
    about: str = ""
    seq: int = 0  # The order among messages and chat entries.

    @property
    def is_story(self) -> bool:
        """Whether it tells what happened, unlike fight math and notes about new content."""
        return self.importance not in ("math", "content")

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "turn": self.turn,
            "text": self.text,
            "importance": self.importance,
        }
        if self.tag:
            out["tag"] = self.tag
        if self.about:
            out["about"] = self.about
        if self.npc is not None:
            out["npc"] = self.npc
        if self.seq:
            out["seq"] = self.seq
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> GameMessage:
        return cls(
            turn=int(data["turn"]),
            text=str(data["text"]),
            importance=str(data.get("importance", "normal")),
            tag=str(data.get("tag", "")),
            npc=data.get("npc"),
            about=str(data.get("about", "")),
            seq=int(data.get("seq", 0)),
        )


@dataclass
class GameState:
    """Complete serializable state of a single Unwritten Domains run."""

    run_id: str
    seed: int
    turn: int = 0
    player_id: int = 1
    current_level_id: str = ""
    entities: EntityStore = field(default_factory=EntityStore)
    levels: dict[str, Any] = field(default_factory=dict)
    overworld: Any = None
    rng: RngManager = field(default_factory=lambda: RngManager(0))
    messages: list[GameMessage] = field(default_factory=list)
    chronicle: list[dict[str, Any]] = field(default_factory=list)
    piety: dict[str, int] = field(default_factory=dict)
    patron_god_id: str | None = None
    altar_overrides: dict[str, str] = field(default_factory=dict)
    alive: bool = True
    won: bool = False  # The run is over, so ``alive`` is False, but the hero lives.
    cause_of_death: str = ""
    rules_version: int = 0
    world_name: str = "The Old Law"
    player_race: str = ""
    player_class: str = ""
    unread_messages: list[str] = field(default_factory=list)
    next_dungeon_id: int = 1
    next_town_id: int = 1
    near_death_warned: bool = False
    past_limit: bool = False  # The player lets this game add to a world that is full.
    budget: dict[str, Any] = field(default_factory=dict)
    offline_mode: bool = True
    world_concept: dict[str, Any] = field(default_factory=dict)
    pantheon: list[dict[str, Any]] = field(default_factory=list)
    story_threads: list[dict[str, Any]] = field(default_factory=list)
    quests: list[dict[str, Any]] = field(default_factory=list)
    backstory: str = ""
    codex_history: list[dict[str, Any]] = field(default_factory=list)
    rules_dir: str | None = None
    god_mode: bool = False
    gm_conversation_id: str | None = None
    gm_chat_history: list[dict[str, Any]] = field(default_factory=list)
    gm_lore: list[dict[str, str]] = field(default_factory=list)
    gm_last_usage: dict[str, int] = field(default_factory=dict)
    gm_commentary: str = ""
    # Not saved: the turn when the hero last picked up an item of that name.
    picked_up: dict[str, int] = field(default_factory=dict)
    # Not saved: the first message that was new when the log was last drawn.
    fresh_seq: int = 0

    def add_message(self, text: str, importance: str = "normal", *, tag: str = "") -> None:
        """Append a message to the log and, if it belongs to the story, the unread queue."""
        cleaned = text.strip()
        if not cleaned:
            return
        npc, about = None, ""
        if importance != "content":
            npc, about = message_subject(self, cleaned, math=importance == "math")
        message = GameMessage(self.turn, cleaned, importance, tag, npc, about, self.next_seq())
        self.messages.append(message)
        if message.is_story:
            self.unread_messages.append(cleaned)
        if len(self.messages) > MAX_LOG:
            self.messages = self.messages[-MAX_LOG:]

    def next_seq(self) -> int:
        """Return the place of the next message or chat entry among all of them."""
        told = self.messages[-1].seq if self.messages else 0
        said = int(self.gm_chat_history[-1].get("seq", 0)) if self.gm_chat_history else 0
        return max(told, said) + 1

    def story_messages(self) -> list[GameMessage]:
        """Return the log without the fight math and the notes about new content."""
        return [m for m in self.messages if m.is_story]

    def player(self) -> Any:
        """Return the player entity."""
        return self.entities.require(self.player_id)

    def current_level(self) -> Any:
        """Return the active level."""
        return self.levels[self.current_level_id]


def _jobs(npc: Entity) -> tuple[str, ...]:
    """Return the words that find a library picture for a merchant or priest."""
    if is_priest(npc):
        return ("Priest", "Cleric")
    return ("Merchant", "Trader") if "merchant" in npc.tags else ()


def _exit_way(level: Any, loc_kind: str) -> str:
    """Tell which way the first town or dungeon lies from the crossroads."""
    from udom.gm.autopilot import _DIRECTION_NAMES, bearing

    ex = next(ex for ex in level.exits if ex.get("loc_kind") == loc_kind)
    x, y = level.crossroads
    way = _DIRECTION_NAMES[bearing(ex["pos"][0] - x, ex["pos"][1] - y)]
    return f"{ex['name']} lies {way}"


DEFAULT_HERO_NAME = "Wanderer"
_NAME_MAX = 20


def new_game(
    rules: RulesInterface,
    *,
    seed: int = 1,
    race_id: str = "human",
    class_id: str = "fighter",
    player_name: str = DEFAULT_HERO_NAME,
    run_id: str | None = None,
    world_concept: dict[str, Any] | None = None,
    pantheon: list[dict[str, Any]] | None = None,
    backstory_data: dict[str, Any] | None = None,
    offline_mode: bool = True,
    budget: dict[str, Any] | None = None,
    rules_dir: str | None = None,
) -> GameState:
    """Create a fresh run starting on overworld chunk ``(0, 0)``."""
    rdef = rules.define()
    rid = run_id or f"run_{seed}"
    rng_mgr = RngManager(seed)
    store = EntityStore()
    ch = rules.create_character(race_id, class_id, ApiRng(derive_seed(seed, "char")))
    wc = drop_invented_skills(dict(world_concept or {}))
    wname = str(wc.get("name") or "The Old Law")
    if world_concept is None and "cursor_glitter" not in wc:
        aes = wc.get("aesthetic") if isinstance(wc.get("aesthetic"), dict) else {}
        wc["cursor_glitter"] = fallback_cursor_glitter(
            seed,
            world_name=wname,
            motif=str(aes.get("motif", "")),
            palette=list(aes.get("palette", ())),
            tech_era=str(wc.get("tech_era") or rdef.get("tech_era") or ""),
        )
    bs = dict(backstory_data or {})
    threads: list[dict[str, Any]] = []
    for idx, ts in enumerate(bs.get("thread_seeds", ())):
        threads.append(
            {
                "id": str(ts.get("id", f"seed_{idx + 1}")),
                "title": str(ts.get("title", "Unwritten Thread")),
                "status": "seeded",
                "tension": 0.25,
                "involved": [],
                "hooks": [str(ts.get("hook", ""))],
                "last_touched_turn": 0,
            }
        )
    state = GameState(
        run_id=rid,
        seed=seed,
        entities=store,
        overworld=Overworld(chunk_size=(OVERWORLD_CHUNK_WIDTH, OVERWORLD_CHUNK_HEIGHT)),
        rng=rng_mgr,
        player_race=race_id,
        player_class=class_id,
        world_name=wname,
        world_concept=wc,
        pantheon=list(pantheon or ()),
        story_threads=threads,
        backstory=str(bs.get("backstory", "")),
        offline_mode=offline_mode,
        budget=dict(budget or {}),
        rules_dir=rules_dir,
    )
    if rdef.get("themed"):
        # Display only: the hero's own state keeps the ids that rules use.
        for attr, key, pid in (
            ("player_race", "races", race_id),
            ("player_class", "classes", class_id),
        ):
            entry = next((e for e in rdef[key] if e["id"] == pid), {})
            setattr(state, attr, str(entry.get("name", pid)))
    chunk = ensure_overworld_chunk(state, 0, 0, rdef)
    state.current_level_id = chunk.id
    start_x, start_y = chunk.crossroads
    hero = store.create(
        "actor",
        player_name,
        "@",
        "white",
        pos=(chunk.id, start_x, start_y),
        tags={"player"},
        stats={k: float(v) for k, v in ch["stats"].items()},
        state={**ch.get("state", {}), "abilities": list(ch.get("abilities", ()))},
        faction="player",
    )
    init_character_skills(hero)
    settle_literacy(hero, rdef)
    state.player_id = hero.id
    items_by_id = {t["id"]: t for t in rdef.get("item_templates", ())}
    for tid in ch.get("inventory", ()):
        tpl = items_by_id.get(tid)
        if tpl is None:
            continue
        item = store.create(
            "item",
            str(tpl["name"]),
            str(tpl.get("glyph", "?")),
            str(tpl.get("color", "white")),
            pos=None,
            template_id=tid,
            tags=set(tpl.get("tags", ())),
            stats={k: float(v) for k, v in tpl.get("stats", {}).items()},
            state=dict(tpl.get("state", {})),
            qty=(
                max(12, int(tpl.get("stats", {}).get("bundle", 12) or 12) * 2)
                if is_ammo_item(tpl, rdef)
                else _KIT_LOCKPICKS
                if is_lockpick(tpl)
                else 1
            ),
        )
        hero.inventory.append(item.id)
        wear_kit_item(hero, item, store, rdef)

    spare = weapon_to_swap_to(hero, store, rdef) if held_weapon(hero, store) else None
    if spare is not None:  # The second weapon of the kit is there to be changed to.
        slot = str(item_slot(spare, rdef))
        hero.state.setdefault("weapon_sets", {})[slot] = {slot: spare.id}

    ration = items_by_id.get("ration")
    if ration is not None and not any(food_value(store.require(i)) for i in hero.inventory):
        item = spawn_entity_from_template(store, "item", ration, chunk.id, start_x, start_y)
        item.pos = None
        hero.inventory.append(item.id)
    learn_kinds(state, [store.require(i).template_id for i in hero.inventory])
    sync_gifts(state, rules.laws_metadata(), rdef)
    update_fov(state, rdef)
    state.add_message(
        f"Welcome to {wname}, {player_name}. "
        f"{_exit_way(chunk, 'town')}, {_exit_way(chunk, 'dungeon')}."
    )
    append_event(
        state,
        "discover",
        f"{player_name} ({state.player_race} {state.player_class}) "
        "stepped into the unwritten world.",
        actors=[f"e:{hero.id}"],
        weight=0.6,
        tags=["start"],
    )
    return state


def update_fov(
    state: GameState, rules_def: dict[str, Any], radius: int | None = None
) -> None:
    """Recompute player FOV and update level memory."""
    player = state.entities.get(state.player_id)
    if player is None or player.pos is None:
        return
    if radius is None:
        eff = skill_ranks(player.state, equipment=player.equipment, store=state.entities)
        radius = min(16, DEFAULT_FOV_RADIUS + eff["perception"] // 3 + gift(state, "sight"))
    level = state.levels[player.pos[0]]
    feats.arrive(state, level, rules_def)
    vis = compute_fov(level, (player.pos[1], player.pos[2]), radius, terrain_map(rules_def))
    level.mark_visible(vis)


def render_help(screen: Screen, *, tick: int = 0, page: int = 0) -> bool:
    """Show the keys inside an animated fairy frame. Return whether another page follows."""
    lines = [
        "arrows / 8 2 4 6       : move / bump-attack / open door / pick a lock",
        "7 9 1 3                : diagonal movement",
        "y u i / h j k / n m ,  : the same without a numpad, around j (see j)",
        "j / 5                  : interact: pick up, talk, trade, altar, stairs,",
        "                         locks, water (asks if several, waits if none)",
        ".                      : wait one turn (walk onto gold and & to take them)",
        "d                      : drop item",
        "b / I                  : bag: pick an item for its picture and details",
        "e                      : equip / unequip (two-handed leaves no shield)",
        "w                      : swap between your melee and ranged weapon",
        "q                      : use: eat, drink from the waterskin, read, ...",
        "Z                      : sleep until rested",
        "t                      : shoot the closest enemy (j or ENTER fires)",
        "z / a                  : use class ability",
        "x / X                  : look: next / last thing in sight; j acts on it",
        "@                      : character & skills sheet (spend level-up pts)",
        "/                      : Game Master AI chat & God Mode",
        "\\                      : GM chat beside the map, or folded below it",
        "Tab / ESC              : leave GM chat (Tab keeps draft); ESC: hush GM",
        "PgUp/PgDn / Wheel      : scroll GM chat (Up/Dn history)",
        "&                      : free-text GM action",
        "Click                  : walk, take, open, talk, attack; yourself is j;",
        "                         right or Ctrl+click asks what to do",
        "J                      : open quests, and which one glitters on the map",
        "g / G                  : walk to the quest goal / ignoring enemies",
        "C                      : view Chronicle",
        "K                      : killemall: strike down every enemy around",
        "c                      : view Codex (laws, gods, races, classes)",
        "l / L                  : loot everything around / ignoring enemies",
        "H                      : view Hall of Legends",
        "M                      : view Message Log history",
        "Tab                    : Quick Action Menu",
        "=                      : Settings & AI Budget dashboard",
        "v / V                  : sound, music, narrator: on / off, levels",
        "S                      : save and quit",
        "U                      : save this world as a reusable universe",
        "Q                      : quit without saving (asks first)",
        "?                      : this help screen",
    ]
    box = render_fairy_frame(
        screen,
        "Unwritten Domains — Help",
        tick=tick,
        motif="lantern",
        accent="yellow",
        show_crest=(screen.height >= 38),
    )
    first = page * box.height
    more = first + box.height < len(lines)
    footer = "[any key] more  [ESC] close" if more else "Press any key to return."
    screen.put((screen.width - len(footer)) // 2, screen.height - 1, footer, "cyan")
    box = box.centered(max(map(len, lines)), len(lines))
    for i, line in enumerate(lines[first : first + box.height]):
        screen.put(box.left, box.top + i, line[: box.width], "white")
    screen.refresh()
    return more


HERO_LOSS = "Your new hero will be lost."


def run_character_creation(screen: Screen, rules_def: dict[str, Any]) -> tuple[str, str, str]:
    """Let the player choose a race and a class, and type a name."""
    races = list(rules_def.get("races", ()))
    classes = list(rules_def.get("classes", ()))
    tick = 0

    def _pick(title: str, heading: str, options: list[dict[str, Any]]) -> dict[str, Any]:
        nonlocal tick
        options = options[: len(ROW_LETTERS)]
        pad = max(len(opt["name"]) for opt in options)
        picked, tick = pick_option(
            screen,
            title,
            [f"{opt['name']:<{pad}} — {opt.get('desc', '')}" for opt in options],
            shortcuts=ROW_LETTERS,
            heading=heading,
            can_quit=True,
            loss=HERO_LOSS,
            tick=tick,
        )
        return options[picked]

    def _in_name(char: str) -> bool:
        # The name goes into the log and into prompts, so it has no markup or quotes.
        # Characters two columns wide would shift the rows they stand in.
        wide = unicodedata.east_asian_width(char) in "WF"
        return char in " -'." or (unicodedata.category(char)[0] in "LN" and not wide)

    race = _pick("Choose your Race", "Races", races)
    job = _pick("Choose your Class", "Classes", classes)
    typed = prompt_line(
        screen,
        "Name your Hero",
        f"What is the name of your hero, the {race['name']} {job['name']}?",
        hint=f"Leave it empty to be called {DEFAULT_HERO_NAME}.",
        escape_label="quit",
        limit=_NAME_MAX,
        allowed=_in_name,
        on_escape=lambda: ask_to_leave(screen, HERO_LOSS),
        tick=tick,
    )
    name = " ".join(typed.split())
    if not any(char.isalnum() for char in name):
        name = DEFAULT_HERO_NAME
    return str(race["id"]), str(job["id"]), name


# Item actions by keymap action: the title of the list and the verb in its footer.
_ITEM_ACTIONS: dict[str, tuple[str, str]] = {
    "drop": ("Drop Item", "drop"),
    "equip": ("Equip / Unequip", "put on or take off"),
    "use": ("Use or Equip", "use, put on or take off"),
    "eat": ("Eat", "eat"),
    "throw": ("Throw", "throw"),
}
_DETAIL_KEYS = {"e": "equip", "q": "use", "t": "throw", "d": "drop"}
_NO_ENEMY = "No enemy in sight. Look mode [x] can aim at any tile."
_SLEEP_MS = 25


class GameEngine:
    """Synchronous turn-based game loop driving any ``Screen`` implementation."""

    def __init__(
        self,
        state: GameState,
        rules: RulesInterface,
        screen: Screen,
        keymap: Keymap | None = None,
        *,
        settings: dict[str, Any] | None = None,
        ai_provider: Any = None,
        budget: Any = None,
        on_ai_cancel: Any = None,
        on_save: Any = None,
        on_death: Any = None,
        illustrator: Illustrator | None = None,
        universe_sync: Any = None,
        sound: SoundBoard | None = None,
    ) -> None:
        self.state = state
        self.sound = sound
        self.rules = rules
        self.screen = screen
        self.keymap = keymap or Keymap.load()
        self.settings: dict[str, Any] = (
            settings if settings is not None else load_settings()
        )
        set_content_language(self.settings.get("content_language"))
        self.ai_provider = ai_provider
        self.budget = budget
        self.on_ai_cancel = on_ai_cancel
        self.on_save = on_save
        self.on_death = on_death
        self.universe_sync = universe_sync
        self.running = True
        self.saved = False
        # Worlds from before there were merchants, or life outdoors, get theirs now.
        for level in list(state.levels.values()):
            if settle_chunk(state, level, rules.define()):
                state.add_message(
                    f"New places have appeared in {level.name}. Paths lead to them.", "important"
                )
            ensure_merchants(state, level, rules.define())
            ensure_priests(state, level, rules.define())
        add_extra = getattr(self.rules, "add_extra_templates", None)
        wc = state.world_concept if isinstance(state.world_concept, dict) else {}
        if callable(add_extra) and (wc.get("extra_items") or wc.get("extra_monsters")):
            add_extra(
                list(wc.get("extra_items") or ()),
                list(wc.get("extra_monsters") or ()),
            )
        if state.entities.get(state.player_id) is not None:
            stock_hunts(state, rules.define())
            self._settle_hands()
            refund = refund_old_skills(state.player())
            if refund is not None:
                state.add_message(
                    f"There are new skills. Your {refund} old ranks are points again: "
                    "press @ to spend them.",
                    "important",
                )
            self._settle_mind()
        self.gm_limiter = GMRateLimiter()
        self.piety_tracker = PietyTracker(self.rules.define())
        self.piety_tracker.skip_past_events(state)
        sync_player_divine_state(state)
        self.narrator = GMNarrator()
        self.agy_status = AgyStatusCache()
        self.illustrator = illustrator or Illustrator(ai_provider, budget)
        self.cursor_glitter = CursorGlitterGenerator(ai_provider, budget)
        self.weapon_hands = WeaponHands(ai_provider, budget)
        self.sound_ai = SoundAI(ai_provider, budget)
        self.creature_voices = CreatureVoices(self.sound_ai)
        self.scenery = Scenery(self.sound_ai)
        self.composer = Composer(self.sound_ai)
        if sound is not None:
            self.composer.on_new = sound.band.queue
        self.trick_maker = TrickMaker(SoundAI(ai_provider, budget, "flavor"))
        for maker in (self.illustrator, self.sound_ai, self.trick_maker.ai):
            maker.stopped = self._why_nothing_new
        self.universe_growth = UniverseGrowth(ai_provider, budget)
        self.autopilot = Autopilot()
        self._gm_chat_draft: list[str] = []
        self.chat_view = ChatScroll()
        self._gm_chat_input_history: list[str] = []
        self._hud_tick = 0
        self._card_tile: tuple[int, int] | None = None  # Its card lies over the chat.
        self._card_moves = False
        self._last_gm_level_id: str = state.current_level_id
        self._last_seen_hp: float = self._player_hp()[0]
        GLOW.follow(self.state)
        set_active_deco(
            resolve_world_deco(
                self.state,
                setting=str(self.settings.get("deco_theme", "auto")),
                color_theme=str(self.settings.get("theme", DEFAULT_THEME)),
            )
        )

    def _settle_mind(self) -> None:
        """Give a hero from an older version what they know: letters, and the things they carry."""
        state, rdef = self.state, self.rules.define()
        player = state.player()
        if settle_literacy(player, rdef) is False:
            state.add_message(
                "Your kind can't read scrolls and books. Gear with Reading lets you do it while "
                "you wear it, and a god can give you the gift.",
                "important",
            )
        if "known_items" not in player.state:
            carried = (state.entities.get(i) for i in player.inventory)
            learn_kinds(state, [e.template_id for e in carried if e is not None])
        sync_gifts(state, self.rules.laws_metadata(), rdef)
        settle_luck(state)
        settle_pinnacles(state)

    def _settle_hands(self) -> None:
        """Apply what this world says about the hands of weapons to the rules and the hero."""
        state = self.state
        self.rules.assign_hands(stored_hands(state, self.rules.define()))
        self.rules.assign_tricks(all_tricks(state.world_concept))
        mend_launchers(state.entities, self.rules.define())
        off = migrate_ranged_slots(state.player(), state.entities, self.rules.define())
        if off:
            held = held_weapon(state.player(), state.entities)
            state.add_message(
                f"You put away the {' and the '.join(e.name for e in off)}: "
                f"the {held.name if held else 'weapon'} leaves no hand free.",
                "important",
            )

    def _why_nothing_new(self) -> str:
        return why_nothing_new(self.state, self.rules, self.settings)

    def _flavor_model(self) -> str:
        if self.ai_provider is None or self.state.offline_mode:
            return "offline"
        roles = self.settings.get("roles", {})
        if isinstance(roles, dict) and isinstance(roles.get("flavor"), dict):
            return str(roles["flavor"].get("model", "gemini-4-hydrogen-low"))
        return "gemini-4-hydrogen-low"

    def _minor_model(self) -> str:
        if self.ai_provider is None or self.state.offline_mode:
            return "offline"
        roles = self.settings.get("roles") or {}
        return str((roles.get("minor") or ROLE_DEFAULTS["minor"])["model"])

    def _content_model(self) -> str:
        if self.ai_provider is None or self.state.offline_mode:
            return "offline"
        roles = self.settings.get("roles", {})
        if isinstance(roles, dict) and isinstance(roles.get("content"), dict):
            return str(roles["content"].get("model", "gemini-helium-low"))
        return "gemini-helium-low"

    @property
    def _chat_folded(self) -> bool:
        """Whether the GM chat is below the map. Saved settings call the other state pinned."""
        return not self.settings.get("gm_chat_pinned", True)

    def _chat_shows_pictures(self) -> bool:
        return chat_shows_pictures(
            self.screen, self.state, self.rules.define(), folded=self._chat_folded
        )

    def _sound_menu(self) -> SoundMenu:
        return SoundMenu(
            self.sound,
            self._voices_label,
            self._ask_for_voices,
            self._new_sounds_label,
            self.sound_ai.usage,
            self._music_label,
            self._ask_for_music,
            self._delete_tune,
        )

    def _set_music(self, on: bool) -> str:
        """Turn the music on or off, remember it and say so."""
        assert self.sound is not None
        config = self.settings.setdefault("sound", dict(SOUND_DEFAULTS))
        config["music_on"] = on
        save_sound(self.settings)
        self.sound.settle()
        muted = on and not self.sound.loudness("music")
        return f"Music {'on' if on else 'off'}." + (
            " It starts once the sound is on (v) and not at level 0." if muted else ""
        )

    def _choose_music(self, when: str, words: str) -> str:
        """Remember what to play in ``"peace"`` or in ``"battle"`` and say so."""
        assert self.sound is not None
        config = self.settings.setdefault("sound", dict(SOUND_DEFAULTS))
        config[f"music_{when}"] = words
        save_sound(self.settings)
        self.sound.settle()
        return choice_note(config, self.sound, when, words)

    def _delete_tune(self) -> str:
        """Take the current tune out of the playlist and say what became of it."""
        board = self.sound
        tune = None
        if board is not None:
            tune = board.tape.drop() if board.streams else board.band.drop()
        if tune is None:
            return "No tune is playing that could be deleted."
        if tune.piece is None:
            return "Deleted a tune that the game made up just now. It won't come back."
        times, name = delete_piece(self.state, tune.piece), tune.piece["name"]
        if times >= MOST_STRIKES:
            return f'Deleted the tune "{name}" for good. It will never be played again.'
        return (
            f'Deleted the tune "{name}" until the next start of the game '
            f"({times} of {MOST_STRIKES} times, then for good)."
        )

    def _follow_sound(self) -> None:
        """Let the sound know what the hero sees, and get what the AI makes for this world."""
        if self.sound is None:
            return
        self.sound.look(self.state, self.rules.define())
        for note in self.sound.tape.news():
            self.state.add_message(note, "content")
        self.creature_voices.collect(self.state)
        self.scenery.collect(self.state)
        self.composer.collect(self.state)
        if self.sound.on:
            self.creature_voices.ensure_started(self.state, self.rules)
            if self.sound.scene is not None and self._wants_new_music():
                self.composer.ensure_started(
                    self.state, self.sound.scene, self._music_style(), self._lacking_music
                )
            if self.sound.scene is not None and self._wants_new_sounds():
                self.scenery.ensure_started(self.state, self.sound.scene)

    def _wants_new_sounds(self) -> bool:
        config = self.settings.get("sound") or SOUND_DEFAULTS
        return bool(config.get("new_sounds", True) and config["volume"] and config["places"])

    def _wants_new_music(self) -> bool:
        config = self.settings.get("sound") or SOUND_DEFAULTS
        heard = self.sound is not None and self.sound.loudness("midi") > 0
        return heard and bool(config.get("new_sounds", True))

    def _ask_for_music(self) -> str:
        if self.sound is not None and self.sound.streams:
            return "The AI only composes while Music source is Generated MIDI."
        scene = self.sound.scene if self.sound is not None else None
        return self.composer.request(self.state, scene, self._music_style())

    def _music_style(self) -> str:
        """Return the style that the player has chosen, or nothing if the world decides."""
        style = str((self.settings.get("sound") or SOUND_DEFAULTS).get("music_style"))
        return style if style in styles() else ""

    def _lacking_music(self) -> str:
        """Return the mood that needs new pieces, unless the AI is painting."""
        if self.sound is None or self.illustrator.pending:
            return ""
        return self.sound.band.lacking()

    def _music_label(self) -> str:
        self.composer.collect(self.state)
        return self.composer.label(self.state)

    def _ask_for_voices(self) -> str:
        return self.creature_voices.request(self.state, self.rules)

    def _voices_label(self) -> str:
        self.creature_voices.collect(self.state)
        return self.creature_voices.label(self.state, self.rules)

    def _new_sounds_label(self) -> str:
        self.scenery.collect(self.state)
        config = self.settings.get("sound") or SOUND_DEFAULTS
        return self.scenery.label(self.state, bool(config.get("new_sounds", True)))

    def _switch_chat(self) -> None:
        """Move the GM chat from the side to below the map, or back."""
        self.settings["gm_chat_pinned"] = self._chat_folded
        save_settings(self.settings)
        self.chat_view.offset = 0
        if not self._chat_folded:
            if self.state.gm_commentary:
                self.narrator.seed_commentary_to_chat(self.state)
            if self.ai_provider is not None and not self.state.offline_mode:
                self.agy_status.refresh_async()

    def _sync_gm_location_context(self) -> None:
        """Compact the live GM session whenever the player crosses a level/chunk border."""
        if self.state.current_level_id == self._last_gm_level_id:
            return
        self._last_gm_level_id = self.state.current_level_id
        if self.state.gm_conversation_id is not None or bool(self.state.gm_last_usage):
            place = self.state.current_level().name
            compact_gm_session(
                self.state,
                clear_history=False,
                reason=f"Entered {place} — GM context refreshed for this area.",
                announce=True,
            )

    def render(self) -> None:
        """Render one frame including the GM chat and ``--more--`` paging."""
        self._hud_tick += 1
        pictures = self._chat_shows_pictures()
        self._collect_pictures()
        rdef = self.rules.define()
        update_fov(self.state, rdef)
        self._sync_gm_location_context()
        new_comment = self.narrator.observe(
            self.state,
            self.rules,
            provider=self.ai_provider,
            budget=self.budget,
            model=self._flavor_model(),
            stream_to_chat=True,
            ai_enabled=bool(self.settings.get("gm_narrator_ai", True)),
        )
        auto_art = bool(self.settings.get("auto_illustrate_mentions", True))
        self.illustrator.show_graves(self.state, rdef, show=auto_art, always=pictures)
        if pictures and auto_art:
            self.illustrator.illustrate_log(self.state, rdef, new_comment or "")
        self.illustrator.dead_keys = set()
        theme = str(self.settings.get("theme", DEFAULT_THEME))
        GLOW.follow(self.state)
        set_active_deco(
            resolve_world_deco(
                self.state,
                setting=str(self.settings.get("deco_theme", "auto")),
                color_theme=str(self.settings.get("theme", DEFAULT_THEME)),
            )
        )
        self.screen.clicks_on = bool(self.settings.get("mouse_clicks", True))
        self.screen.look_at = self._look_line
        set_theme = getattr(self.screen, "set_theme", None)
        if callable(set_theme):
            set_theme(theme)
        apply_tint(self.screen, self.settings)
        self._render_chat()

    def _render_chat(self, **cursor: Any) -> None:
        """Draw the map and the GM chat where it stands, with a map ``cursor`` if there is one."""
        self.cursor_glitter.collect(self.state)
        if not self._chat_folded and self.ai_provider is not None and not self.state.offline_mode:
            self.agy_status.refresh_async()
        usage_buckets, catalog = self.agy_status.snapshot()
        in_tok = int((self.state.gm_last_usage or {}).get("input_tokens", 0) or 0)
        self.chat_view.follow(self.state)
        card: list[dict[str, Any]] = []
        if self._card_tile is not None and self._chat_shows_pictures():
            if self._card_tile == (cursor.get("map_cursor") or self.screen.hovered()):
                card = self._card(self._card_tile)
        if not card:
            self._card_tile = None
        self._card_moves = any(is_moving(entry.get("art")) for entry in card)
        self.chat_view.limit = render_gm_chat(
            self.screen,
            self.state,
            self.rules,
            input_buf="".join(self._gm_chat_draft),
            scroll_offset=self.chat_view.offset,
            budget=self.budget,
            model=self._gm_model(),
            context_tokens=(in_tok if in_tok > 0 else None),
            glyph_mode=str(self.settings.get("glyph_mode", "ascii")),
            theme=str(self.settings.get("theme", DEFAULT_THEME)),
            usage_buckets=usage_buckets,
            models_catalog=catalog,
            show_reasoning=bool(self.settings.get("show_reasoning", False)),
            drawing_s=(self.illustrator.elapsed_s if self.illustrator.pending else None),
            focused=False,
            folded=self._chat_folded,
            hud_tick=self._hud_tick,
            art_style=self._art_style(),
            card=card,
            **cursor,
        )

    def _collect_pictures(self) -> None:
        ready = self.illustrator.collect(self.state, self.rules.define())
        if ready and not self._chat_shows_pictures():
            self.state.add_message("Your illustration is ready. Open the GM chat to see it.")

    def _item_picture(
        self, item: Entity, *, draw: bool = True
    ) -> tuple[dict[str, Any] | None, str]:
        self._collect_pictures()
        return self.illustrator.picture_for(
            self.state,
            self.rules.define(),
            item,
            draw=draw and bool(self.settings.get("auto_illustrate_mentions", True)),
        )

    def _item_pane(self) -> ItemPane:
        """Return the pane beside item lists. Moving through a list must not start drawings."""
        return ItemPane(
            self.rules,
            picture_for=lambda item: self._item_picture(item, draw=False),
            art_style=self._art_style(),
        )

    def _art_style(self) -> str:
        return str(self.settings.get("art_style", "blocks"))

    def _run_inventory(self) -> int:
        """Browse the pack and item pages. Returns the energy cost of the action chosen."""
        rdef = self.rules.define()
        cursor = tick = 0
        while True:
            iid, tick = pick_item(
                self.screen, self.state, rdef, cursor=cursor, tick=tick, pane=self._item_pane()
            )
            if iid is None:
                return 0
            while True:
                key, iid, tick = run_item_detail(
                    self.screen,
                    self.state,
                    iid,
                    self.rules,
                    picture_for=self._item_picture,
                    art_style=self._art_style(),
                    tick=tick,
                    draw_chat=self._draw_item_chat,
                )
                if key != "/":
                    break
                page = ItemPage(
                    self.screen,
                    self.state,
                    iid,
                    self.rules,
                    picture_for=self._item_picture,
                    art_style=self._art_style(),
                )
                cost = self._run_gm_chat(page)
                if page.closed or not self.state.alive or not self.running:
                    return cost
                iid = page.item.id
            if key:
                return self._act_on_item(_DETAIL_KEYS[key], iid)
            cursor = pack_ids(self.state, rdef).index(iid)

    def _draw_item_chat(self, rect: tuple[int, int, int, int]) -> None:
        self.chat_view.follow(self.state)
        render_page_chat(
            self.screen,
            self.state,
            rect,
            input_buf="".join(self._gm_chat_draft),
            model=self._gm_model(),
            show_reasoning=bool(self.settings.get("show_reasoning", False)),
        )

    def _act_on_item(self, action: str, iid: int) -> int:
        state, player = self.state, self.state.player()
        if action == "drop":
            return drop(state, player.id, iid, rules=self.rules).cost
        item = state.entities.get(iid)
        if action == "use" and item is not None and "consumable" not in item.tags:
            action = "equip" if item_slot(item, self.rules.define()) else "use"
        if action == "equip":
            worn = next((s for s, eq_id in player.equipment.items() if eq_id == iid), None)
            if worn is not None:
                res = unequip(state, player.id, worn, rules=self.rules)
            else:
                res = equip(state, player.id, iid, self.rules.define(), rules=self.rules)
            if res.ok:
                flash_item(
                    self.screen,
                    state,
                    iid,
                    self.rules,
                    picture_for=self._item_picture,
                    art_style=self._art_style(),
                )
            return res.cost
        if action in ("use", "eat"):
            res = use_item(state, player.id, iid, self.rules)
            return res.cost if res.ok else 0
        return self._shoot(item) if item is not None else 0

    def _shoot(
        self,
        item: Entity,
        at: tuple[int, int] | None = None,
        *,
        first: tuple[int, int] | None = None,
    ) -> int:
        """Fire or throw ``item`` at ``at``, or let the player aim, starting at ``first``."""
        state, rdef = self.state, self.rules.define()
        if at is None:
            fires = is_launcher(item, rdef)
            reach = int(item.stats.get("range", 6))
            player = state.player()
            left = total_matching_ammo(player, item, state.entities, rdef) if fires else 0
            count = f" ({left} left)" if left else ""
            verb = "fire" if fires else "throw"
            title = f"{verb.title()} {item.name}{count}"
            at = self._pick_target(title, item.name, verb=verb, reach=reach, first=first)
            if at is None:
                return 0
        res = throw_or_shoot(state, state.player_id, item.id, at, self.rules)
        return res.cost if res.ok else 0

    def _run_shoot(self, at: tuple[int, int] | None = None) -> int:
        """Shoot with what is ready, after changing to the ranged weapon if needed.

        The change takes a turn of its own, so the enemies move before the player aims.
        ``at`` is a tile chosen in look mode.
        """
        state, rdef = self.state, self.rules.define()
        player = state.player()
        migrate_ranged_slots(player, state.entities, rdef)
        gear = [state.entities.get(player.equipment.get(s, -1)) for s in ("ranged", "missile")]
        weapon, readied = gear
        if weapon is None and readied is None:
            weapon = weapon_to_swap_to(player, state.entities, rdef, "ranged")
        if weapon is not None and is_launcher(weapon, rdef):
            if total_matching_ammo(player, weapon, state.entities, rdef) <= 0:
                label = ammo_type_label(item_ammo_type(weapon, rdef), rdef) or "ammo"
                state.add_message(f"Out of {label} for your {weapon.name}.")
                weapon = None
        ready = weapon or readied
        if ready is None:
            throwable = [
                i
                for i in player.inventory
                if (e := state.entities.get(i)) is not None
                and can_shoot_now(e, player, rdef)
                and not is_launcher(e, rdef)
            ]
            if not throwable:
                state.add_message("You have nothing to shoot with or to throw.")
                return 0
            iid = self._pick_inventory_item(
                *_ITEM_ACTIONS["throw"], item_filter=lambda it: it.id in throwable
            )
            chosen = state.entities.get(iid) if iid is not None else None
            return self._shoot(chosen, at) if chosen is not None else 0
        if ready.id not in player.equipment.values():
            res = swap_weapon(state, player.id, rdef, rules=self.rules, to_slot="ranged")
            if not res.ok:
                return 0
            self._spend_turn(res.cost)
            self._run_world_until_player()
            if not state.alive or ready.id not in player.equipment.values():
                return 0
            update_fov(state, rdef)
            at = None
        if at is None and not enemies_to_shoot(state, 0, rdef):
            state.add_message(_NO_ENEMY)
            return 0
        return self._shoot(ready, at)

    def _run_sleep(self) -> None:
        poll = getattr(self.screen, "poll_key", None)
        live = getattr(self.screen, "supports_animation", False) and callable(poll)
        update_fov(self.state, self.rules.define())
        ticks = 0

        def _pass_turn() -> None:
            self._spend_turn(ACTION_COST, asleep=True)
            self._run_world_until_player()
            if self.state.alive:
                update_fov(self.state, self.rules.define())

        def _keep_on() -> bool:
            nonlocal ticks
            ticks += 1
            if not live or poll is None:
                return True
            if ticks % 2:
                render_sleep(self.screen, self.state, self.rules.define(), tick=ticks // 4)
            return poll(_SLEEP_MS) is None

        sleep(self.state, self.rules, _pass_turn, _keep_on)

    def _pick_inventory_item(
        self,
        title: str,
        verb: str,
        *,
        water: bool = False,
        item_filter: Callable[[Entity], bool] | None = None,
        empty_text: str = "(Your pack is empty.)",
    ) -> int | None:
        rdef = self.rules.define()
        row = drink_label(self.state, rdef) if water else ""
        return pick_item(
            self.screen,
            self.state,
            rdef,
            title=title,
            verb=verb,
            water=row,
            item_filter=item_filter,
            empty_text=empty_text,
            pane=self._item_pane(),
        )[0]

    def _pick_target(
        self,
        title: str,
        name: str,
        *,
        verb: str,
        reach: int,
        first: tuple[int, int] | None = None,
    ) -> tuple[int, int] | None:
        """Let the player aim ``name``, starting on the closest enemy that it can hit.

        ``first`` is the enemy to start on instead, if it can be hit.

        If it can hit none of the visible enemies, the log says why and nothing opens.
        """
        rdef = self.rules.define()
        player = self.state.player()
        if player.pos is None:
            return None
        home = (player.pos[1], player.pos[2])
        level = self.state.current_level()
        seen = enemies_to_shoot(self.state, reach, rdef)
        foes = [pos for pos in seen if not shot_problem(self.state, pos, reach, rdef)]
        if seen and not foes:
            self.state.add_message(explain_problem(self.state, name, seen[0], reach, rdef))
            return None
        cursor = first if first in foes else foes[0] if foes else home
        hints = [f"[ENTER/j] {verb}", "[move] aim", "[ESC] cancel"]
        if len(foes) > 1:
            hints.insert(1, "[Tab] next enemy")
        while True:
            problem = shot_problem(self.state, cursor, reach, rdef)
            color = "red" if problem and cursor != home else "yellow"
            foe = self.state.entities.actor_at(level.id, *cursor)
            header = title
            if foe is not None and foe.id != player.id and cursor in level.visible:
                header += f" at {foe.name} ({chebyshev(home, cursor)} away)"
            if problem:
                header += f": {problem}"
            if problem == "out of range":
                header += f" (reaches {reach})"
            self._render_cursor(cursor, header, hints, color)
            key = self.screen.get_key()
            if self.chat_view.wheel(key):
                continue
            over = hovered_tile(key)
            if over is not None:
                cursor = over
                continue
            tile = clicked_tile(key)
            if tile is not None and key.startswith("R"):
                return None
            if tile is not None and tile != cursor:
                cursor = tile
                continue
            key = "ENTER" if tile is not None else key
            if key == "ESC":
                return None
            if menu_key(key) == "ENTER" or key in (" ", "z" if verb == "use" else "t"):
                if not problem:
                    return cursor
                why = explain_problem(self.state, name, cursor, reach, rdef)
                if not self.state.messages or self.state.messages[-1].text != why:
                    self.state.add_message(why)
                continue
            if key == "\t" and foes:
                at = foes.index(cursor) + 1 if cursor in foes else 0
                cursor = foes[at % len(foes)]
                continue
            act = self.keymap.resolve(key)
            if act in MOVE_DELTAS:
                dx, dy = MOVE_DELTAS[act]
                if level.in_bounds(cursor[0] + dx, cursor[1] + dy):
                    cursor = (cursor[0] + dx, cursor[1] + dy)

    def _render_cursor(
        self,
        cursor: tuple[int, int],
        header: str,
        hint_items: Sequence[str],
        color: str = "yellow",
    ) -> None:
        """Draw the map with a cursor. The chat stays where it is, and so does the map."""
        width = self.screen.width
        area = self.screen.clicks.map
        if not self._chat_folded:
            _, (_, _, width, _), _ = compute_chat_layout(width, self.screen.height)
        self._render_chat(
            map_cursor=cursor,
            map_cursor_color=color,
            map_keep_view=(area.cam_x, area.cam_y) if area is not None else None,
            map_header=header,
            map_footer=format_hint_bar(hint_items, width),
        )

    @staticmethod
    def _is_remote_ability(ab: dict[str, Any]) -> bool:
        return (
            str(ab.get("targeting", "self")) not in ("self", "adjacent")
            and int(ab.get("range", 0) or 0) > 1
        )

    def _run_look(self) -> int:
        rdef = self.rules.define()
        player = self.state.player()
        if player.pos is None:
            return 0
        px, py = player.pos[1], player.pos[2]
        cx, cy = next(iter(look_targets(self.state, rdef)), (px, py))
        level = self.state.current_level()
        last_pic_pos: tuple[int, int] | None = None
        note = ""
        due: float | None = None  # When what the mouse rests on gets its card.
        ab_map = {a["id"]: a for a in rdef.get("abilities", ())}
        while True:
            self._collect_pictures()
            if (cx, cy) != last_pic_pos:
                last_pic_pos = (cx, cy)
                subj = look_subject(self.state, cx, cy, rdef)
                if subj is not None:
                    self.illustrator.show_look_picture(
                        self.state,
                        rdef,
                        subj[1],
                        item=subj[2],
                        allow_draw=bool(self.settings.get("auto_illustrate_mentions", True)),
                    )

            choices = self._choices_at((cx, cy))
            act_hint = choices[0].label if len(choices) == 1 else "actions"
            hint_items = [f"[j] {act_hint}"] if choices else []
            hint_items += ["[t] shoot", "[z] zap", "[x/X] next/back", "[ESC] done"]
            hint_items += ["[d] draw", "[/] ask GM"]
            if (cx, cy) != (px, py):
                hint_items.append("[c] center")

            header = format_look_header(self.state, cx, cy, rdef, note=note)
            self._render_cursor((cx, cy), header, hint_items)

            poll = getattr(self.screen, "poll_key", None)
            if due is not None and callable(poll):
                key = poll(max(0, round((due - time.monotonic()) * 1000)))
                if key is None:
                    self._card_tile, due = (cx, cy), None
                    continue
                if hovered_tile(key) is None:
                    due = None
            else:
                key = self.screen.get_key()
            if self.chat_view.wheel(key):
                continue
            over = hovered_tile(key)
            if over is not None:
                # Not as chat entries, or every thing it passes would land there.
                if over != (cx, cy):
                    due = time.monotonic() + CARD_DELAY_S
                (cx, cy), last_pic_pos, note = over, over, ""
                continue
            tile = clicked_tile(key)
            if tile is not None and tile != (cx, cy):
                (cx, cy), note = tile, ""
                continue
            key = "ENTER" if tile is not None else key
            if menu_key(key) == "ENTER" and choices:
                chosen = self._choose_interaction(choices)
                if chosen is None:
                    continue
                turn, seen = self.state.turn, len(self.state.messages)
                cost = self._interact(chosen)
                if cost > 0 or self.state.turn != turn or not self.state.alive:
                    return cost
                note = self.state.messages[-1].text if len(self.state.messages) > seen else ""
                continue
            if menu_key(key) == "ENTER" or key in ("ESC", "q"):
                return 0
            if key == "\t" or self.keymap.resolve(key) == "look":
                targets = look_targets(self.state, rdef)
                if not targets:
                    note = "Nothing visible to target."
                elif (cx, cy) in targets:
                    step = -1 if key == "X" else 1
                    cx, cy = targets[(targets.index((cx, cy)) + step) % len(targets)]
                    note = ""
                else:
                    cx, cy = targets[0]
                    note = ""
                continue
            if key == "c":
                cx, cy = px, py
                note = ""
                continue
            if key == "t":
                if (cx, cy) == (px, py):
                    note = "Move cursor onto a target first."
                    continue
                turn, seen = self.state.turn, len(self.state.messages)
                cost = self._run_shoot((cx, cy))
                if cost > 0 or self.state.turn != turn or not self.state.alive:
                    return cost
                note = self.state.messages[-1].text if len(self.state.messages) > seen else ""
                continue
            if key == "z":
                if (cx, cy) == (px, py):
                    note = "Move cursor onto a target first."
                    continue
                remote_ids = [
                    aid
                    for aid in player.state.get("abilities", ())
                    if self._is_remote_ability(ab_map.get(aid, {}))
                ]
                if not remote_ids:
                    note = "You know no remote abilities."
                    continue
                prev_msgs = len(self.state.messages)
                cost = self._run_ability_menu(target_pos=(cx, cy), remote_only=True)
                if cost > 0:
                    return cost
                if len(self.state.messages) > prev_msgs:
                    note = self.state.messages[-1].text
                continue
            if key == "d":
                subj = look_subject(self.state, cx, cy, rdef)
                if subj is None:
                    note = "Point at a creature, item, or feature to draw."
                else:
                    self.illustrator.request(self.state, rdef, subj[1])
                    note = f"Picture requested for {subj[0]}."
                continue
            if key == "/":
                subj = look_subject(self.state, cx, cy, rdef)
                if subj is not None and not self._gm_chat_draft:
                    self._gm_chat_draft[:] = list(f"Tell me about {subj[0]}")
                cost = self._run_gm_chat()
                if cost > 0:
                    return cost
                continue
            act = self.keymap.resolve(key)
            if act in MOVE_DELTAS:
                dx, dy = MOVE_DELTAS[act]
                nx, ny = cx + dx, cy + dy
                if level.in_bounds(nx, ny):
                    cx, cy = nx, ny
                    note = ""

    def _run_quests(self) -> int:
        tick = 0
        dropping = False
        while True:
            key, tick = wait_animated_key(
                self.screen,
                lambda t, _drop=dropping: render_quest_log(
                    self.screen, self.state, tick=t, dropping=_drop
                ),
                start_tick=tick,
            )
            key = menu_key(key, digits=False)
            mine = open_quests(self.state)
            if key in ("ESC", "ENTER", "q", " ") or self.keymap.resolve(key) == "quests":
                return 0
            if not mine:
                continue
            if (action := self.keymap.resolve(key)) in ("quest_walk", "quest_run"):
                return self._run_quest_walk(bold=action == "quest_run")
            at = next(i for i, q in enumerate(mine) if q is current_quest(self.state))
            if dropping and key == "d":
                give_up(mine[at])
                self.state.add_message(f"You gave up the quest: {goal(mine[at])}.")
            dropping = key == "d" and not dropping
            if key.isdigit() and 1 <= int(key) <= len(mine):
                choose(self.state, mine[int(key) - 1])
            elif key in ("DOWN", "SCROLL_DOWN"):
                choose(self.state, mine[min(at + 1, len(mine) - 1)])
            elif key in ("UP", "SCROLL_UP"):
                choose(self.state, mine[max(at - 1, 0)])

    def _run_codex(self) -> None:
        codex = Codex.from_game(
            self.rules.define(),
            self.rules.laws_metadata(),
            self.state.pantheon,
            self.state.codex_history,
            piety=self.state.piety,
            patron_god_id=self.state.patron_god_id,
            picks=(self.state.player().state.get("gifts") or {}).get("picks"),
        )
        tab = 0
        offset = 0
        tick = 0
        while True:
            key, tick = wait_animated_key(
                self.screen,
                lambda t, _tab=tab, _off=offset: render_codex(
                    self.screen, codex, tab_idx=_tab, offset=_off, tick=t
                ),
                start_tick=tick,
            )
            key = menu_key(key, digits=False)
            if key in ("ESC", "ENTER", "q", "c"):
                return
            if key in ("1", "2", "3", "4"):
                tab = int(key) - 1
                offset = 0
            elif key in ("LEFT", "RIGHT"):
                tab = (tab + (1 if key == "RIGHT" else -1)) % 4
                offset = 0
            elif key in ("DOWN", "SCROLL_DOWN"):
                offset += 1
            elif key in ("UP", "SCROLL_UP") and offset > 0:
                offset -= 1

    def _run_character_sheet(self) -> None:
        rdef = self.rules.define()

        def _picture() -> tuple[dict[str, Any] | None, str]:
            self._collect_pictures()
            draw = bool(self.settings.get("auto_illustrate_mentions", True))
            return self.illustrator.hero_picture(self.state, rdef, draw=draw)

        run_character_sheet(
            self.screen,
            self.state,
            self.rules,
            picture_for=_picture,
            renew=lambda: self.illustrator.renew_hero(self.state, rdef),
            art_style=self._art_style(),
        )

    def _run_legends(self) -> None:
        legends = load_legends()
        offset = 0
        tick = 0
        while True:
            key, tick = wait_animated_key(
                self.screen,
                lambda t, _off=offset: render_legends(self.screen, legends, offset=_off, tick=t),
                start_tick=tick,
            )
            key = menu_key(key)
            if key in ("ESC", "ENTER", "q") or self.keymap.resolve(key) == "legends":
                return
            if key in ("DOWN", "SCROLL_DOWN") and offset + 1 < len(legends):
                offset += 1
            elif key in ("UP", "SCROLL_UP") and offset > 0:
                offset -= 1

    def _run_message_log(self) -> None:
        offset = 0
        tick = 0
        while True:
            key, tick = wait_animated_key(
                self.screen,
                lambda t, _off=offset: render_message_history(
                    self.screen, self.state, offset=_off, tick=t
                ),
                start_tick=tick,
            )
            key = menu_key(key)
            if key in ("ESC", "ENTER", "q", "M"):
                return
            if key in ("DOWN", "SCROLL_DOWN") and offset + 1 < len(self.state.messages):
                offset += 1
            elif key in ("UP", "SCROLL_UP") and offset > 0:
                offset -= 1

    def _run_settings(self) -> None:
        from udom.ai.agy_info import model_quota_group
        from udom.ai.budget import BudgetManager
        from udom.ai.call_log import CallLog
        from udom.config import saves_dir

        budget = (
            self.budget
            if self.budget is not None
            else (BudgetManager.from_dict(self.state.budget) if self.state.budget else None)
        )
        old_gm = str(((self.settings.get("roles") or {}).get("gm") or {}).get("model", ""))
        models_catalog = self.agy_status.snapshot()[1] if self.agy_status is not None else None
        run_settings_view(
            self.screen,
            self.settings,
            budget=budget,
            models_catalog=models_catalog,
            state=self.state,
            objects=count_objects(self.state, self.rules),
            calls=getattr(self.ai_provider, "calls", None)
            or CallLog(saves_dir() / self.state.run_id),
            sound=self._sound_menu(),
        )
        if self.sound is not None:
            self.sound.settle()
        if budget is not None:
            self.state.budget = budget.to_dict()
        roles = self.settings.get("roles")
        if isinstance(roles, dict) and self.ai_provider is not None:
            for target in (
                self.ai_provider,
                getattr(self.ai_provider, "agy_backend", None),
                getattr(self.ai_provider, "ollama_backend", None),
            ):
                if target is not None and hasattr(target, "role_config"):
                    target.role_config = roles
            if hasattr(self.ai_provider, "local_settings") and isinstance(
                self.settings.get("local_ai"), dict
            ):
                self.ai_provider.local_settings = self.settings["local_ai"]
        self._unload_unused_models()
        new_gm = str(((self.settings.get("roles") or {}).get("gm") or {}).get("model", ""))
        if (
            new_gm
            and new_gm != old_gm
            and model_quota_group(new_gm)[0] != model_quota_group(old_gm)[0]
        ):
            self.state.gm_conversation_id = None
            self.state.gm_last_usage = {}
        set_active_deco(
            resolve_world_deco(
                self.state,
                setting=str(self.settings.get("deco_theme", "auto")),
                color_theme=str(self.settings.get("theme", DEFAULT_THEME)),
            )
        )

    def _unload_unused_models(self) -> None:
        unload = getattr(self.ai_provider, "unload_unused", None)
        if callable(unload):
            unload()

    def _run_radial_menu(self) -> int:
        chosen = run_radial_menu(self.screen)
        if chosen is None:
            return 0
        return self.handle_player_key(chosen)

    def _run_chronicle(self) -> None:
        offset = 0
        tick = 0
        while True:
            key, tick = wait_animated_key(
                self.screen,
                lambda t, _off=offset: render_chronicle(self.screen, self.state, _off, tick=t),
                start_tick=tick,
            )
            key = menu_key(key)
            if key in ("ESC", "ENTER", "q", "C"):
                return
            if key in ("DOWN", "SCROLL_DOWN") and offset + 1 < len(self.state.chronicle):
                offset += 1
            elif key in ("UP", "SCROLL_UP") and offset > 0:
                offset -= 1

    def _run_interact(self) -> int:
        """Do what there is to do here. Ask if there are several things, wait if none."""
        choices = interactions(self.state, self.rules.define())
        if not choices:
            return wait(self.state, self.state.player_id, self.rules).cost
        chosen = self._choose_interaction(choices)
        return self._interact(chosen) if chosen is not None else 0

    def _run_click(self, tile: tuple[int, int], *, ask: bool) -> int:
        """Do the first thing there is to do with a clicked tile, or ``ask`` what to do."""
        state, rdef, hero = self.state, self.rules.define(), self.state.player()
        if hero.pos is None:
            return 0
        home, level = (hero.pos[1], hero.pos[2]), state.current_level()
        if tile == home:
            # Nothing else can be clicked beyond the border of the map.
            way = [
                -1 if at == 0 else int(at == size - 1)
                for at, size in zip(home, (level.width, level.height), strict=True)
            ]
            if any(way) and not interactions(state, rdef):
                res = move_or_bump(
                    state, hero.id, *way, self.rules, edge_transition=handle_overworld_edge
                )
                if res.ok:
                    return res.cost
            return self._run_interact()
        tile, choices = self._clicked_choices(home, tile)
        if not choices:
            return 0
        if ask:
            chosen = self._choose_interaction(choices)
            return self._interact(chosen) if chosen is not None else 0
        first = choices[0]
        if first.kind == "go" and self._goes_one_step(home, tile):
            step = first_step(state, rdef, tile)
            return self._interact(replace(first, kind="step", tile=step)) if step else 0
        arm = self._ranged_in_hand()
        if first.kind == "shoot" and arm is not None and is_launcher(arm, rdef):
            return self._shoot(arm, tile)
        return self._interact(first)

    def _goes_one_step(self, home: tuple[int, int], tile: tuple[int, int]) -> bool:
        """With an enemy in sight, every step is a decision."""
        near = chebyshev(home, tile) == 1
        return near or bool(enemies_to_shoot(self.state, 0, self.rules.define()))

    def _look_line(self, tile: tuple[int, int], width: int) -> str:
        """Tell what is at the tile under the mouse, and what a click there would do."""
        state, rdef, hero = self.state, self.rules.define(), self.state.player()
        if hero.pos is None:
            return ""
        home = (hero.pos[1], hero.pos[2])
        if tile == home:
            act = next((choice.label for choice in interactions(state, rdef)), "")
        else:
            at, choices = self._clicked_choices(home, tile)
            act = choices[0].label if choices else ""
            if choices and choices[0].kind == "go" and self._goes_one_step(home, at):
                act = "One step there"
        look = format_look_header(state, *tile, rdef)
        act = f" | Click: {act}" if act else ""
        room = width - len(act)
        if len(look) > room:
            look = look.split(": ", 1)[-1]  # What is there matters more than where it is.
        return (look if len(look) <= room else look[: max(0, room - 2)] + "..") + act

    def _clicked_choices(
        self, home: tuple[int, int], tile: tuple[int, int]
    ) -> tuple[tuple[int, int], list[Interaction]]:
        """Return what there is to do with a tile, or with something right beside it.

        Tiles are narrow, and a finger misses by one. Next to the hero every tile counts.
        """
        choices = self._choices_at(tile)
        if chebyshev(home, tile) > 1 and (not choices or choices[0].kind == "go"):
            for x in (tile[0] - 1, tile[0] + 1):
                if (x, tile[1]) == home:
                    continue
                found = self._choices_at((x, tile[1]))
                if found and found[0].kind != "go":
                    return (x, tile[1]), found
        return tile, choices

    def _choose_interaction(self, choices: list[Interaction]) -> Interaction | None:
        if len(choices) == 1:
            return choices[0]
        choices = choices[: len(ROW_LETTERS)]
        picked, _ = pick_option(
            self.screen,
            "Interact",
            [choice.label for choice in choices],
            shortcuts=ROW_LETTERS,
            heading="What do you do?",
            escape=-1,
            escape_label="cancel",
        )
        return choices[picked] if picked >= 0 else None

    def _interact(self, what: Interaction) -> int:
        state, hero = self.state, self.state.player()
        if hero.pos is None:
            return 0
        if what.kind == "pickup":
            res = pickup(state, hero.id, int(what.target), rules_def=self.rules.define())
            return res.cost if res.ok else 0
        if what.kind == "descend":
            return self._descend()
        if what.kind == "ascend":
            res = ascend_or_leave(state, hero.id, self.rules)
            return res.cost if res.ok else 0
        if what.kind == "pray":
            return self._run_pray()
        if what.kind == "drink":
            return ACTION_COST if drink(state, self.rules) else 0
        if what.kind == "kick":
            return kick_lock(state, self.rules.define(), what.tile).cost
        if what.kind == "trade":
            return self._run_trade(*what.tile)
        if what.kind == "talk":
            return self._run_talk(state.entities.require(int(what.target)))
        if what.kind == "shoot":
            return self._run_shoot(what.tile)
        if what.kind == "fetch":
            self._walk_for(order_for_item(state.entities.require(int(what.target))))
            return 0
        if what.kind == "go":
            order = walk_order(state, self.rules.define(), what.tile)
            if order is not None:
                self._walk_for(order)
            return 0
        if what.kind == "visit":
            return self._visit(state.entities.require(int(what.target)))
        if what.kind == "approach":
            return self._approach(state.entities.require(int(what.target)))
        if what.kind == "ability":
            res = use_ability(state, hero.id, str(what.target), what.tile, self.rules)
            return res.cost if res.ok else 0
        # A step into a door, a lock, a container or an enemy opens or strikes it.
        res = move_or_bump(
            state, hero.id, what.tile[0] - hero.pos[1], what.tile[1] - hero.pos[2], self.rules
        )
        return res.cost if res.ok else 0

    def _descend(self) -> int:
        res = descend_or_enter(
            self.state, self.state.player_id, self.rules, level_provider=provide_location_level
        )
        return res.cost if res.ok else 0

    def _choices_at(self, tile: tuple[int, int]) -> list[Interaction]:
        """Return what the hero can do with what the player points at, near or far."""
        state, rdef, hero = self.state, self.rules.define(), self.state.player()
        if hero.pos is None:
            return []
        home, level = (hero.pos[1], hero.pos[2]), state.current_level()
        way = walk_order(state, rdef, tile) if tile != home and level.in_bounds(*tile) else None
        go = [Interaction("go", "Go there", tile)] if way is not None else []
        if tile != home and tile not in level.visible:
            return go
        if tile in enemies_to_shoot(state, 0, rdef):
            foe = state.entities.actor_at(level.id, *tile)
            return self._attacks_on(foe, home, tile) if foe is not None else []
        found = interactions(state, rdef, tile)
        if found or tile == home:
            return found
        person = state.entities.actor_at(level.id, *tile)
        if person is not None:
            return [Interaction("visit", f"Go to {person.name}", tile, person.id)]
        items = state.entities.at(level.id, *tile, kind="item")
        if not items:
            return go
        verb = "loot" if is_container(items[0]) else "pick up"
        return [Interaction("fetch", f"Go and {verb} the {items[0].name}", tile, items[0].id)]

    def _attacks_on(
        self, foe: Entity, home: tuple[int, int], tile: tuple[int, int]
    ) -> list[Interaction]:
        """Return the attacks on ``foe`` with what is in hand, then those with abilities."""
        state, rdef, hero = self.state, self.rules.define(), self.state.player()
        away, arm, found = chebyshev(home, tile), self._ranged_in_hand(), []
        if away <= 1:
            found.append(Interaction("strike", f"Strike {foe.name}", tile, foe.id))
        if arm is not None:
            reach = int(arm.stats.get("range", 6))
            shot = f"shoot {foe.name}" if is_launcher(arm, rdef) else f"throw {arm.name}"
            if not shot_problem(state, tile, reach, rdef):
                found.append(Interaction("shoot", shot[:1].upper() + shot[1:], tile, foe.id))
            elif away > 1:
                label = f"Go within reach and aim at {foe.name}"
                found.append(Interaction("approach", label, tile, foe.id))
        elif away > 1:
            label = f"Go and strike {foe.name}"
            found.append(Interaction("approach", label, tile, foe.id))
        known = {a["id"]: a for a in rdef.get("abilities", ())}
        for aid in hero.state.get("abilities", ()):
            ability = known.get(aid, {})
            if not self._is_remote_ability(ability):
                continue
            if shot_problem(state, tile, int(ability.get("range", 1)), rdef):
                continue
            cost = ability_cost(ability, hero.state, equipment=hero.equipment, store=state.entities)
            stat = str(ability.get("cost", {}).get("stat", "pp")).upper()
            label = f"Use {ability['name']} ({cost} {stat})"
            found.append(Interaction("ability", label, tile, aid))
        if away <= 1:
            found.append(Interaction("talk", f"Talk to {foe.name}", tile, foe.id))
        return found

    def _ranged_in_hand(self) -> Entity | None:
        return ranged_in_hand(self.state, self.rules.define())

    def _walk_for(self, order: Order) -> bool:
        """Carry out an order given on the map. Log why it ended early, and tell if it did not."""
        words = self._run_autopilot(order, self._draw_walk)
        if self.autopilot.arrived or not self.state.alive:
            return self.state.alive
        log_words(self.state, words)
        return False

    def _run_quest_walk(self, *, bold: bool) -> int:
        """Walk to the goal of the current quest. With ``bold``, enemies don't stop the walk."""
        log_words(self.state, self._run_autopilot(quest_order(bold=bold), self._draw_walk))
        return 0

    def _run_loot(self, *, bold: bool) -> int:
        """Pick up everything in view. With ``bold``, enemies don't stop the round."""
        log_words(self.state, self._run_autopilot(loot_order(bold=bold), self._draw_walk))
        return 0

    def _run_spree(self) -> int:
        """Strike down every enemy around the hero. Only low life or a key stops it."""
        log_words(self.state, self._run_autopilot(spree_order(), self._draw_walk))
        return 0

    def _draw_walk(self, status: str) -> None:
        self.render()
        self.screen.put(0, 0, status[: self.screen.width], "yellow", bold=True)
        self.screen.refresh()

    def _visit(self, person: Entity) -> int:
        """Walk up to ``person`` and ask what to do there."""
        if not self._walk_for(visit_order(person)) or person.pos is None:
            return 0
        tile = (person.pos[1], person.pos[2])
        choices = interactions(self.state, self.rules.define(), tile)
        chosen = self._choose_interaction(choices) if choices else None
        return self._interact(chosen) if chosen is not None else 0

    def _approach(self, foe: Entity) -> int:
        """Come close enough to ``foe`` for the weapon in hand, then strike it or aim at it."""
        arm = self._ranged_in_hand()
        reach = int(arm.stats.get("range", 6)) if arm is not None else 1
        if not self._walk_for(approach_order(foe, reach)):
            return 0
        hero = self.state.player()
        if foe.pos is None or hero.pos is None:
            return 0
        tile = (foe.pos[1], foe.pos[2])
        if arm is not None:
            return self._shoot(arm, first=tile)
        return self._interact(Interaction("strike", "", tile, foe.id))

    def _run_ability_menu(
        self,
        *,
        target_pos: tuple[int, int] | None = None,
        remote_only: bool = False,
    ) -> int:
        player = self.state.player()
        rdef = self.rules.define()
        ab_map = {a["id"]: a for a in rdef.get("abilities", ())}
        ab_ids = list(player.state.get("abilities", ()))
        if remote_only:
            ab_ids = [aid for aid in ab_ids if self._is_remote_ability(ab_map.get(aid, {}))]
        if not ab_ids:
            self.state.add_message(
                "You know no remote abilities." if remote_only else "You know no abilities."
            )
            return 0
        cursor = tick = 0
        title = "Remote Abilities" if remote_only else "Abilities"

        def _draw(t: int) -> None:
            box = render_fairy_frame(
                self.screen,
                title,
                tick=t,
                motif="stars",
                accent="magenta",
                show_crest=True,
                footer="[letter/ENTER] use  [UP/DOWN] move  [ESC] cancel",
            )
            lines = []
            for idx, aid in enumerate(ab_ids):
                ab = ab_map.get(aid, {"name": aid})
                cost = ab.get("cost", {})
                ab_cost = ability_cost(
                    ab, player.state, equipment=player.equipment, store=self.state.entities
                )
                c_txt = f"{ab_cost} {str(cost.get('stat', 'pp')).upper()}"
                rng = int(ab.get("range", 0) or 0)
                if rng > 0:
                    c_txt += f", Rng {rng}"
                line = f"{row_letter(idx)}) {ab['name']} ({c_txt})"
                if ab.get("desc"):
                    line += f"  {ab['desc']}"
                lines.append(line)
            box = box.centered(max(map(len, lines)), len(lines))
            for idx, line in enumerate(lines[: box.height]):
                here = idx == cursor
                y = box.top + idx
                self.screen.put(
                    box.left, y, line[: box.width], "cyan" if here else "white", bold=here
                )
                if here:
                    self.screen.put(box.left - 1, y, ">*"[t % 2], "yellow", bold=True)
            self.screen.refresh()

        while True:
            key, tick = wait_animated_key(self.screen, _draw, start_tick=tick)
            key = menu_key(key)
            if key in ("LEFT", "RIGHT"):
                continue
            if key not in ("UP", "DOWN", "SCROLL_UP", "SCROLL_DOWN"):
                break
            cursor = (cursor + (1 if key.endswith("DOWN") else -1)) % len(ab_ids)
        idx = cursor if key == "ENTER" else letter_row(key)
        if idx is not None:
            if idx < len(ab_ids):
                aid = ab_ids[idx]
                ab = ab_map.get(aid, {})
                targeting = ab.get("targeting", "self")
                chosen_pos = target_pos
                if chosen_pos is None and targeting != "self":
                    if not enemies_to_shoot(self.state, 0, rdef):
                        self.state.add_message(_NO_ENEMY)
                        return 0
                    name, reach = str(ab["name"]), int(ab.get("range", 0) or 0)
                    chosen_pos = self._pick_target(f"Use {name}", name, verb="use", reach=reach)
                    if chosen_pos is None:
                        return 0
                res = use_ability(self.state, player.id, aid, chosen_pos, self.rules)
                return res.cost if res.ok else 0
        return 0

    def _prompt_line(
        self,
        prompt: str,
        max_len: int = 120,
        *,
        allow_empty_default: str | None = None,
    ) -> str:
        buf: list[str] = []
        tick = 0
        title = prompt.rstrip(":").strip() or "Input"
        while True:
            def _draw(t: int, _buf: str = "".join(buf)) -> None:
                box = render_fairy_frame(
                    self.screen,
                    title,
                    tick=t,
                    motif="lantern",
                    accent="yellow",
                    show_crest=(self.screen.height >= 25),
                    footer="[ENTER] submit  [ESC] cancel",
                )
                box = box.centered(max(len(prompt), len(_buf) + 3, 60), 3)
                self.screen.put(box.left, box.top, prompt[: box.width], "yellow", bold=True)
                self.screen.put(box.left, box.top + 2, f"> {_buf}_"[: box.width], "white")
                self.screen.refresh()

            key, tick = wait_animated_key(self.screen, _draw, start_tick=tick)
            if key in ("SCROLL_UP", "SCROLL_DOWN"):
                continue
            if key == "ESC":
                return ""
            if key == "ENTER":
                text = "".join(buf).strip()
                return text if text or allow_empty_default is None else allow_empty_default
            if key in ("BACKSPACE", "BS", "\x7f", "\b"):
                if buf:
                    buf.pop()
            elif len(key) == 1 and key.isprintable() and len(buf) < max_len:
                buf.append(key)

    def _run_save_universe(self) -> None:
        chosen = self._prompt_line(
            f"Save universe name (ENTER for {self.state.world_name}):",
            max_len=60,
            allow_empty_default=self.state.world_name,
        )
        if not chosen:
            return
        saved = save_universe(
            self.state,
            self.rules.define(),
            name=chosen,
            gallery_dir=self.illustrator._gallery_dir,
        )
        sync_note = ""
        if self.universe_sync is not None:
            self.universe_sync.start()
            sync_note = " Syncing to git..."
        c = saved["counts"]
        self.state.add_message(
            f"Saved universe '{saved['name']}' "
            f"({c['creatures']} foes, {c['items']} items, "
            f"{c['maps']} maps, {c['pictures']} pics).{sync_note} "
            f"Reuse via `udom --universe {saved['universe_id']}` or [u] in Genesis.",
            "important",
        )

    def _gm_model(self) -> str:
        if self.ai_provider is None or self.state.offline_mode:
            return "offline"
        roles = self.settings.get("roles", {})
        if isinstance(roles, dict) and isinstance(roles.get("gm"), dict):
            return str(roles["gm"].get("model", "gemini-helium-low"))
        return "gemini-helium-low"

    def _run_gm_chat(self, page: ItemPage | None = None) -> int:
        """Run the GM chat beside the map, or on an item's ``page``."""
        handoff = run_gm_chat(
            self.screen,
            self.state,
            self.rules,
            provider=self.ai_provider,
            budget=self.budget,
            model=self._gm_model(),
            on_cancel=self.on_ai_cancel,
            glyph_mode=str(self.settings.get("glyph_mode", "ascii")),
            theme=str(self.settings.get("theme", DEFAULT_THEME)),
            settings=self.settings,
            status_cache=self.agy_status,
            illustrator=self.illustrator,
            draft_buf=self._gm_chat_draft,
            input_history=self._gm_chat_input_history,
            cursor_glitter_gen=self.cursor_glitter,
            flavor_model=self._minor_model(),
            autopilot=self.autopilot,
            walk=self._run_autopilot,
            universe_sync=self.universe_sync,
            view=self.chat_view,
            page=page,
            music=(
                MusicDesk(self.sound, self._set_music, self._choose_music)
                if self.sound is not None and self.sound.available
                else None
            ),
        )
        self._unload_unused_models()  # "/model" may have chosen another one.
        if handoff is not None:
            return self.handle_player_key(handoff)
        return 0

    def _run_autopilot(self, order: Order, draw: Callable[[str], None]) -> str:
        """Execute an autopilot order or sequence turn by turn until done or interrupted."""
        state, pilot = self.state, self.autopilot
        rdef = self.rules.define()
        update_fov(state, rdef)
        pilot.start(state, rdef, order)
        planned = pilot.expected_steps(state, rdef)
        poll_fn = getattr(self.screen, "poll_key", None)
        animate = getattr(self.screen, "supports_animation", False) and callable(poll_fn)
        steps = 0
        while True:
            status = f"Autopilot: {pilot.order.label} [any key] stop"
            draw(status)
            if animate and poll_fn is not None:
                if not pilot.is_walk_step:
                    delay = 60 if pilot.order.kind in ("sleep", "wait") else 120
                elif planned is not None:
                    delay = max(_WALK_MIN_MS, min(_WALK_MAX_MS, _WALK_TOTAL_MS // max(1, planned)))
                else:
                    delay = _EXPLORE_MS if steps < _EXPLORE_SLOW_STEPS else _EXPLORE_FAST_MS
                key = poll_fn(delay)
                while key is not None and self.chat_view.wheel(key):
                    draw(status)
                    key = poll_fn(delay)
                if key is not None:
                    return pilot.pause_for_key(state, self.rules)
            sleeping = pilot.is_sleeping
            outcome = pilot.act(state, self.rules)
            if isinstance(outcome, str):
                return outcome
            steps += 1
            if outcome > 0:
                self._spend_turn(outcome, asleep=sleeping)
                self._run_world_until_player()
            if not state.alive or not self.running:
                return ""
            self.piety_tracker.observe_new_events(state)
            update_fov(state, rdef)
            self._sync_gm_location_context()
            news = pilot.notice(state, rdef)
            if news:
                return news

    def _spend_turn(self, cost: int, *, asleep: bool = False) -> None:
        if cost <= 0 or not self.state.alive:
            return
        player = self.state.player()
        self.state.turn += 1
        tick_actor_turn(self.state, player.id, self.rules)
        tick_needs(self.state, self.rules, asleep=asleep)
        spend_energy(player, cost)
        settle_quests(self.state, self.rules)
        if not asleep:
            roam(self.state, self.rules.define())

    def _run_gm_action(self) -> int:
        text = self._prompt_line("Describe your action:")
        if not text:
            return 0
        adjudicate_action(
            self.state,
            text,
            self.rules,
            provider=self.ai_provider,
            budget=self.budget,
            limiter=self.gm_limiter,
            model=self._gm_model(),
        )
        if self.budget is not None:
            self.state.budget = self.budget.to_dict()
        return ACTION_COST

    def _merchant_picture(self, merchant: Entity) -> tuple[dict[str, Any] | None, str]:
        self._collect_pictures()
        found = self.illustrator.likeness(
            self.state, self.rules.define(), merchant.name, *_jobs(merchant)
        )
        return (found[0], f"Picture: {found[1]} (library)") if found is not None else (None, "")

    def _run_trade(self, x: int, y: int) -> int:
        merchant = merchant_at(self.state, x, y)
        if merchant is None:
            return 0
        return ACTION_COST if self._trade_with(merchant) else 0

    def _trade_with(self, merchant: Entity, *, buying: bool = False) -> bool:
        greet(self.state, merchant, self.rules.define())
        return run_trade(
            self.screen,
            self.state,
            merchant,
            self.rules,
            picture_for=self._item_picture,
            merchant_picture_for=self._merchant_picture,
            art_style=self._art_style(),
            buying=buying,
        )

    def _people_nearby(self) -> list[Entity]:
        """Return who stands beside the hero, those who would rather talk than fight first."""
        player = self.state.player()
        if player.pos is None:
            return []
        lid, px, py = player.pos
        near = [
            e
            for e in self.state.entities.actors_on(lid)
            if e.id != player.id
            and e.pos is not None
            and chebyshev((px, py), (e.pos[1], e.pos[2])) <= 1
        ]
        return sorted(near, key=lambda e: e.faction == "hostile")

    def _portraits(self, npc: Entity) -> Callable[[], Portraits]:
        """Return a source for the pictures of ``npc`` and the hero in a conversation."""
        rdef = self.rules.define()
        draw = bool(self.settings.get("auto_illustrate_mentions", True))
        pos = npc.pos
        seen = look_subject(self.state, pos[1], pos[2], rdef) if pos is not None else None
        subject = seen[1] if seen is not None and seen[0] == npc.name else npc.name
        jobs = _jobs(npc)
        found: Portraits | None = None
        drawing = False

        def _get() -> Portraits:
            nonlocal found, drawing
            self._collect_pictures()
            pending = self.illustrator.pending
            if found is None or drawing != pending:
                state = self.state
                kinds = (state.player_race, state.player_class)
                hero = self.illustrator.portrait(
                    state, rdef, hero_subject(state), *kinds, own=True, draw=draw
                )
                found = (
                    self.illustrator.portrait(state, rdef, subject, *jobs, draw=draw),
                    hero,
                )
                drawing = self.illustrator.pending
            return found

        return _get

    def _run_talk(self, npc: Entity | None = None) -> int:
        """Talk to somebody beside the hero, first to ``npc`` if given."""
        people = self._people_nearby()
        if npc is not None:
            people = [npc, *(e for e in people if e.id != npc.id)]
        if not people:
            self.state.add_message("There is no one nearby to talk to.")
            return 0
        at = 0
        while True:
            end = self._talk_to(people[at], others=len(people) > 1)
            if end != "next":
                break
            at = (at + 1) % len(people)
        if end == "left":
            return 0
        self.state.add_message(f"You talked with {people[at].name}.")
        if self.budget is not None:
            self.state.budget = self.budget.to_dict()
        return ACTION_COST

    def _talk_to(self, npc: Entity, *, others: bool) -> str:
        def _say(text: str, said: Sequence[Line]) -> DialogueResponse:
            # An earlier ESC leaves the backend cancelled, which would reject every later call.
            reset_cancel = getattr(self.ai_provider, "reset_cancel", None)
            if callable(reset_cancel):
                reset_cancel()
            return run_dialogue_turn(
                self.state,
                f"e:{npc.id}",
                npc.name,
                text,
                self.rules,
                provider=self.ai_provider,
                budget=self.budget,
                model=self._gm_model(),
                said=said,
            )

        try:
            return run_dialogue(
                self.screen,
                self.state,
                npc,
                greeting(self.state, npc, self.rules),
                _say,
                tell=lambda lines: tell_chat(self.state, npc, lines),
                portraits=self._portraits(npc),
                trade=lambda buying: self._trade_with(npc, buying=buying),
                on_cancel=self.on_ai_cancel,
                slow=self.ai_provider is not None and not self.state.offline_mode,
                others=others,
                art_style=self._art_style(),
            )
        finally:
            reset_cancel = getattr(self.ai_provider, "reset_cancel", None)
            if callable(reset_cancel):
                reset_cancel()

    def _activate_rules_dir(self, new_rules_dir: Any) -> None:
        try:
            new_rules, warn = load_rules(new_rules_dir, is_stock=False, require_manifest=True)
        except Exception as exc:
            self.state.add_message(f"Law activation deferred: {exc}", importance="high")
        else:
            old_rules = self.rules
            self.rules = new_rules
            self._settle_hands()
            sync_gifts(self.state, new_rules.laws_metadata(), new_rules.define())
            close_fn = getattr(old_rules, "close", None)
            if callable(close_fn):
                close_fn()
            if warn:
                self.state.add_message(warn, importance="important")

    def _run_pray(self) -> int:
        from pathlib import Path

        from udom.config import data_dir
        from udom.gm.quests import (
            on_altar_consecrated,
            on_altar_desecrated,
            on_altar_sacrificed,
        )
        from udom.gods.prayer import pray_at_altar

        player = self.state.player()
        if player.pos is None:
            return 0
        lid, px, py = player.pos
        level = self.state.current_level()
        tile = str(level.terrain[level.index(px, py)])
        if tile != "altar":
            self.state.add_message("You must stand at an altar to pray.")
            return 0
        shattered = is_altar_shattered(self.state.altar_overrides, lid, px, py)
        god = (
            None
            if shattered
            else altar_god_for_pos(
                self.state.pantheon, lid, px, py, overrides=self.state.altar_overrides
            )
        )
        god_id = str(god["id"]) if god else "the_old_law"
        rdef = self.rules.define()
        art_style = str(self.settings.get("art_style", "blocks"))
        choice, payload = run_altar_menu(
            self.screen,
            self.state,
            rdef,
            god,
            shattered=shattered,
            tracker=self.piety_tracker,
            illustrator=self.illustrator,
            art_style=art_style,
            item_pane=self._item_pane(),
        )
        if choice == "cancel":
            return 0
        cue(self.state, "prayer")
        if choice in ("sacrifice", "shuffle"):
            sac_item = self.state.entities.get(int(payload))
            sac_tpl = sac_item.template_id if sac_item is not None else ""
            ok, _, _ = self.piety_tracker.sacrifice_item(self.state, god_id, int(payload))
            if ok and choice == "shuffle":
                shuffle_pinnacles(self.state, rdef)
            if ok and sac_tpl:
                src_dir = Path(self.state.rules_dir) if self.state.rules_dir else STOCK_DIR
                versions_root = data_dir() / "runs" / self.state.run_id / "rules"
                lawgiver = None if self._why_nothing_new() else self.ai_provider
                live_ai = lawgiver is not None and not self.state.offline_mode
                res_s = on_altar_sacrificed(
                    self.state,
                    god_id,
                    (lid, px, py),
                    sac_tpl,
                    self.rules,
                    source_rules_dir=src_dir,
                    versions_root=versions_root,
                    provider=lawgiver,
                    budget=self.budget,
                    wait_fn=(
                        (
                            lambda fn: run_altar_wait(
                                self.screen,
                                self.state,
                                rdef,
                                god,
                                fn,
                                illustrator=self.illustrator,
                                art_style=art_style,
                            )
                        )
                        if live_ai
                        else None
                    ),
                )
                if self.budget is not None:
                    self.state.budget = self.budget.to_dict()
                if res_s is not None and res_s.accepted and res_s.new_rules_dir is not None:
                    self._activate_rules_dir(res_s.new_rules_dir)
            return ACTION_COST if ok else 0
        if choice == "patron":
            res_p = swear_patron(self.state, god_id)
            if not res_p.ok:
                self.state.add_message(res_p.message)
                return 0
            return ACTION_COST
        if choice == "convert":
            target_gid = str(payload)
            res_c = convert_altar(
                self.state,
                target_gid,
                previous_god_id=None if shattered else god_id,
                altar_pos=(lid, px, py),
            )
            if not res_c.ok:
                self.state.add_message(res_c.message)
                return 0
            on_altar_consecrated(self.state, target_gid, (lid, px, py), self.rules)
            return ACTION_COST
        if choice == "desecrate":
            desecrate_altar(self.state, god_id, altar_pos=(lid, px, py))
            on_altar_desecrated(self.state, (lid, px, py), self.rules)
            return ACTION_COST

        prayer_text = run_altar_prompt(
            self.screen,
            self.state,
            rdef,
            god,
            illustrator=self.illustrator,
            art_style=art_style,
        )
        if not prayer_text:
            return 0
        src_dir = Path(self.state.rules_dir) if self.state.rules_dir else STOCK_DIR
        versions_root = data_dir() / "runs" / self.state.run_id / "rules"
        res = run_altar_wait(
            self.screen,
            self.state,
            rdef,
            god,
            lambda: pray_at_altar(
                self.state,
                god_id,
                prayer_text,
                self.rules,
                source_rules_dir=src_dir,
                versions_root=versions_root,
                tracker=self.piety_tracker,
                provider=None if self._why_nothing_new() else self.ai_provider,
                budget=self.budget,
            ),
            illustrator=self.illustrator,
            art_style=art_style,
        )
        if self.budget is not None:
            self.state.budget = self.budget.to_dict()
        if res.accepted and res.new_rules_dir is not None:
            self._activate_rules_dir(res.new_rules_dir)
        return ACTION_COST

    def handle_player_key(self, key: str) -> int:
        """Process one keystroke from the player. Returns energy cost (0 = free action)."""
        tile = clicked_tile(key)
        if tile is not None:
            return self._run_click(tile, ask=key.startswith("R"))
        action = "gm_chat" if key == CHAT_CLICK else self.keymap.resolve(key)
        if action is None:
            return 0
        player = self.state.player()

        if action in MOVE_DELTAS:
            dx, dy = MOVE_DELTAS[action]
            res = move_or_bump(
                self.state,
                player.id,
                dx,
                dy,
                self.rules,
                edge_transition=handle_overworld_edge,
            )
            if res.reason == "merchant" and player.pos is not None:
                return self._run_trade(player.pos[1] + dx, player.pos[2] + dy)
            return res.cost if res.ok else 0
        if action == "interact":
            return self._run_interact()
        if action == "wait":
            return wait(self.state, player.id, self.rules).cost
        if action == "pickup":
            res = pickup(self.state, player.id, rules_def=self.rules.define())
            return res.cost if res.ok else 0
        if action == "inventory":
            return self._run_inventory()
        if action == "throw":
            return self._run_shoot()
        if action == "kick":
            return kick_lock(self.state, self.rules.define()).cost
        if action == "swap_weapon":
            return swap_weapon(self.state, player.id, self.rules.define(), rules=self.rules).cost
        if action == "eat":
            iid = self._pick_inventory_item(
                *_ITEM_ACTIONS[action],
                item_filter=lambda it: food_value(it) > 0,
                empty_text="(You have nothing to eat.)",
            )
            return self._act_on_item(action, iid) if iid is not None else 0
        if action in _ITEM_ACTIONS:
            iid = self._pick_inventory_item(*_ITEM_ACTIONS[action], water=action == "use")
            if iid == WATER_ROW:
                return ACTION_COST if drink(self.state, self.rules) else 0
            return self._act_on_item(action, iid) if iid is not None else 0
        if action == "drink":
            return ACTION_COST if drink(self.state, self.rules) else 0
        if action == "sleep":
            self._run_sleep()
            return 0
        if action == "ability":
            return self._run_ability_menu()
        if action == "descend":
            return self._descend()
        if action == "ascend":
            res = ascend_or_leave(self.state, player.id, self.rules)
            return res.cost if res.ok else 0
        if action == "look":
            return self._run_look()
        if action == "character":
            self._run_character_sheet()
            return 0
        if action == "gm_chat":
            return self._run_gm_chat()
        if action in ("sound", "music"):
            run_sound_view(self.screen, self.settings, self._sound_menu(), start=action)
            return 0
        if action == "delete_tune":
            self.state.add_message(self._delete_tune(), "content")
            return 0
        if action == "hush":
            if self.sound is not None:
                self.sound.speech.stop()
            return 0
        if action == "toggle_gm_chat":
            self._switch_chat()
            return 0
        if action == "gm_action":
            return self._run_gm_action()
        if action == "talk":
            return self._run_talk()
        if action == "pray":
            return self._run_pray()
        if action == "quests":
            return self._run_quests()
        if action in ("quest_walk", "quest_run"):
            return self._run_quest_walk(bold=action == "quest_run")
        if action in ("loot", "loot_run"):
            return self._run_loot(bold=action == "loot_run")
        if action == "killemall":
            return self._run_spree()
        if action == "chronicle":
            self._run_chronicle()
            return 0
        if action == "codex":
            self._run_codex()
            return 0
        if action == "legends":
            self._run_legends()
            return 0
        if action == "msg_log":
            self._run_message_log()
            return 0
        if action == "menu":
            return self._run_radial_menu()
        if action == "settings":
            self._run_settings()
            return 0
        if action == "save_universe":
            self._run_save_universe()
            return 0
        if action == "help":
            tick = page = 0
            while True:
                more = render_help(self.screen, tick=tick, page=page)
                key, tick = wait_animated_key(
                    self.screen,
                    lambda t, at=page: render_help(self.screen, tick=t, page=at),
                    start_tick=tick,
                )
                if key == "SCROLL_UP":
                    page = max(0, page - 1)
                elif more and key not in ("ESC", "q"):
                    page += 1
                elif key != "SCROLL_DOWN":
                    return 0
        if action == "save_quit":
            if self.on_save is not None:
                self.on_save(self.state)
            self.saved = True
            self.running = False
            return 0
        if action == "quit":
            self.running = not confirm_quit(self.screen)
            return 0
        return 0

    def _run_world_until_player(self) -> None:
        while self.running and self.state.alive:
            actors = self.state.entities.actors_on(self.state.current_level_id)
            if not actors:
                return
            snaps = [snapshot_entity(a, self.state.entities) for a in actors]
            batch_fn = getattr(self.rules, "speeds_batch", None)
            if callable(batch_fn):
                speed_vals = batch_fn(snaps)
                speeds = {a.id: int(sv) for a, sv in zip(actors, speed_vals, strict=True)}
            else:
                speeds = {a.id: self.rules.speed(s) for a, s in zip(actors, snaps, strict=True)}
            ready = next_ready(actors, threshold=ACTION_COST)
            if ready is None:
                grant_energy(actors, speeds)
                continue
            if ready.id == self.state.player_id:
                return
            res = run_monster_turn(self.state, ready.id, self.rules)
            if self.state.entities.get(ready.id) is not None:
                tick_actor_turn(self.state, ready.id, self.rules)
                spend_energy(ready, res.cost or ACTION_COST)

    def run(self) -> GameState:
        """Execute the main interactive loop until quit, save, or permadeath."""
        if not art_wait(self.screen):
            self.illustrator.preload(self.state)
        if self.sound is not None:
            self.sound.open()
            self._follow_sound()
        try:
            return self._run_loop()
        finally:
            if self.sound is not None:
                self.sound.close()
            self.illustrator.cancel()
            GLOW.follow(None)

    def _wait_for_key(self) -> str:
        """Wait for a key that is meant for the map. The mouse wheel scrolls the chat.

        What the mouse rests on for a while gets its card in the chat.
        """
        at, due = self._card_tile, None
        try:
            while True:
                tile = self.screen.hovered()
                if tile != at:
                    at, due = tile, time.monotonic() + CARD_DELAY_S
                    if tile is None or not self._chat_shows_pictures() or not self._card(tile):
                        due = None
                    if self._card_tile is not None:
                        self.render()  # Without the card.
                self.screen.hover_from = (at,)
                key = self._next_key(due)
                if key is None:
                    self._card_tile, due = at, None
                elif key == HOVER:
                    continue
                elif not self.chat_view.wheel(key):
                    return key
                self.render()
        finally:
            self.screen.hover_from = None

    def _card(self, tile: tuple[int, int]) -> list[dict[str, Any]]:
        return look_card(self.state, *tile, self.rules.define(), self.illustrator)

    def _next_key(self, until: float | None = None) -> str | None:
        """Wait for a key, or ``until`` then. Chat pictures keep moving, and damage pulses."""
        poll = getattr(self.screen, "poll_key", None)
        live = callable(poll) and getattr(self.screen, "supports_animation", False)
        while callable(poll):
            pictures = self._chat_shows_pictures()
            moving = pictures and (self._card_moves or has_moving_art(self.screen, self.state))
            damage_pulse = live and has_active_damage_alert(self.state)
            active_deco = get_active_deco()
            deco_anim = (
                live
                and active_deco is not None
                and (is_visual_deco(active_deco.theme) or GLOW.moving)
            )
            waiting = self.illustrator.pending or self.illustrator.watching
            painting = pictures and art_pending()
            marker = self.screen.quest_marker if live else None
            if not (
                moving or damage_pulse or deco_anim or painting or marker or (live and waiting)
            ):
                if until is None:
                    break
                key = poll(max(0, round((until - time.monotonic()) * 1000)))
                if key is not None or time.monotonic() >= until:
                    return key
                continue
            timeout_ms = (
                ART_FRAME_MS
                if moving
                else (
                    min(350, deco_tick_ms(active_deco.theme))
                    if damage_pulse and deco_anim and active_deco is not None
                    else (
                        350
                        if damage_pulse
                        else (
                            deco_tick_ms(active_deco.theme)
                            if deco_anim and active_deco is not None
                            else 250
                        )
                    )
                )
            )
            if until is not None:
                left = round((until - time.monotonic()) * 1000)
                if left <= 0:
                    return None
                timeout_ms = min(timeout_ms, left)
            key, art_ready = poll_key_or_art(poll, timeout_ms)
            if key is not None:
                return str(key)
            if marker is not None and not moving and not damage_pulse and not deco_anim:
                marker.draw(self.screen, self.state)
                self.screen.refresh()
            if not moving and not damage_pulse and not deco_anim and not art_ready:
                before = self.state.gm_chat_history[-1:]
                self._collect_pictures()
                if self.state.gm_chat_history[-1:] == before:
                    continue
            self.render()
        return self.screen.get_key()

    def _player_hp(self) -> tuple[float, float]:
        player = self.state.entities.get(self.state.player_id)
        if player is None:
            return 0.0, 1.0
        life_stat = str(self.rules.define().get("life_stat", "hp"))
        hp = float(player.stats.get(life_stat, 0.0))
        hp_max = max(1.0, float(player.stats.get(f"{life_stat}_max", max(hp, 1.0))))
        return hp, hp_max

    def _maybe_flash_red_hp(self) -> None:
        hp, hp_max = self._player_hp()
        prev = self._last_seen_hp
        self._last_seen_hp = hp
        if self.state.alive and hp < prev and health_color(hp / hp_max) == "red":
            flash = getattr(self.screen, "flash_screen", None)
            if callable(flash):
                flash("red")

    def _run_loop(self) -> GameState:
        if not self._why_nothing_new():
            self.weapon_hands.ensure_started(self.state, self.rules, model=self._minor_model())
        while self.running and self.state.alive:
            if self.weapon_hands.collect(self.state):
                self._settle_hands()
            self.universe_growth.collect(
                self.state, self.rules, universe_sync=self.universe_sync
            )
            self._run_world_until_player()
            if not self.state.alive:
                break
            self.piety_tracker.observe_new_events(self.state)
            if self.trick_maker.collect(self.state):
                self.rules.assign_tricks(all_tricks(self.state.world_concept))
            self.trick_maker.ensure_started(self.state)
            self._follow_sound()
            self.render()
            self._maybe_flash_red_hp()
            if not self._why_nothing_new():
                self.illustrator.checks.ensure_started(self.state, self._minor_model())
            try:
                key = self._wait_for_key()
            except EOFError:
                break
            player = self.state.player()
            lvl_before = int(player.stats.get("level", 1))
            cost = self.handle_player_key(key)
            if self.state.alive:
                player = self.state.player()
                lvl_after = int(player.stats.get("level", 1))
                if lvl_after > lvl_before and not self._why_nothing_new():
                    for new_lvl in range(lvl_before + 1, lvl_after + 1):
                        self.universe_growth.request_for_level(
                            self.state,
                            self.rules,
                            new_lvl,
                            model=self._content_model(),
                        )
                sp, kp = pending_points(player)
                if lvl_after > lvl_before and (sp > 0 or kp > 0):
                    run_levelup_picker(self.screen, self.state, self.rules.define())
                if lvl_after > lvl_before:
                    self.universe_growth.collect(
                        self.state, self.rules, universe_sync=self.universe_sync
                    )
            self._spend_turn(cost)

        if not self.state.alive:
            if self.on_death is not None:
                self.on_death(self.state)
            money = stat_name(self.rules.define(), "gold").title()
            epilogue = Epilogue(self.ai_provider, self.budget)
            if self.settings.get("gm_narrator_ai", True):
                epilogue.start(self.state)
            show = render_win if self.state.won else render_death
            try:
                tick = 0
                while True:
                    key, tick = wait_animated_key(
                        self.screen,
                        lambda t: show(
                            self.screen, self.state, money, tick=t, epilogue=epilogue
                        ),
                        tick_ms=WIN_TICK_MS if self.state.won else None,
                        start_tick=tick,
                    )
                    # The keys of the last fight must not skip the one picture of a victory.
                    if self.state.won and key not in ("ENTER", "ESC", "q"):
                        continue
                    if key not in ("SCROLL_UP", "SCROLL_DOWN"):
                        break
            except EOFError:
                pass
            if epilogue.pending and self.on_ai_cancel is not None:
                self.on_ai_cancel()
        return self.state
