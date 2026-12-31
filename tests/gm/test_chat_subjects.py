"""Pictures in the GM chat follow what happens to their subjects (D-96)."""

from __future__ import annotations

import base64
import time
from typing import Any

import pytest
from tests.gm.test_illustrations import RDEF, RULES, _sheet, _state

from udom.engine.actions import pickup
from udom.engine.loot import drop_gold, take_from_floor
from udom.engine.save import deserialize_state, serialize_state
from udom.gm.chat import MAX_STORED_ILLUSTRATIONS, _append_chat
from udom.gm.illustrator import Illustrator
from udom.ui.art import slice_sheet
from udom.ui.views.gm_chat import _wrap_history

THUMB = slice_sheet(_sheet(1), 1)[0]


@pytest.fixture(autouse=True)
def _config(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))


def _add(state, name: str, kind: str = "actor", dx: int = 2) -> Any:
    lid, x, y = state.player().pos
    state.current_level().visible.add((x + dx, y))
    return state.entities.create(
        kind=kind, name=name, glyph="x", color="red", pos=(lid, x + dx, y)
    )


def _say(state, text: str, role: str = "gm", kind: str = "chat", **more: Any) -> dict[str, Any]:
    _append_chat(state, role, text, kind=kind, **more)
    return state.gm_chat_history[-1]


def _picture(state, name: str, **more: Any) -> dict[str, Any]:
    return _say(state, f"Illustration: {name}", kind="art", art=THUMB, **more)


def _row(lines, text: str) -> int:
    return next(i for i, line in enumerate(lines) if text in line.text)


def _art(tmp_path, *names: str) -> Illustrator:
    art = Illustrator(None, gallery_dir=tmp_path / "gal")
    art._gallery = {name: THUMB for name in names}
    return art


def test_picking_an_item_up_removes_only_its_picture(tmp_path) -> None:
    state = _state()
    shield = _add(state, "Rusted Shield", "item", dx=0)
    _say(state, "A shield lies here.", kind="narrator")
    taken = _picture(state, "Rusted Shield (+2 DV) (library: Old Shield)")
    other = _picture(state, "Healing Potion")
    texts = [m["text"] for m in state.gm_chat_history]

    assert pickup(state, state.player_id, shield.id).ok
    assert "art" not in taken and "art" in other
    assert [m["text"] for m in state.gm_chat_history] == texts

    # What is said about the pickup must not bring it back at once.
    art = _art(tmp_path, "rusted shield")
    state.gm_chat_history.clear()
    rdef = {**RDEF, "item_templates": [{"id": "s", "name": "Rusted Shield"}]}
    assert art.illustrate_mentions(state, rdef, "You took the Rusted Shield.") == []
    state.turn += 50
    assert art.illustrate_mentions(state, rdef, "Your Rusted Shield!") == ["rusted shield"]


def test_gold_loses_its_picture_too() -> None:
    state = _state()
    drop_gold(state, 12, state.player().pos, RDEF)
    entry = _picture(state, state.entities.at(*state.player().pos, kind="item")[0].name)
    take_from_floor(state, RDEF)
    assert "art" not in entry


def test_messages_about_a_creature_stand_beside_its_picture() -> None:
    state = _state()
    _add(state, "Nadia the Merchant")
    _say(state, "Nadia the Merchant appears nearby.", kind="narrator")
    portrait = _picture(state, "Nadia the Merchant")
    _say(state, "Rain falls.", kind="narrator")
    _picture(state, "Healing Potion")
    _say(state, "Sell my junk", "user")
    _say(state, "The merchant weighs your junk.")
    _say(state, "Sold 3 items to Nadia the Merchant.", kind="system")
    _say(state, "Wind howls.", kind="narrator")

    lines = _wrap_history(state, 120, art_rows=30)
    told = ["appears nearby", "Sell my junk", "The merchant weighs", "Sold 3 items"]
    rows = [_row(lines, text) for text in told]
    assert rows == list(range(rows[0], rows[0] + 4))
    assert all(lines[r].art for r in rows)
    foot = _row(lines, "  Nadia the Merchant")
    assert rows[-1] < foot and all(line.art for line in lines[rows[0] : foot + 1])
    # It stands where the newest of these messages was said.
    assert _row(lines, "Rain falls") < _row(lines, "Healing Potion") < rows[0]
    assert rows[-1] < _row(lines, "Wind howls")

    # A narrow chat has them above the picture.
    narrow = _wrap_history(state, 60, art_rows=30)
    rows = [_row(narrow, text) for text in told]
    assert rows == list(range(rows[0], rows[0] + 4))
    assert narrow[rows[-1] + 1].art and not narrow[rows[-1]].art

    # Once the picture has expired, everything is back in its order.
    for n in range(MAX_STORED_ILLUSTRATIONS):
        _picture(state, f"Thing {n}")
    assert "art" not in portrait
    lines = _wrap_history(state, 120, art_rows=30)
    assert _row(lines, "appears nearby") < _row(lines, "Rain falls") < _row(lines, "Sold 3")


