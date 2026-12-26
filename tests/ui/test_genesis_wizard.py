"""Tests for Genesis wizard UI flows and D-20 content ceiling filter."""

from __future__ import annotations

from udom.ui.screen import BufferScreen
from udom.ui.views.genesis import SEED_THEMES, check_content_ceiling, run_genesis_wizard
from udom.ui.views.story import show_story


def test_wizard_seed_theme_and_tone() -> None:
    scr = BufferScreen(80, 25, keys=["b", "2", "1"])
    cfg = run_genesis_wizard(scr, default_seed=42)
    assert cfg.theme == SEED_THEMES[1][0]
    assert cfg.tone == "heroic"
    assert cfg.run_length == "short"
    assert not cfg.surprise
    assert cfg.seed == 42


def test_wizard_free_text_and_surprise() -> None:
    custom = list("Glass Desert")
    scr = BufferScreen(80, 25, keys=["t", *custom, "ENTER", "3", "2"])
    cfg = run_genesis_wizard(scr, default_seed=7)
    assert cfg.theme == "Glass Desert"
    assert cfg.tone == "grim"
    assert cfg.run_length == "standard"

    scr2 = BufferScreen(80, 25, keys=["r", "1", "3"])
    cfg2 = run_genesis_wizard(scr2, default_seed=99)
    assert cfg2.surprise is True
    assert cfg2.tone == "whimsical"
    assert cfg2.run_length == "long"
    assert cfg2.theme in {t[0] for t in SEED_THEMES}


def test_content_ceiling_filter() -> None:
    assert check_content_ceiling("A bleak kingdom of bone and iron.")[0] is True
    ok, reason = check_content_ceiling("An explicit sex dungeon.")
    assert ok is False and reason is not None


def test_every_listed_theme_can_be_picked() -> None:
    for i, (name, *_) in enumerate(SEED_THEMES):
        scr = BufferScreen(80, 25, keys=[chr(ord("a") + i), "1", "1"])
        assert run_genesis_wizard(scr, default_seed=1).theme == name


def test_long_story_is_shown_in_full() -> None:
    words = [f"word{i}" for i in range(400)]
    pages: list[str] = []

    class Recorder(BufferScreen):
        def get_key(self) -> str:
            pages.append(self.render_text())
            return "ENTER"

    show_story(Recorder(80, 25), "Mara", " ".join(words))
    assert len(pages) > 1
    assert [w for w in " ".join(pages).split() if w.startswith("word")] == words
    assert "begin" in pages[-1] and "begin" not in pages[0]
