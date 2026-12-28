"""New-world Genesis wizard UI and D-20 content ceiling post-filter."""

from __future__ import annotations

import asyncio
import re
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from udom.ai.prompts import render_prompt
from udom.ai.provider import AIRequest
from udom.engine.rng import Rng
from udom.ui.screen import Screen
from udom.ui.views.frame import render_fairy_frame, wait_animated_key
from udom.ui.views.status import format_hint_bar

if TYPE_CHECKING:
    from udom.ai.budget import BudgetManager
    from udom.ai.provider import AIProvider

SURPRISE_THEME = "Unwritten Surprise"
_SPINNER = "|/-\\"
_MAX_THEME_NAME = 22
_MAX_THEME_DESC = 45
_MAX_AI_DESC = 52

# Retained as a backward-compatible sample pool (e.g. loading-art selector tests).
SEED_THEMES: tuple[tuple[str, str], ...] = (
    ("Drowned Kingdom", "Sunken spires, salt cults, and tide-bound oaths."),
    ("Clockwork Theocracy", "Brass saints, debt-ledgers, and winding moons."),
    ("Ashen Steppe", "Nomads riding cinder winds beneath cracked bells."),
    ("Fungal Underdark", "Luminous spores, silent mycelium, and blind kings."),
    ("Frozen Necropolis", "Frostbound tombs where names keep the dead warm."),
    ("Sky-Archipelago", "Chain-linked islands above an endless storm abyss."),
    ("Dying Sun", "Amber twilight where shadows bargain for warmth."),
    ("Feral Gods", "Overgrown shrines and beasts older than speech."),
)

# Multi-genre combinatorial pools (each name <= 22 chars, each desc <= 45 chars).
_THEME_PREFIXES: tuple[tuple[str, str], ...] = (
    ("Sunken", "Tidal ruin"),
    ("Neon", "Rain-slick neon"),
    ("Bone", "Carved marrow"),
    ("Brass", "Ticking brass"),
    ("Salt", "Brine-scoured"),
    ("Ash", "Cinder-swept"),
    ("Glass", "Prismatic shard"),
    ("Coral", "Living reef"),
    ("Iron", "Rusted steel"),
    ("Velvet", "Velvet smoke"),
    ("Spore", "Glowing hyphae"),
    ("Frost", "Rim-lit ice"),
    ("Amber", "Honeyed dusk"),
    ("Cinder", "Smoldering sky"),
    ("Tidal", "Rising surf"),
    ("Void", "Starless drift"),
    ("Dust", "Alkali flat"),
    ("Silk", "Woven moth-silk"),
    ("Rust", "Oxide vaults"),
    ("Gilded", "Gilded spire"),
    ("Hollow", "Echoing vault"),
    ("Mire", "Mist-fed bog"),
    ("Solar", "Blinding flare"),
    ("Echo", "Ghostly chorus"),
    ("Quartz", "Singing crystal"),
    ("Storm", "Gale-lashed"),
    ("Chalk", "White cliff"),
    ("Obsidian", "Black glass"),
)

_THEME_REALMS: tuple[str, ...] = (
    "Archipelago",
    "Theocracy",
    "Railways",
    "Frontier",
    "Atoll",
    "Citadel",
    "Republic",
    "Wastes",
    "Monastery",
    "Bazaar",
    "Station",
    "Catacombs",
    "Empire",
    "Colony",
    "Sanctum",
    "Steppe",
    "Harbor",
    "Archive",
    "Foundry",
    "Canyon",
    "Spires",
    "Canopy",
    "Orchard",
    "Barge",
)

_THEME_HOOKS: tuple[str, ...] = (
    "where debts bind the dead",
    "where memories mint coin",
    "where rain rewrites oaths",
    "where shadows buy warmth",
    "where maps eat their ink",
    "where gods rent bodies",
    "where silence costs blood",
    "where stars fall as ore",
    "where bells wake sleepers",
    "where names hold heat",
    "where rust eats courage",
    "where salt seals treaties",
    "where clocks judge souls",
    "where dust hides engines",
    "where roots remember wars",
    "where ghosts audit taxes",
    "where light is rationed",
    "where tides erase borders",
    "where glass traps voices",
    "where ash breeds prophets",
    "where iron fears the moon",
    "where dreams pay tariffs",
    "where beasts rule courts",
    "where storms grant titles",
    "where bone grows like oak",
    "where fog trades secrets",
    "where echoes testify",
    "where ink bleeds power",
)