def test_long_talk_starts_above_the_picture_and_stays_complete() -> None:
    state = _state()
    _add(state, "Cave Rat")
    _picture(state, "Cave Rat")
    words = [f"word{i}" for i in range(900)]
    for n in range(0, 900, 60):
        _say(state, " ".join(["Cave Rat", *words[n : n + 60]]))
    lines = _wrap_history(state, 120, art_rows=20)
    shown = " ".join(line.text for line in lines).split()
    assert [w for w in shown if w.startswith("word")] == words
    assert not lines[0].art and lines[-1].art
    assert all(len(line.text) < line.art_x for line in lines if line.art)


def test_the_grave_keeps_the_messages_of_the_dead_apart_from_a_namesake(tmp_path) -> None:
    state = _state()
    first = _add(state, "Cave Rat")
    met = _say(state, "Cave Rat enters sight.", kind="narrator", npc=first.id)
    picture = _picture(state, "Cave Rat")
    asked = _say(state, "attack the cave rat", "user")
    assert met["npc"] == picture["npc"] == asked["npc"] == first.id
    for n in range(9):
        _say(state, f"Filler {n}.")

    art = _art(tmp_path)
    art.show_graves(state, RDEF, show=True, always=True)
    state.player().state["kills"] = 1
    state.chronicle.append(
        {
            "type": "kill",
            "summary": "Wanderer slew Cave Rat.",
            "actors": [f"e:{state.player_id}", "tpl:rat", f"e:{first.id}"],
        }
    )
    state.entities.remove(first.id)
    art.show_graves(state, RDEF, show=True, always=True)
    grave = next(m for m in state.gm_chat_history if "art" in m)
    assert grave["text"] == "Illustration: Grave of Cave Rat" and grave["npc"] == first.id
    assert "art" not in picture
    assert _say(state, "The cave rat twitches no more.")["npc"] == first.id

    # A living one of the same name gets its own picture and messages.
    second = _add(state, "Cave Rat", dx=3)
    assert _say(state, "Cave Rat enters sight.", kind="narrator")["npc"] == second.id
    art._gallery["cave rat"] = THUMB
    art.illustrate_mentions(state, RDEF, "Cave Rat enters sight.")
    assert [m["npc"] for m in state.gm_chat_history if "art" in m] == [first.id, second.id]


def test_a_grave_disappears_after_two_turns_and_other_pictures_stay(tmp_path) -> None:
    state = _state()
    rat = _add(state, "Cave Rat")
    _add(state, "Bat", dx=3)
    met = _picture(state, "Cave Rat")
    other = _picture(state, "Bat")
    state.turn += 50  # A grave counts from the kill, also where a picture was there before.
    art = _art(tmp_path)
    art.illustrate_grave(state, RDEF, "Cave Rat", rat.id)
    grave = next(m for m in state.gm_chat_history if "Grave of" in m["text"])
    assert grave is met

    for left in (True, True, False):
        art.show_graves(state, RDEF, show=True, always=True)
        assert ("art" in grave) is left and "art" in other
        state.turn += 1
    assert grave["text"] == "Illustration: Grave of Cave Rat"


def test_a_real_kill_tells_who_died() -> None:
    from udom.engine.actions import handle_post_effects
    from udom.gm.narrator import latest_slain

    state = _state()
    rat = _add(state, "Cave Rat")
    rat.stats.update(hp=0.0, hp_max=5.0)
    handle_post_effects(state, RULES, state.player_id, [rat.id])
    assert latest_slain(state) == [("Cave Rat", rat.id)]


def test_a_name_inside_an_item_name_is_not_the_creature() -> None:
    state = _state()
    orc = _add(state, "Orc")
    _add(state, "Orc Blade", "item")
    assert "npc" not in _say(state, "An Orc Blade gleams.")
    assert _say(state, "The orc snarls.")["npc"] == orc.id


def test_a_long_chat_is_laid_out_quickly() -> None:
    state = _state()
    _add(state, "Cave Rat")
    _picture(state, "Cave Rat")
    for _ in range(50):
        _say(state, "Cave Rat " + "squeaks loudly " * 60)
    _wrap_history(state, 120, art_rows=20)
    start = time.perf_counter()
    _wrap_history(state, 120, art_rows=20)
    assert time.perf_counter() - start < 1.0


def _solid(w: int, h: int) -> dict[str, Any]:
    rgb = base64.b64encode(bytes([200, 40, 40]) * (w * h)).decode("ascii")
    return {"w": w, "h": h, "pixel_aspect": 1, "rgb": rgb}


