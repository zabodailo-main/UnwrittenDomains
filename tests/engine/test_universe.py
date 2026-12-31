"""Tests for saving, listing, reusing, and picking Saved Universes."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest

from udom.cli import main as cli_main
from udom.engine.game import GameEngine, GameState, new_game
from udom.engine.universe import (
    apply_universe_maps,
    autosave_universe,
    delete_universe,
    find_universe,
    list_universes,
    prepare_universe_run,
    remake_universe_maps,
    save_universe,
)
from udom.gm.illustrator import Illustrator
from udom.gm.picture_library import PictureLibrary, write_json
from udom.rules.client import InProcessRules, load_rules
from udom.rules.laws import write_law_json
from udom.rules.manifest import build_manifest, write_manifest
from udom.ui.screen import BufferScreen
from udom.ui.themes import all_themes
from udom.ui.views.genesis import (
    render_genesis_theme_screen,
    render_universe_picker,
    roll_seed_themes,
    run_genesis_wizard,
)
from udom.ui.world_theme import register_world_themes


def _make_rules_dir(root: Path) -> Path:
    rdir = root / "rules" / "v1"
    laws_dir = rdir / "laws"
    laws_dir.mkdir(parents=True, exist_ok=True)
    law_data = {
        "id": "iron_tax",
        "title": "The Law of Iron Tax",
        "text": "Every blade demands its brine-forged toll.",
        "mechanics": "Casting an ability refunds 1 PP.",
        "great": False,
        "god": None,
        "rules": [
            {
                "hook": "ability",
                "priority": 50,
                "when": {"actor_stat": "int", "actor_stat_gte": 1},
                "effect": {"type": "heal", "who": "actor", "stat": "pp", "amount": 1},
            }
        ],
    }
    write_law_json(laws_dir, law_data)
    content = {
        "monster_templates": [
            {
                "id": "ash_crab",
                "name": "Ash Crab",
                "glyph": "c",
                "color": "red",
                "tags": ["beast"],
                "stats": {"hp": 18, "hp_max": 18, "attack": 4, "defense": 3, "xp_reward": 20},
                "desc": "armored cinder crab",
            }
        ],
        "item_templates": [
            {
                "id": "salt_blade",
                "name": "Salt Blade",
                "glyph": "/",
                "color": "cyan",
                "category": "weapon",
                "slot": "main_hand",
                "tags": ["weapon"],
                "stats": {"dmg_min": 4, "dmg_max": 8, "to_hit": 1, "value": 40},
                "desc": "brine-hardened saber",
            }
        ],
    }
    (rdir / "content.json").write_text(json.dumps(content, indent=2), encoding="utf-8")
    manifest = build_manifest(rdir, created_by="generated")
    write_manifest(rdir, manifest)
    return rdir


def test_save_and_reuse_universe_preserves_rules_maps_entities_and_pictures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    u_root = tmp_path / "data" / "udom" / "universes"
    g_root = tmp_path / "data" / "udom" / "gallery"
    g_root.mkdir(parents=True, exist_ok=True)

    rdir = _make_rules_dir(tmp_path / "orig_run")
    rules, _ = load_rules(rdir, is_stock=False, require_manifest=True)
    rdef = rules.define()
    state = new_game(
        rules,
        seed=4242,
        run_id="run_4242",
        world_concept={
            "name": "Iron Atoll",
            "tone": "grim",
            "premise": "Salt raiders rule submerged foundry towers.",
        },
        pantheon=[{"id": "keth", "name": "Keth of the Tide", "domain": "sea"}],
        rules_dir=str(rdir),
        offline_mode=False,
    )
    state.gm_lore = [{"turn": 5, "text": "The bells toll before each low tide."}]
    state.codex_history = [{"turn": 1, "type": "law", "name": "Iron Tax"}]
    lvl = state.current_level()
    # Mark fog-of-war explored so we verify it is cleared when reused.
    lvl.memory.add(0)
    # Place a damaged monster and a merchant carrying an item.
    crab = state.entities.create(
        "actor",
        "Ash Crab",
        "c",
        "red",
        pos=(lvl.id, 10, 10),
        template_id="ash_crab",
        stats={"hp": 3.0, "hp_max": 18.0},
    )
    merch = state.entities.create(
        "actor",
        "Otis the Trader",
        "@",
        "yellow",
        pos=(lvl.id, 12, 10),
        tags={"merchant", "npc"},
        faction="peaceful",
    )
    blade = state.entities.create(
        "item",
        "Salt Blade",
        "/",
        "cyan",
        template_id="salt_blade",
        stats={"dmg_min": 4.0, "dmg_max": 8.0, "value": 40.0},
    )
    merch.inventory.append(blade.id)
    # Add an item to the player's pack that MUST NOT leak into the universe snapshot.
    player = state.player()
    heirloom = state.entities.create(
        "item",
        "Hero Heirloom",
        "*",
        "magenta",
        template_id="salt_blade",
    )
    player.inventory.append(heirloom.id)

    # Save a picture into PictureLibrary and reference it by ID in run gallery.
    rgb = base64.b64encode(bytes([180, 60, 40] * 16)).decode("ascii")
    thumb = {"w": 4, "h": 4, "pixel_aspect": 1, "rgb": rgb}
    lib = PictureLibrary(g_root)
    pic_id = lib.add(thumb, {"name": "Ash Crab", "desc": "armored cinder crab", "key": "ash crab"})
    assert pic_id
    write_json(
        g_root / "run_4242.json",
        {"seed": 4242, "pictures": {"ash crab": pic_id}, "borrowed": {}},
    )

    saved = save_universe(
        state,
        rdef,
        name="Iron Atoll",
        universes_dir=u_root,
        gallery_dir=g_root,
    )
    assert saved["universe_id"] == "iron_atoll"
    assert saved["counts"]["laws"] == 1
    assert saved["counts"]["creatures"] >= 1
    assert saved["counts"]["items"] >= 1
    assert saved["counts"]["maps"] == len(state.levels)
    assert saved["counts"]["pictures"] == 1
    assert (Path(saved["path"]) / "rules" / "manifest.json").is_file()
    assert (Path(saved["path"]) / "maps.json").is_file()
    assert (Path(saved["path"]) / "gallery.json").is_file()

    # Listing & lookup by id, case-insensitive name, and unique prefix.
    listed = list_universes(u_root)
    assert len(listed) == 1 and listed[0]["universe_id"] == "iron_atoll"
    assert find_universe("iron_atoll", u_root) is not None
    assert find_universe("IRON ATOLL", u_root) is not None
    assert find_universe("iron", u_root) is not None

    # Disambiguation when a different run shares the same slug with a different display name.
    state_other = new_game(
        InProcessRules(), seed=9999, run_id="run_9999", world_concept={"name": "Other"}
    )
    saved_other = save_universe(
        state_other,
        InProcessRules().define(),
        name="Iron-Atoll!",
        universes_dir=u_root,
        gallery_dir=g_root,
    )
    assert saved_other["universe_id"] == "iron_atoll_9999"
    assert delete_universe("iron_atoll_9999", u_root) is True

    # Delete original library file to prove the universe gallery is self-contained & portable.
    fresh_gal = tmp_path / "fresh_gallery"
    fresh_gal.mkdir()
    u_meta, u_rules, u_rdir, warn = prepare_universe_run(
        saved["path"],
        tmp_path / "new_run",
        run_id="run_7777",
        gallery_dir=fresh_gal,
    )
    assert warn is None
    assert u_rdir is not None and Path(u_rdir).is_dir()
    new_state = new_game(
        u_rules,
        seed=int(u_meta["seed"]),
        run_id="run_7777",
        race_id="human",
        class_id="fighter",
        player_name="NewHero",
        world_concept=u_meta["world_concept"],
        pantheon=u_meta["pantheon"],
        rules_dir=u_rdir,
        offline_mode=True,
    )
    apply_universe_maps(new_state, saved["path"], u_rules.define())

    # Fresh hero, old fog-of-war cleared (only fresh starting FOV remembered),
    # preserved lore, restored HP, remapped merchant inventory.
    assert new_state.player().name == "NewHero"
    assert 0 not in new_state.current_level().memory
    assert new_state.gm_lore == state.gm_lore
    assert new_state.codex_history == state.codex_history
    names = {e.name for e in new_state.entities.all()}
    assert "Ash Crab" in names
    assert "Otis the Trader" in names
    assert "Hero Heirloom" not in names
    new_crab = next(e for e in new_state.entities.all() if e.name == "Ash Crab")
    assert new_crab.stats["hp"] == new_crab.stats["hp_max"] == 18.0
    assert new_crab.id != crab.id or new_crab.pos == (lvl.id, 10, 10)
    new_merch = next(e for e in new_state.entities.all() if e.name == "Otis the Trader")
    assert [new_state.entities.require(i).name for i in new_merch.inventory] == ["Salt Blade"]

    # Restored picture loads immediately into Illustrator without needing the old library.
    ill = Illustrator(gallery_dir=fresh_gal)
    found = ill.peek_picture(new_state, u_rules.define(), ["Ash Crab"])
    assert found is not None and found[1] == "Ash Crab"
    assert found[0]["w"] == 4 and found[0]["h"] == 4 and found[0].get("img")


def test_genesis_picker_ingame_hotkey_and_cli_universes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    u_root = tmp_path / "data" / "udom" / "universes"
    g_root = tmp_path / "data" / "udom" / "gallery"
    g_root.mkdir(parents=True, exist_ok=True)

    # Empty CLI listing.
    assert cli_main(["--universes"]) == 0
    assert "No saved universes yet" in capsys.readouterr().out

    # Save via in-game 'U' hotkey.
    rules = InProcessRules()
    state = new_game(
        rules,
        seed=123,
        run_id="run_123",
        world_concept={"name": "Glass Spires", "tone": "heroic", "premise": "Mirrors remember."},
    )
    keys = [*list("Glass Spires"), "ENTER"]
    scr = BufferScreen(80, 25, keys=keys)
    eng = GameEngine(state, rules, scr)
    eng.illustrator._gallery_dir = g_root
    assert eng.handle_player_key("U") == 0
    assert "Saved universe 'Glass Spires'" in state.messages[-1].text

    # CLI listing now shows the saved universe.
    assert cli_main(["--universes"]) == 0
    out = capsys.readouterr().out
    assert "glass_spires" in out and "Glass Spires" in out

    # Genesis theme screen & picker render cleanly at 80x25 and 106x30.
    universes = list_universes(u_root)
    from udom.engine.rng import Rng

    themes = roll_seed_themes(Rng(123), 8)
    for w, h in ((80, 25), (106, 30)):
        s_gen = BufferScreen(w, h)
        render_genesis_theme_screen(s_gen, themes, has_ai=True, saved_universes=len(universes))
        assert "s) Load a saved universe (1 saved)" in s_gen.render_text()
        for y in range(1, h - 2):
            assert s_gen._cells[y][w - 1].ch in ".:*+┃│· "
        s_pick = BufferScreen(w, h)
        render_universe_picker(s_pick, universes, allow_stock=True)
        assert "Glass Spires" in s_pick.render_text()
        assert "Mirrors remember." in s_pick.render_text()
        for y in range(1, h - 2):
            assert s_pick._cells[y][w - 1].ch in ".:*+┃│· "

    # Pressing 's' in Genesis wizard picks the saved universe immediately.
    wiz_scr = BufferScreen(80, 25, keys=["s", "a"])
    gcfg = run_genesis_wizard(wiz_scr, default_seed=555, universes=universes)
    assert gcfg.universe_id == "glass_spires"
    assert gcfg.theme == "Glass Spires"
    assert gcfg.seed == 123


def test_autosave_keeps_other_runs_and_the_theme_survives_a_manual_save(tmp_path: Path) -> None:
    dirs = {"universes_dir": tmp_path / "universes", "gallery_dir": tmp_path / "gallery"}
    rules = InProcessRules()

    def world(run: int) -> GameState:
        return new_game(rules, seed=run, run_id=f"run_{run}", world_concept={"name": "Reef"})

    looks = [{"name": f"Look {i}", "colors": {"red": "#ff3030"}} for i in range(3)]
    states = [world(1), world(2), world(3)]
    ids = []
    try:
        for state, look in zip(states, looks, strict=True):
            meta = autosave_universe(state, rules.define(), look, **dirs)
            assert meta is not None and meta["local_only"] is True
            state.world_concept["source_universe_id"] = meta["universe_id"]
            ids.append(meta["universe_id"])
        assert ids == ["reef", "reef_2", "reef_3"]
        assert {f"world:{uid}" for uid in ids} <= set(all_themes())
        again = autosave_universe(states[1], rules.define(), looks[1], **dirs)
        assert again is not None and again["universe_id"] == ids[1]

        # The player's own save goes to the universe of this run and may be shared.
        saved = save_universe(states[1], rules.define(), **dirs)
        assert saved["universe_id"] == "reef_2" and "local_only" not in saved
        assert saved["visual_theme"] == looks[1]
        renamed = save_universe(states[1], rules.define(), name="Deep Reef", **dirs)
        assert renamed["universe_id"] == "deep_reef" and renamed["visual_theme"] == looks[1]
        first = find_universe("reef", dirs["universes_dir"])
        assert first is not None and first["source_run_id"] == "run_1"
    finally:
        register_world_themes([])


def test_autosave_failure_does_not_stop_the_game(tmp_path: Path) -> None:
    blocked = tmp_path / "file"
    blocked.write_text("", encoding="utf-8")
    rules = InProcessRules()
    state = new_game(rules, seed=1, run_id="run_1", world_concept={"name": "Reef"})
    assert autosave_universe(state, rules.define(), None, universes_dir=blocked) is None


def test_a_saved_universe_can_get_new_maps_and_keeps_everything_else(tmp_path: Path) -> None:
    dirs = {"universes_dir": tmp_path / "universes", "gallery_dir": tmp_path / "gallery"}
    r_dir = _make_rules_dir(tmp_path)
    rules, _ = load_rules(r_dir, is_stock=False, require_manifest=True)
    state = new_game(
        rules, seed=5, run_id="run_5", world_concept={"name": "Reef"}, rules_dir=str(r_dir)
    )
    assert state.overworld is not None
    state.overworld.layout = 1
    save_universe(state, rules.define(), **dirs)
    u_dir = dirs["universes_dir"] / "reef"
    kept = {p: p.read_bytes() for p in (u_dir / "rules").rglob("*") if p.is_file()}
    old = json.loads((u_dir / "maps.json").read_text())

    land = {"water": "much", "mountains": "little", "climate": "wet"}
    remade = remake_universe_maps("Reef", 77, land=land, universes_dir=dirs["universes_dir"])
    assert remade["universe_id"] == "reef" and remade["source_run_id"] == "run_5"
    new = json.loads((u_dir / "maps.json").read_text())
    assert new["overworld"]["layout"] == 2 and new["levels"] != old["levels"]
    assert not any("player" in e.get("tags", ()) for e in new["entities"])
    assert kept == {p: p.read_bytes() for p in (u_dir / "rules").rglob("*") if p.is_file()}
    assert json.loads((u_dir / "gallery.json").read_text())["seed"] == 77

    meta, new_rules, _, _ = prepare_universe_run(
        u_dir, tmp_path / "run", run_id="run_6", gallery_dir=dirs["gallery_dir"]
    )
    assert meta["world_concept"]["land"] == land
    replay = new_game(new_rules, seed=meta["seed"], run_id="run_6")
    apply_universe_maps(replay, u_dir, new_rules.define())
    level = replay.current_level()
    copy, saved = {**level.to_dict(), "memory": ""}, new["levels"]["ow:0,0"]
    # People get new numbers in the run, and the entrances know them.
    traders = [ex.pop("merchant") for ex in copy["exits"] if "merchant" in ex]
    assert len(traders) == len([ex.pop("merchant") for ex in saved["exits"] if "merchant" in ex])
    assert traders and all("merchant" in replay.entities.require(t).tags for t in traders)
    assert copy == saved
    assert replay.player().pos == (level.id, *level.crossroads)

    with pytest.raises(ValueError, match="no saved universe"):
        remake_universe_maps("Atlantis", 1, universes_dir=dirs["universes_dir"])