TONES: tuple[str, ...] = ("whimsical", "heroic", "grim")
RUN_LENGTHS: tuple[str, ...] = ("short", "standard", "long")

_FLAGGED_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(nsfw|explicit\s+sex|erotic|pornograph\w*)\b", re.IGNORECASE),
    re.compile(r"\b(sexual\s+assault|rape)\b", re.IGNORECASE),
)


@dataclass(frozen=True)
class GenesisConfig:
    """Player selections driving world genesis."""

    theme: str
    tone: str = "grim"
    run_length: str = "standard"
    seed: int = 1
    surprise: bool = False
    universe_id: str | None = None


def check_content_ceiling(text: str) -> tuple[bool, str | None]:
    """Lightweight D-20 post-filter rejecting disallowed explicit themes."""
    for pat in _FLAGGED_PATTERNS:
        m = pat.search(text)
        if m is not None:
            return False, f"content_filter_match:{m.group(0).lower()}"
    return True, None


def roll_seed_themes(
    rng: Rng,
    count: int = 8,
    *,
    exclude: set[str] | None = None,
) -> list[tuple[str, str]]:
    """Deterministically roll ``count`` fresh multi-genre ``(name, desc)`` seed themes."""
    blocked = {name.strip().lower() for name in (exclude or ()) if name}
    prefixes = list(_THEME_PREFIXES)
    realms = list(_THEME_REALMS)
    hooks = list(_THEME_HOOKS)
    rng.shuffle(prefixes)
    rng.shuffle(realms)
    rng.shuffle(hooks)

    picked: list[tuple[str, str]] = []
    seen_local: set[str] = set()
    used_p: set[str] = set()
    used_r: set[str] = set()
    used_h: set[str] = set()

    for p_idx, (prefix, imagery) in enumerate(prefixes):
        if len(picked) >= count:
            break
        realm = realms[p_idx % len(realms)]
        hook = hooks[p_idx % len(hooks)]
        name = f"{prefix} {realm}"[:_MAX_THEME_NAME]
        low = name.lower()
        if low in blocked or low in seen_local:
            continue
        desc = f"{imagery}, {hook}."
        if len(desc) > _MAX_THEME_DESC:
            desc = desc[: _MAX_THEME_DESC - 1].rstrip(" ,") + "."
        picked.append((name, desc))
        seen_local.add(low)
        used_p.add(prefix)
        used_r.add(realm)
        used_h.add(hook)

    # Second pass if exclusions blocked first-pass pairings.
    if len(picked) < count:
        for prefix, imagery in prefixes:
            if len(picked) >= count:
                break
            if prefix in used_p and len(used_p) < len(prefixes):
                continue
            for realm in realms:
                name = f"{prefix} {realm}"[:_MAX_THEME_NAME]
                low = name.lower()
                if low in blocked or low in seen_local:
                    continue
                if realm in used_r and len(used_r) < len(realms):
                    continue
                hook = next(
                    (h for h in hooks if h not in used_h),
                    hooks[len(picked) % len(hooks)],
                )
                desc = f"{imagery}, {hook}."
                if len(desc) > _MAX_THEME_DESC:
                    desc = desc[: _MAX_THEME_DESC - 1].rstrip(" ,") + "."
                picked.append((name, desc))
                seen_local.add(low)
                used_p.add(prefix)
                used_r.add(realm)
                used_h.add(hook)
                break

    # Final safety net if nearly everything is excluded.
    if len(picked) < count:
        for name, desc in SEED_THEMES:
            if len(picked) >= count:
                break
            low = name.lower()
            if low in seen_local:
                continue
            picked.append((name[:_MAX_THEME_NAME], desc[:_MAX_THEME_DESC]))
            seen_local.add(low)
    return picked[:count]


