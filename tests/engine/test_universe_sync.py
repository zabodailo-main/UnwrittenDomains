"""Tests for git-backed UniverseSync (local bare remote) and live Genesis picking."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from udom.engine.game import new_game
from udom.engine.universe import list_universes, prepare_universe_run, save_universe
from udom.engine.universe_sync import UniverseSync
from udom.rules.client import InProcessRules, load_rules
from udom.rules.laws import write_law_json
from udom.rules.manifest import build_manifest, write_manifest
from udom.ui.screen import BufferScreen
from udom.ui.views.genesis import (
    render_genesis_theme_screen,
    render_universe_picker,
    roll_seed_themes,
    run_genesis_wizard,
)


def _bare_remote(tmp_path: Path) -> str:
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
    return str(remote)


def _make_rules_dir(root: Path, law_id: str) -> Path:
    rdir = root / "rules" / "v1"
    laws_dir = rdir / "laws"
    laws_dir.mkdir(parents=True, exist_ok=True)
    write_law_json(
        laws_dir,
        {
            "id": law_id,
            "title": f"Law of {law_id}",
            "text": "Ancient decree.",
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
        },
    )
    (rdir / "content.json").write_text(json.dumps({}), encoding="utf-8")
    write_manifest(rdir, build_manifest(rdir, created_by="generated"))
    return rdir


def test_universe_sync_roundtrip_and_conflict_preservation(tmp_path: Path) -> None:
    remote = _bare_remote(tmp_path)
    dir_a = tmp_path / "machine_a" / "universes"
    dir_b = tmp_path / "machine_b" / "universes"
    gal_a = tmp_path / "machine_a" / "gallery"
    gal_b = tmp_path / "machine_b" / "gallery"
    gal_a.mkdir(parents=True)
    gal_b.mkdir(parents=True)

    # Machine A saves a universe with custom law, maps, and lore, then pushes to git.
    rdir_a = _make_rules_dir(tmp_path / "run_a", "salt_oath")
    rules_a, _ = load_rules(rdir_a, is_stock=False, require_manifest=True)
    state_a = new_game(
        rules_a,
        seed=101,
        run_id="run_101",
        world_concept={"name": "Salt Reef", "tone": "grim", "premise": "Brine towers."},
        rules_dir=str(rdir_a),
        offline_mode=False,
    )
    save_universe(
        state_a, rules_a.define(), name="Salt Reef", universes_dir=dir_a, gallery_dir=gal_a
    )

    sync_a = UniverseSync(dir_a, remote, share=True)
    sync_a.run()
    assert sync_a.status == "up to date", sync_a.status

    # Machine B downloads Salt Reef from the bare remote and prepares a runnable game from it.
    sync_b = UniverseSync(dir_b, remote, share=True)
    sync_b.run()
    assert sync_b.status == "up to date", sync_b.status
    assert sync_b.take_changed() is True
    found_b = list_universes(dir_b)
    assert [u["universe_id"] for u in found_b] == ["salt_reef"]
    assert (Path(found_b[0]["path"]) / "rules" / "laws" / "law_salt_oath.json").is_file()
    meta, u_rules, _, warn = prepare_universe_run(
        found_b[0]["path"], tmp_path / "run_b_play", run_id="run_b_1", gallery_dir=gal_b
    )
    assert warn is None and meta["name"] == "Salt Reef"
    assert u_rules is not None

    # Machine A updates the SAME run (newer saved_at) and pushes.
    state_a.gm_lore = [{"turn": 2, "text": "Updated lore."}]
    saved_a2 = save_universe(
        state_a, rules_a.define(), name="Salt Reef", universes_dir=dir_a, gallery_dir=gal_a
    )
    meta_a2_path = Path(saved_a2["path"]) / "universe.json"
    meta_a2 = json.loads(meta_a2_path.read_text(encoding="utf-8"))
    meta_a2["saved_at"] = "2099-01-01T00:00:00+00:00"
    meta_a2_path.write_text(json.dumps(meta_a2, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    sync_a.run()
    assert sync_a.status == "up to date"

    # Machine B independently saves a DIFFERENT run colliding on the same slug 'salt_reef'.
    state_b_conflict = new_game(
        InProcessRules(),
        seed=202,
        run_id="run_202",
        world_concept={"name": "Salt Reef", "tone": "heroic", "premise": "B version."},
    )
    save_universe(
        state_b_conflict,
        InProcessRules().define(),
        name="Salt Reef",
        universes_dir=dir_b,
        gallery_dir=gal_b,
    )
    sync_b.run()
    assert sync_b.status == "up to date", sync_b.status

    # Both universes must survive: remote 'salt_reef' + re-homed local 'salt_reef_202'!
    sync_a.run()
    ids_a = {u["universe_id"] for u in list_universes(dir_a)}
    ids_b = {u["universe_id"] for u in list_universes(dir_b)}
    assert ids_a == ids_b == {"salt_reef", "salt_reef_202"}
    remote_meta = json.loads((dir_a / "salt_reef" / "universe.json").read_text(encoding="utf-8"))
    assert remote_meta["gm_lore"] == [{"turn": 2, "text": "Updated lore."}]


def test_genesis_wizard_shows_syncing_and_picks_live_universe() -> None:
    from udom.engine.rng import Rng

    state = {"items": [], "status": "syncing", "synced": False}
    sample = {
        "universe_id": "cloud_citadel",
        "name": "Cloud Citadel",
        "seed": 888,
        "world_concept": {"tone": "heroic", "premise": "Towers moored to thunder."},
        "counts": {"creatures": 10, "items": 12, "maps": 3, "pictures": 7},
    }

    def _on_sync() -> None:
        state["synced"] = True
        state["items"] = [sample]
        state["status"] = "up to date"

    # Pressing 's' while syncing opens picker; pressing 's' syncs; pressing 'a' picks it!
    scr = BufferScreen(80, 25, keys=["s", "s", "a"])
    gcfg = run_genesis_wizard(
        scr,
        default_seed=99,
        universes=[],
        refresh_universes=lambda: list(state["items"]),
        sync_status=lambda: str(state["status"]),
        on_sync=_on_sync,
    )
    assert state["synced"] is True
    assert gcfg.universe_id == "cloud_citadel"
    assert gcfg.theme == "Cloud Citadel"
    assert gcfg.seed == 888

    # Aesthetics check when syncing with 0 universes and when showing synced list.
    themes = roll_seed_themes(Rng(99), 8)
    for w, h in ((80, 25), (106, 30)):
        s_gen = BufferScreen(w, h)
        render_genesis_theme_screen(
            s_gen, themes, has_ai=True, saved_universes=0, sync_label="syncing"
        )
        assert "s) Load a saved universe (syncing)" in s_gen.render_text()
        for y in range(1, h - 2):
            assert s_gen._cells[y][w - 1].ch in ".:*+"
        s_pick = BufferScreen(w, h)
        render_universe_picker(
            s_pick, [sample], allow_stock=True, sync_label="up to date", has_sync=True
        )
        assert "Cloud Citadel" in s_pick.render_text()
        assert "[s] sync git" in s_pick.row_text(h - 1)
        for y in range(1, h - 2):
            assert s_pick._cells[y][w - 1].ch in ".:*+"


def test_autosaved_universes_are_shared_only_after_a_manual_save(tmp_path: Path) -> None:
    remote = _bare_remote(tmp_path)
    rules = InProcessRules()

    def save(machine: str, run: int, autosave: bool) -> dict[str, object]:
        state = new_game(rules, seed=run, run_id=f"run_{run}", world_concept={"name": "Reef"})
        root = tmp_path / machine
        return save_universe(
            state,
            rules.define(),
            universes_dir=root / "universes",
            gallery_dir=root / "gallery",
            autosave=autosave,
        )

    def shared() -> set[str]:
        proc = subprocess.run(
            ["git", f"--git-dir={remote}", "ls-tree", "--name-only", "universes"],
            capture_output=True,
            text=True,
        )
        return set(proc.stdout.split())

    sync_a = UniverseSync(tmp_path / "a" / "universes", remote)
    sync_b = UniverseSync(tmp_path / "b" / "universes", remote)
    save("a", 1, autosave=True)
    sync_a.run()
    assert shared() == set()

    # B's universe takes the name, so A's private one moves aside and stays private.
    save("b", 2, autosave=False)
    sync_b.run()
    assert sync_b.status == "up to date", sync_b.status
    sync_a.run()
    assert shared() == {"reef"}
    local = {u["universe_id"]: u for u in list_universes(tmp_path / "a" / "universes")}
    assert set(local) == {"reef", "reef_1"} and local["reef_1"]["local_only"] is True

    state = new_game(
        rules,
        seed=1,
        run_id="run_1",
        world_concept={"name": "Reef", "source_universe_id": "reef_1"},
    )
    save_universe(
        state,
        rules.define(),
        universes_dir=tmp_path / "a" / "universes",
        gallery_dir=tmp_path / "a" / "gallery",
    )
    sync_a.run()
    assert shared() == {"reef", "reef_1"}