def test_a_requested_picture_is_full_size(tmp_path) -> None:
    state = _state()
    art = _art(tmp_path)
    art._gallery = {"cave rat": _solid(40, 60), "wide map": _solid(110, 40)}

    def _size(art_rows: int = 40) -> tuple[int, int]:
        lines = _wrap_history(state, 120, art_rows=art_rows, beside_rows=15)
        rows = [line.art for line in lines if line.art]
        return max(sum(len(text) for text, _ in row) for row in rows), len(rows)

    assert art.show_look_picture(state, RDEF, "Cave Rat")
    # Without room for its full size, one that was not asked for stays small.
    assert _size() == (40, 30) and _size(22) == (20, 15)
    # Asking for it replaces the small one.
    art.request(state, RDEF, "Cave Rat")
    assert _size() == (40, 30) and _size(22) == (29, 22)
    assert len(state.gm_chat_history) == 1

    state.gm_chat_history.clear()
    art.request(state, RDEF, "Wide Map")
    assert _size() == (110, 20)


# --- The log in the chat (D-105) ---


def test_log_stands_beside_the_pictures_of_creatures_and_items() -> None:
    state = _state()
    rat = _add(state, "Cave Rat")
    _add(state, "Healing Potion", "item", dx=3)
    state.add_message("Cave Rat bites Hero for 2.", "danger")
    state.add_message("d20 17+3=20 vs 12", "math")
    state.add_message("You see here: Healing Potion.")
    _picture(state, "Cave Rat")
    _picture(state, "Healing Potion")
    state.add_message("Thunder rolls.")
    # A dead creature is gone before its loot is told.
    state.entities.remove(rat.id)
    state.add_message("Cave Rat drops 3 coins.")

    lines = _wrap_history(state, 120, art_rows=20, log=True)
    fight = [_row(lines, t) for t in ("bites Hero", "d20 17+3", "drops 3 coins")]
    assert fight == list(range(fight[0], fight[0] + 3))
    potion = _row(lines, "You see here")
    assert all(lines[r].art for r in (*fight, potion))
    assert potion < _row(lines, "Thunder rolls") < fight[0]
    assert not any("bites Hero" in line.text for line in _wrap_history(state, 120, art_rows=20))


def test_log_brings_an_expired_picture_back_with_its_past_messages(tmp_path) -> None:
    state = _state()
    rat = _add(state, "Cave Rat")
    state.add_message("Cave Rat comes into view.")
    old = _picture(state, "Cave Rat")
    for n in range(MAX_STORED_ILLUSTRATIONS):
        _picture(state, f"Thing {n}")
    assert "art" not in old
    art = _art(tmp_path, "cave rat")

    state.unread_messages = []
    state.add_message("Cave Rat bites Hero.")
    art.illustrate_log(state, RDEF)
    assert [m.get("npc") for m in state.gm_chat_history if "art" in m][-1] == rat.id
    lines = _wrap_history(state, 120, art_rows=20, log=True)
    first = _row(lines, "comes into view")
    assert _row(lines, "bites Hero") == first + 1 and lines[first].art

    # Its death must not bring the living creature back.
    del state.gm_chat_history[-1]["art"]
    state.entities.remove(rat.id)
    state.unread_messages = []
    state.add_message("Cave Rat falls!")
    art.illustrate_log(state, RDEF)
    assert not any("art" in m and m.get("npc") == rat.id for m in state.gm_chat_history)


def test_a_note_in_chat_and_log_is_shown_once() -> None:
    state = _state()
    state.add_message("You talk to Nadia.")
    _say(state, "You talk to Nadia.", kind="system")
    lines = _wrap_history(state, 120, log=True)
    assert sum("You talk to Nadia" in line.text for line in lines) == 1


def test_an_older_save_gets_order_and_subjects() -> None:
    state = _state()
    for other in state.entities.actors_on(state.current_level_id):
        if other.id != state.player_id:
            state.entities.remove(other.id)
    rat = _add(state, "Cave Rat")
    state.messages.clear()
    state.gm_chat_history.clear()
    state.turn = 1
    state.add_message("Cave Rat bites Hero.")
    state.turn = 2
    _say(state, "Take care.", kind="narrator")
    state.turn = 3
    state.add_message("Rain falls.")
    data = serialize_state(state)
    for entry in (*data["messages"], *data["gm_chat_history"]):
        for key in ("seq", "npc", "about", "item"):
            entry.pop(key, None)

    loaded = deserialize_state(data)
    assert [m.npc for m in loaded.messages] == [rat.id, None]
    lines = _wrap_history(loaded, 120, log=True)
    assert _row(lines, "bites Hero") < _row(lines, "Take care") < _row(lines, "Rain falls")