def render_genesis_theme_screen(
    screen: Screen,
    themes: list[tuple[str, str]],
    *,
    tick: int = 0,
    has_ai: bool = False,
    ai_generated: bool = False,
    status_note: str = "",
    saved_universes: int = 0,
    sync_label: str = "",
) -> None:
    """Render the Genesis seed-theme selector inside an animated fairy frame."""
    show_u = saved_universes > 0 or bool(sync_label)
    hints = ["[a-h] pick", "[t] custom", "[r] surprise", "[n] reroll"]
    if has_ai:
        hints.append("[i] AI ideas")
    if show_u:
        hints.append("[u] universe")
    hints.append("[ENTER] a")

    box = render_fairy_frame(
        screen,
        "Unwritten Domains — Genesis",
        tick=tick,
        motif="portal",
        accent="yellow",
        show_crest=(screen.height >= 25),
        footer=format_hint_bar(tuple(hints), screen.width),
    )
    prompt = "Choose the seed theme for your unwritten world:"
    screen.put(box.left, box.top, prompt[: box.width], "grey")
    if ai_generated and len(prompt) + 5 <= box.width:
        screen.put(box.left + len(prompt) + 1, box.top, "[AI]", "green", bold=True)

    for idx, (name, desc) in enumerate(themes[:8]):
        ch = chr(ord("a") + idx)
        line = f"{ch}) {name:<22} — {desc}"
        screen.put(box.left + 1, box.top + 2 + idx, line[: box.width - 1], "white")

    extra_y = box.top + 3 + min(len(themes), 8)
    screen.put(box.left + 1, extra_y, "t) Type your own theme"[: box.width - 1], "cyan")
    screen.put(
        box.left + 1,
        extra_y + 1,
        "r) Surprise me — invent an unwritten world"[: box.width - 1],
        "magenta",
    )
    screen.put(box.left + 1, extra_y + 2, "n) Reroll 8 fresh themes"[: box.width - 1], "yellow")
    next_y = extra_y + 3
    if has_ai and next_y < box.top + box.height:
        screen.put(
            box.left + 1,
            next_y,
            "i) Imagine 8 new themes with AI"[: box.width - 1],
            "green",
        )
        next_y += 1
    if show_u and next_y < box.top + box.height:
        if saved_universes > 0:
            u_line = f"u) Load a saved universe ({saved_universes} saved)"
            if sync_label == "syncing" and len(u_line) + 10 <= box.width - 1:
                u_line += " [syncing]"
        else:
            u_line = f"u) Load a saved universe ({sync_label})"
        screen.put(
            box.left + 1,
            next_y,
            u_line[: box.width - 1],
            "cyan",
            bold=True,
        )
        next_y += 1

    if status_note:
        note_y = min(box.top + box.height - 1, next_y + 1)
        if note_y >= box.top:
            screen.put(box.left + 1, note_y, status_note[: box.width - 1], "cyan")
    screen.refresh()


