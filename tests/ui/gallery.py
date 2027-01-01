"""Full-screen views drawn with sample data, for the balance test and ``dev.py review-ui``."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from udom.ai.budget import BudgetManager
from udom.config import ROLE_DEFAULTS, SOUND_DEFAULTS
from udom.engine.game import new_game, render_help, run_character_creation
from udom.gm.dialogue import Line
from udom.gods.codex import Codex
from udom.legacy.legends import LegendEntry
from udom.rules.client import InProcessRules
from udom.ui.line_edit import LineEditor
from udom.ui.screen import BufferScreen, Screen
from udom.ui.views.chronicle import render_chronicle
from udom.ui.views.codex import render_codex
from udom.ui.views.death import render_death
from udom.ui.views.dialogue import Talk, render_dialogue
from udom.ui.views.genesis import render_genesis_theme_screen, render_universe_picker
from udom.ui.views.inventory import ItemPane, render_inventory
from udom.ui.views.legends import render_legends
from udom.ui.views.levelup import render_character_sheet
from udom.ui.views.log import render_message_history
from udom.ui.views.mists import render_mists
from udom.ui.views.needs import render_sleep
from udom.ui.views.quest_log import render_quest_log
from udom.ui.views.radial import render_radial_menu
from udom.ui.views.sound import render_sound
from udom.ui.views.story import show_story
from udom.ui.views.win import render_win

STORY = (
    "Born in the flooded salt-vaults beneath Old Halcyon, Wanderer grew into a towering "
    "Brinehulk whose scarred, dense hide could shrug off the caustic harbor squalls. After "
    "salvaging a pre-collapse physics primer from a sunken observatory, they traded "
    "brute-force scavenging for the disciplined precision of an Atomist, learning to channel "
    "harnessed atomic arcs through custom-built copper coils."
)
THEMES = [
    ("The Phosphor Coast", "Radio townships trade scrip beneath glowing storms."),
    ("Frostbell Ossuary", "Bone cathedrals ring in the endless polar night."),
    ("Clockwork Delta", "Brass herons guard the locks of a drowned empire."),
]


TALK = [
    Line("npc", "A new face. What brings you to me?"),
    Line("hero", "Do you have any work for me?"),
    Line(
        "npc",
        "I do. Orin the Rad-Medic in Signal Bluff waits for a riot shield, and nobody dares to "
        "carry one down the Coastal Highway since the blockade. Bring it to him.",
    ),
    Line("note", "Quest from Caleb the Town Warden: bring a Riot Shield to Orin the Rad-Medic."),
]


QUESTS = [
    ("Heavy Crossbow", "Maren the Salvage Tech", "Chrome Wharf"),
    ("Riot Shield", "Caleb the Town Warden", "Signal Bluff"),
]


class _Snapshot(BufferScreen):
    """Keeps the first finished picture, because interactive views redraw after a key."""

    rows: list[str] | None = None

    def refresh(self) -> None:
        super().refresh()
        if self.rows is None:
            self.rows = self.render_text().split("\n")


def sample_world() -> tuple[InProcessRules, Any, BudgetManager]:
    rules = InProcessRules()
    state = new_game(
        rules,
        seed=123,
        offline_mode=False,
        world_concept={"name": "The Frostbell Ossuary", "tone": "grim"},
    )
    state.gm_conversation_id = "bd5caf99"
    state.gm_last_usage = {"input_tokens": 90_000, "output_tokens": 120}
    state.add_message("You see here: Oak Staff.")
    state.add_message("You pick up the Oak Staff.")
    state.add_message("You equip the Oak Staff (main_hand).")
    state.chronicle.append(
        {"turn": 1, "type": "discover", "summary": "Entered The Frostbell Ossuary."}
    )
    state.gm_chat_history = [
        {"turn": i, "role": "gm", "kind": "chat", "text": f"Past reply {i:02d}."}
        for i in range(1, 51)
    ]
    caps = {r: int(cfg["cap"]) for r, cfg in ROLE_DEFAULTS.items()}
    budget = BudgetManager(caps=caps, offline=False)
    for r in caps:
        budget.record(r, {"total_tokens": 1234})
    player = state.player()
    player.state["pending_stat_pts"] = 1
    player.state["pending_skill_pts"] = 2
    return rules, state, budget


def _with_quests(state: Any) -> Any:
    hero = state.player()
    for number, (item, to, place) in enumerate(QUESTS, 1):
        npc = state.entities.create("actor", to, "@", "white", pos=hero.pos)
        state.quests.append(
            {
                "id": number,
                "status": "open",
                "from": "Orin the Rad-Medic",
                "from_id": 0,
                "to": to,
                "to_id": npc.id,
                "place": place,
                "level": "",
                "item": item,
                "template": "none",
                "source": None,
            }
        )
    return state


def gallery() -> dict[str, Callable[[Screen], Any]]:
    """Return a drawing function for every full-screen view, by name."""
    rules, state, _ = sample_world()
    rdef = rules.define()
    busy = _with_quests(sample_world()[1])
    codex = Codex.from_game(rdef, rules.laws_metadata(), state.pantheon, state.codex_history)
    legends = [
        LegendEntry(
            run_id="run_1",
            seed=123,
            player_name="Torin",
            player_race="dwarf",
            player_class="fighter",
            world_name="The Frostbell Ossuary",
            turn=42,
            cause_of_death="Slain by Barrow Wight",
            highlights=["Rang the Glacier Bell"],
        )
    ]
    universes = [
        {
            "universe_id": "u1",
            "name": "The Phosphor Coast",
            "counts": {"creatures": 40, "items": 80, "maps": 3, "pictures": 21},
            "world_concept": {"premise": "Radio townships trade scrip beneath glowing storms."},
        }
    ]
    return {
        "backstory": lambda s: show_story(s, "The Phosphor Coast", STORY),
        "world themes": lambda s: render_genesis_theme_screen(s, THEMES),
        "saved universes": lambda s: render_universe_picker(s, universes),
        "race choice": lambda s: run_character_creation(s, rdef),
        "chronicle": lambda s: render_chronicle(s, state),
        "codex": lambda s: render_codex(s, codex),
        "dialog": lambda s: render_dialogue(
            s, state, Talk("Caleb the Town Warden", "Wanderer", list(TALK)), LineEditor()
        ),
        "dialog start": lambda s: render_dialogue(
            s, state, Talk("Caleb the Town Warden", "Wanderer", TALK[:1]), LineEditor()
        ),
        "quests": lambda s: render_quest_log(s, busy),
        "death": lambda s: render_death(s, state),
        "win": lambda s: render_win(s, state),
        "hall of legends": lambda s: render_legends(s, legends),
        "message log": lambda s: render_message_history(s, state),
        "sleep": lambda s: render_sleep(s, state, rdef),
        "mists": lambda s: render_mists(s, "The Old Mine", 3.0),
        "quick menu": lambda s: render_radial_menu(s),
        "help": lambda s: render_help(s),
        "sound": lambda s: render_sound(s, {"sound": SOUND_DEFAULTS}, None),
        "inventory": lambda s: render_inventory(
            s, state, rules_def=rdef, cursor=0, pane=ItemPane(rules)
        ),
        "character sheet": lambda s: render_character_sheet(s, state, rules),
    }


def snapshot(draw: Callable[[Screen], Any], width: int, height: int) -> list[str]:
    """Draw one view and return the rows of its first finished picture."""
    screen = _Snapshot(width, height, keys=["ENTER"] * 4)
    draw(screen)
    assert screen.rows is not None
    return screen.rows