def render_universe_picker(
    screen: Screen,
    universes: Sequence[dict[str, Any]],
    *,
    cursor: int = 0,
    allow_stock: bool = False,
    sync_label: str = "",
    has_sync: bool = False,
    tick: int = 0,
) -> None:
    """Render the saved-universe selector inside an animated fairy frame."""
    hints = ["[a-z/ENTER] load", "[UP/DOWN] move"]
    if has_sync:
        hints.append("[s] sync git")
    if allow_stock:
        hints.append("[n] new offline")
    hints.append("[ESC] cancel")
    box = render_fairy_frame(
        screen,
        "Saved Universes",
        tick=tick,
        motif="portal",
        accent="cyan",
        show_crest=(screen.height >= 26),
        footer=format_hint_bar(tuple(hints), screen.width),
    )
    head = "Choose a saved universe to explore with a fresh hero:"
    screen.put(box.left, box.top, head[: box.width], "grey")
    if sync_label and len(head) + 3 < box.width:
        s_txt = f"Git: {sync_label}"
        sx = box.left + box.width - len(s_txt)
        if sx > box.left + len(head) + 1:
            screen.put(sx, box.top, s_txt, "green" if sync_label == "up to date" else "cyan")
    elif sync_label and box.height > 3:
        screen.put(box.left, box.top + 1, f"Git sync: {sync_label}"[: box.width], "cyan")

    list_top = box.top + 2
    reserve_bottom = 4 if allow_stock else 3
    list_h = max(1, box.height - 2 - reserve_bottom)

    if not universes:
        msg = (
            "Syncing saved universes from git..."
            if sync_label == "syncing"
            else "No saved universes yet. Press [U] in-game to save a world."
        )
        screen.put(box.left + 1, list_top, msg[: box.width - 1], "grey")
        if allow_stock:
            new_y = box.top + box.height - 1
            screen.put(
                box.left + 1,
                new_y,
                "n) New offline world (The Old Law)"[: box.width - 1],
                "green",
            )
        screen.refresh()
        return

    first = max(0, cursor - list_h + 1)
    for row_i, u in enumerate(universes[first : first + list_h]):
        idx = first + row_i
        ch = chr(ord("a") + idx) if idx < 26 else " "
        counts = u.get("counts") if isinstance(u.get("counts"), dict) else {}
        wc = u.get("world_concept") if isinstance(u.get("world_concept"), dict) else {}
        tone = str(wc.get("tone", "")).strip()
        tone_tag = f" [{tone}]" if tone else ""
        summary = (
            f"{counts.get('creatures', 0)} foes, {counts.get('items', 0)} items, "
            f"{counts.get('maps', 0)} maps, {counts.get('pictures', 0)} pics"
        )
        line = f"{ch}) {u.get('name', u.get('universe_id'))}{tone_tag} — {summary}"
        here = idx == cursor
        y = list_top + row_i
        screen.put(
            box.left + 1,
            y,
            line[: box.width - 1],
            "yellow" if here else "white",
            bold=here,
        )
        if here:
            screen.put(box.left, y, ">*"[tick % 2], "yellow", bold=True)

    sel = universes[max(0, min(cursor, len(universes) - 1))]
    wc = sel.get("world_concept") if isinstance(sel.get("world_concept"), dict) else {}
    premise = str(wc.get("premise") or wc.get("tagline") or "").strip()
    info_y = min(box.top + box.height - (2 if allow_stock else 1), list_top + list_h + 1)
    if premise and info_y < box.top + box.height:
        screen.put(box.left + 1, info_y, premise[: box.width - 1], "grey")
    if allow_stock:
        new_y = box.top + box.height - 1
        screen.put(
            box.left + 1,
            new_y,
            "n) New offline world (The Old Law)"[: box.width - 1],
            "green",
        )
    screen.refresh()


def pick_universe(
    screen: Screen,
    universes: Sequence[dict[str, Any]],
    *,
    allow_stock: bool = False,
    tick: int = 0,
    refresh: Callable[[], list[dict[str, Any]]] | None = None,
    sync_status: Callable[[], str] | None = None,
    on_sync: Callable[[], None] | None = None,
) -> tuple[str | None, int]:
    """Interactively pick a saved universe. Returns ``(universe_id_or_none, tick)``."""
    cur_list = list(universes)
    if not cur_list and not allow_stock and sync_status is None and on_sync is None:
        return None, tick
    cursor = 0
    while True:
        if refresh is not None:
            cur_list = refresh()
        s_lbl = sync_status() if sync_status is not None else ""
        if cur_list:
            cursor = max(0, min(cursor, len(cur_list) - 1))
        else:
            cursor = 0

        def _draw(
            t: int,
            _items: list[dict[str, Any]] = cur_list,
            _at: int = cursor,
            _sync: str = s_lbl,
        ) -> None:
            render_universe_picker(
                screen,
                _items,
                cursor=_at,
                allow_stock=allow_stock,
                sync_label=_sync,
                has_sync=(on_sync is not None),
                tick=t,
            )

        key, tick = wait_animated_key(screen, _draw, start_tick=tick)
        if key in ("ESC", "q") or (allow_stock and key == "n"):
            return None, tick
        if key == "s" and on_sync is not None:
            on_sync()
            continue
        if not cur_list:
            continue
        if key in ("DOWN", "j", "SCROLL_DOWN"):
            cursor = (cursor + 1) % len(cur_list)
        elif key in ("UP", "k", "SCROLL_UP"):
            cursor = (cursor - 1) % len(cur_list)
        elif key == "ENTER":
            return str(cur_list[cursor]["universe_id"]), tick
        elif len(key) == 1 and "a" <= key <= "z":
            idx = ord(key) - ord("a")
            if idx < len(cur_list):
                return str(cur_list[idx]["universe_id"]), tick


def _reset_cancel(provider: Any) -> None:
    for target in (provider, getattr(provider, "inner", None)):
        fn = getattr(target, "reset_cancel", None)
        if callable(fn):
            fn()


def _cancel_provider(provider: Any) -> None:
    for target in (provider, getattr(provider, "inner", None)):
        fn = getattr(target, "cancel", None)
        if callable(fn):
            fn()


def _brainstorm_themes_ai(
    screen: Screen,
    draw_fn: Callable[[int, str], None],
    provider: AIProvider,
    budget: BudgetManager | None,
    *,
    avoid: set[str],
    seed: int,
    roll: int,
    start_tick: int,
) -> tuple[list[tuple[str, str]] | None, str, int]:
    """Call the AI provider on demand to brainstorm up to 8 brand-new seed themes."""
    if budget is not None and not budget.can_spend("flavor"):
        return None, "AI budget reached — keeping current themes.", start_tick

    avoid_list = sorted(avoid)[:24]
    avoid_text = ", ".join(avoid_list) if avoid_list else "none"
    prompt = render_prompt("theme_ideas", seed=seed, roll=roll, avoid=avoid_text)
    req = AIRequest(
        role="flavor",
        kind="theme_ideas",
        schema_id="theme_ideas",
        prompt=prompt,
        context={"seed": seed, "roll": roll, "avoid": avoid_list},
        max_latency_s=30.0,
    )

    done: dict[str, Any] = {"resp": None, "error": None}
    _reset_cancel(provider)

    def _worker() -> None:
        try:
            done["resp"] = asyncio.run(provider.generate(req))
        except BaseException as exc:  # pragma: no cover - defensive guard
            done["error"] = exc

    thread = threading.Thread(target=_worker, name="udom-theme-ideas", daemon=True)
    thread.start()

    tick = start_tick
    cancelled = False
    animate = bool(getattr(screen, "supports_animation", False))
    poll_fn = getattr(screen, "poll_key", None)
    idx = 0
    while thread.is_alive():
        if animate and callable(poll_fn):
            spin = _SPINNER[idx % len(_SPINNER)]
            draw_fn(tick, f"Consulting the mists for new worlds... {spin} [ESC] cancel")
            key = poll_fn(120)
            tick += 1
            idx += 1
            if key == "ESC":
                cancelled = True
                _cancel_provider(provider)
        else:
            time.sleep(0.01)
    thread.join()
    _reset_cancel(provider)

    if cancelled:
        return None, "AI brainstorm cancelled.", tick
    if done["error"] is not None:
        return None, f"AI brainstorm failed: {done['error']}", tick
    resp = done["resp"]
    if resp is None:
        return None, "AI returned no themes.", tick
    if budget is not None and getattr(resp, "usage", None):
        budget.record("flavor", resp.usage)
    if getattr(resp, "error", None):
        return None, f"AI brainstorm unavailable: {resp.error}", tick
    data = getattr(resp, "data", None)
    raw_items = data.get("themes") if isinstance(data, dict) else None
    if not isinstance(raw_items, list):
        return None, "AI returned an unexpected theme format.", tick

    cleaned: list[tuple[str, str]] = []
    seen_local: set[str] = set()
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        name = " ".join(str(item.get("name", "")).split())[:_MAX_THEME_NAME].strip()
        desc = " ".join(str(item.get("desc", "")).split())[:_MAX_AI_DESC].strip()
        if not name or not desc:
            continue
        ok, _ = check_content_ceiling(f"{name} {desc}")
        if not ok:
            continue
        low = name.lower()
        if low in seen_local:
            continue
        seen_local.add(low)
        cleaned.append((name, desc))
        if len(cleaned) >= 8:
            break

    if not cleaned:
        return None, "AI produced no usable themes — keeping current list.", tick
    return cleaned, f"AI imagined {len(cleaned)} new themes.", tick


def _prompt_line(screen: Screen, title: str, prompt: str) -> str:
    buf = ""
    tick = 0
    while True:
        def _draw(t: int, _buf: str = buf) -> None:
            box = render_fairy_frame(
                screen,
                title,
                tick=t,
                motif="portal",
                accent="cyan",
                show_crest=(screen.height >= 25),
                footer="[ENTER] confirm  [BACKSPACE] delete  [ESC] cancel",
            )
            screen.put(box.left, box.top, prompt[: box.width], "white")
            screen.put(box.left, box.top + 2, f"> {_buf}_"[: box.width], "cyan", bold=True)
            screen.refresh()

        key, tick = wait_animated_key(screen, _draw, start_tick=tick)
        if key == "ENTER":
            return buf.strip()
        if key == "BACKSPACE":
            buf = buf[:-1]
        elif key == "ESC":
            return ""
        elif key in ("SCROLL_UP", "SCROLL_DOWN"):
            continue
        elif len(key) == 1 and key.isprintable() and len(buf) < 80:
            buf += key


def run_genesis_wizard(
    screen: Screen,
    default_seed: int = 1,
    *,
    provider: AIProvider | None = None,
    budget: BudgetManager | None = None,
    avoid: Iterable[str] | None = None,
    universes: Sequence[dict[str, Any]] = (),
    refresh_universes: Callable[[], list[dict[str, Any]]] | None = None,
    sync_status: Callable[[], str] | None = None,
    on_sync: Callable[[], None] | None = None,
) -> GenesisConfig:
    """Keyboard-driven wizard selecting theme, tone, run length, and seed."""
    rng = Rng(default_seed)
    seen: set[str] = {s.strip().lower() for s in (avoid or ()) if s and s.strip()}
    themes = roll_seed_themes(rng, 8, exclude=seen)
    seen.update(name.lower() for name, _ in themes)

    has_ai = provider is not None
    ai_generated = False
    ai_roll = 0
    status_note = ""
    theme = themes[0][0]
    surprise = False
    tick = 0

    def _draw_status(t: int, note: str) -> None:
        cur_u = refresh_universes() if refresh_universes is not None else list(universes)
        s_lbl = sync_status() if sync_status is not None else ""
        render_genesis_theme_screen(
            screen,
            themes,
            tick=t,
            has_ai=has_ai,
            ai_generated=ai_generated,
            status_note=note,
            saved_universes=len(cur_u),
            sync_label=s_lbl,
        )

    while True:
        def _draw_theme(t: int, _note: str = status_note) -> None:
            _draw_status(t, _note)

        key, tick = wait_animated_key(screen, _draw_theme, start_tick=tick)
        if key in ("SCROLL_UP", "SCROLL_DOWN"):
            continue
        if key in ("ENTER", " "):
            theme = themes[0][0]
            break
        cur_u = refresh_universes() if refresh_universes is not None else list(universes)
        s_lbl = sync_status() if sync_status is not None else ""
        if key == "u" and (cur_u or s_lbl):
            chosen_id, tick = pick_universe(
                screen,
                cur_u,
                tick=tick,
                refresh=refresh_universes,
                sync_status=sync_status,
                on_sync=on_sync,
            )
            if chosen_id is not None:
                latest_u = refresh_universes() if refresh_universes is not None else cur_u
                chosen = next(
                    (u for u in latest_u if str(u.get("universe_id")) == chosen_id),
                    latest_u[0] if latest_u else {"universe_id": chosen_id},
                )
                wc = (
                    chosen.get("world_concept")
                    if isinstance(chosen.get("world_concept"), dict)
                    else {}
                )
                return GenesisConfig(
                    theme=str(chosen.get("name", chosen_id)),
                    tone=str(wc.get("tone", "grim")),
                    run_length="standard",
                    seed=int(chosen.get("seed", default_seed)),
                    universe_id=chosen_id,
                )
            continue
        if key == "n":
            fresh = roll_seed_themes(rng, 8, exclude=seen)
            if len(fresh) < 8:
                seen = {name.lower() for name, _ in themes}
                fresh = roll_seed_themes(rng, 8, exclude=seen)
            themes = fresh
            seen.update(name.lower() for name, _ in themes)
            ai_generated = False
            status_note = "Rolled 8 fresh themes."
            continue
        if key == "i":
            if provider is None:
                fresh = roll_seed_themes(rng, 8, exclude=seen)
                themes = fresh
                seen.update(name.lower() for name, _ in themes)
                ai_generated = False
                status_note = "Offline — rolled 8 fresh procedural themes."
                continue
            ai_roll += 1
            ideas, note, tick = _brainstorm_themes_ai(
                screen,
                _draw_status,
                provider,
                budget,
                avoid=seen,
                seed=default_seed,
                roll=ai_roll,
                start_tick=tick,
            )
            status_note = note
            if ideas:
                if len(ideas) < 8:
                    pad_exclude = seen | {name.lower() for name, _ in ideas}
                    ideas.extend(roll_seed_themes(rng, 8 - len(ideas), exclude=pad_exclude))
                themes = ideas[:8]
                seen.update(name.lower() for name, _ in themes)
                ai_generated = True
            continue
        if key == "r":
            surprise = True
            if provider is not None:
                theme = SURPRISE_THEME
            else:
                fresh_one = roll_seed_themes(rng, 1, exclude=seen)
                theme = fresh_one[0][0] if fresh_one else themes[0][0]
            break
        if key == "t":
            custom = _prompt_line(screen, "Custom World Theme", "Describe your world in a line:")
            if custom:
                ok, _ = check_content_ceiling(custom)
                theme = custom if ok else themes[0][0]
                break
            continue
        if len(key) == 1 and "a" <= key <= "h":
            idx = ord(key) - ord("a")
            if idx < len(themes):
                theme = themes[idx][0]
                break

    # Tone selection (D-20).
    def _draw_tone(t: int) -> None:
        box = render_fairy_frame(
            screen,
            "Tone (16+ content ceiling)",
            tick=t,
            motif="portal",
            accent="yellow",
            show_crest=(screen.height >= 25),
            footer="Choose 1-3 (ENTER for Grim):",
        )
        for idx, tone_name in enumerate(TONES):
            screen.put(box.left + 1, box.top + 1 + idx, f"{idx + 1}) {tone_name.title()}", "white")
        screen.refresh()

    while True:
        tkey, tick = wait_animated_key(screen, _draw_tone, start_tick=tick)
        if tkey not in ("SCROLL_UP", "SCROLL_DOWN"):
            break
    tone = TONES[int(tkey) - 1] if tkey in ("1", "2", "3") else "grim"

    # Run length selection (D-21).
    labels = ("Short (3-5 h)", "Standard (6-10 h)", "Long (12+ h)")

    def _draw_len(t: int) -> None:
        box = render_fairy_frame(
            screen,
            "Target Run Length",
            tick=t,
            motif="portal",
            accent="yellow",
            show_crest=(screen.height >= 25),
            footer="Choose 1-3 (ENTER for Standard):",
        )
        for idx, label in enumerate(labels):
            screen.put(box.left + 1, box.top + 1 + idx, f"{idx + 1}) {label}", "white")
        screen.refresh()

    while True:
        lkey, _ = wait_animated_key(screen, _draw_len, start_tick=tick)
        if lkey not in ("SCROLL_UP", "SCROLL_DOWN"):
            break
    run_length = RUN_LENGTHS[int(lkey) - 1] if lkey in ("1", "2", "3") else "standard"

    return GenesisConfig(
        theme=theme,
        tone=tone,
        run_length=run_length,
        seed=default_seed,
        surprise=surprise,
    )
