"""Genesis & content generation pipeline: call -> validate -> repair -> fallback."""

from __future__ import annotations

import asyncio
import json
import shutil
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from udom.ai.budget import BudgetManager
from udom.ai.prompts import render_prompt
from udom.ai.provider import AIProvider, AIRequest, role_is_off, works_online
from udom.engine.luck import TRICKS_KEY
from udom.engine.pinnacles import PINNACLE_KEY
from udom.engine.rng import Rng
from udom.gen.scene_store import load_scene, save_scene
from udom.gen.validators.ruleset import (
    RulesetValidationResult,
    fallback_reskinned_stock,
    materialize_ruleset,
    sanitize_law_id,
    validate_generated_ruleset,
    validate_pantheon,
)
from udom.gods.piety import DEEDS
from udom.rules.client import InProcessRules
from udom.rules.content import (
    CONTENT_PARTS,
    KINDS,
    clean_content,
    content_from_reply,
    content_gaps,
    infer_tech_era,
    part_slots,
    write_content,
)
from udom.rules.laws import load_json_laws, validate_law_dict, write_law_json
from udom.rules.manifest import build_manifest, write_manifest
from udom.sound.library import MADE_KEY, SCORE_KEY, VOICES_KEY
from udom.ui.cursor_glitter import fallback_cursor_glitter, normalize_cursor_glitter
from udom.ui.deco import (
    resolve_world_deco,
    resolve_world_deco_colors,
    validate_deco_aesthetics,
)
from udom.ui.views.genesis import (
    SURPRISE_THEME,
    GenesisConfig,
    check_content_ceiling,
    lookup_legendary_theme,
    roll_seed_themes,
)
from udom.ui.views.loading_scene import parse_scene
from udom.ui.world_theme import fallback_visual_theme, normalize_visual_theme

DEFAULT_PANTHEON: list[dict[str, Any]] = [
    {
        "id": "solen",
        "name": "Solen the Ash-Lantern",
        "domain": "light",
        "alignment": "lawful_good",
        "temperament": "stern",
        "likes": ["undead", "mercy", "heal"],
        "dislikes": ["person", "betray", "theft"],
        "law_affinities": ["blessed_vigor", "ember_ash"],
        "altar_glyph": "_",
        "altar_color": "yellow",
    },
    {
        "id": "vael",
        "name": "Vael of the Red Ledger",
        "domain": "blood",
        "alignment": "chaotic_neutral",
        "temperament": "hungry",
        "likes": ["kill", "near_death"],
        "dislikes": ["talk", "spare"],
        "law_affinities": ["blood_tithe", "iron_momentum"],
        "altar_glyph": "_",
        "altar_color": "red",
    },
    {
        "id": "myrr",
        "name": "Myrr the Hollow Weaver",
        "domain": "arcana",
        "alignment": "neutral",
        "temperament": "curious",
        "likes": ["discover", "law_change"],
        "dislikes": ["machine", "destroy"],
        "law_affinities": ["arcane_echo"],
        "altar_glyph": "_",
        "altar_color": "cyan",
    },
    {
        "id": "korr",
        "name": "Korr the Pale Hound",
        "domain": "hunt",
        "alignment": "neutral_evil",
        "temperament": "relentless",
        "likes": ["combat", "beast"],
        "dislikes": ["talk", "mercy"],
        "law_affinities": ["pack_fury"],
        "altar_glyph": "_",
        "altar_color": "magenta",
    },
    {
        "id": "bren",
        "name": "Bren Stone-Oath",
        "domain": "endurance",
        "alignment": "lawful_neutral",
        "temperament": "patient",
        "likes": ["survival", "pray"],
        "dislikes": ["betray"],
        "law_affinities": ["iron_momentum", "blessed_vigor"],
        "altar_glyph": "_",
        "altar_color": "white",
    },
]


def _with_deeds(god: dict[str, Any]) -> dict[str, Any]:
    """Put the deeds the engine can judge first in a generated god's likes and dislikes."""
    out = {k: v for k, v in god.items() if k not in ("liked_deeds", "disliked_deeds")}
    liked = [d for d in god.get("liked_deeds", ()) if d in DEEDS]
    disliked = [d for d in god.get("disliked_deeds", ()) if d in DEEDS and d not in liked]
    out["likes"] = list(dict.fromkeys([*liked, *god.get("likes", ())]))
    out["dislikes"] = list(dict.fromkeys([*disliked, *god.get("dislikes", ())]))
    return out


@dataclass
class GenesisResult:
    """Outputs of a complete world genesis run."""

    world_concept: dict[str, Any]
    rules_dir: Path
    pantheon: list[dict[str, Any]]
    used_fallback: bool
    repair_attempts: int
    errors: list[str] = field(default_factory=list)
    stock_parts: list[str] = field(default_factory=list)
    visual_theme: dict[str, Any] | None = None

    @property
    def is_stock(self) -> bool:
        """Whether nothing in the rules or the content was made for this world."""
        return self.used_fallback and set(CONTENT_PARTS) <= set(self.stock_parts)


def default_world_concept(config: GenesisConfig) -> dict[str, Any]:
    theme = config.theme
    if config.surprise and theme == SURPRISE_THEME:
        rolled = roll_seed_themes(Rng(config.seed), 1)
        theme = rolled[0][0] if rolled else "Unwritten Frontier"
    legend = lookup_legendary_theme(theme)
    if legend is not None:
        return {
            "name": legend.name,
            "premise": legend.premise,
            "tone": config.tone,
            "tech_era": legend.tech_era,
            "deco_theme": legend.deco_theme,
            "cosmology": legend.cosmology,
            "seed_conflicts": list(legend.conflicts),
            "aesthetic": {"palette": list(legend.palette), "motif": legend.motif},
        }
    return {
        "name": theme,
        "premise": f"An unwritten land shaped by {theme.lower()}.",
        "tone": config.tone,
        "cosmology": "A few deep laws govern this world until someone dares to change them.",
        "seed_conflicts": [
            "Rival factions compete for what little is left.",
            "People who leave the settlements rarely return.",
            "Something sealed underground is waking up.",
        ],
        "aesthetic": {"palette": ["white", "cyan", "yellow", "red"], "motif": theme},
    }


_CONTENT_SCHEMAS = {
    "items": "content_items",
    "monsters": "content_monsters",
    "places": "content_places",
}
_PART_RULES = {
    "people": (
        "- `kind`: for a people, `person`, `machine`, `beast` or `monster`. Beasts and monsters "
        "cannot read. For anything else, leave it out"
    ),
    "items": (
        "- `hands`: 1 if a person uses the weapon you named with one hand, so that a shield fits "
        "in the other, 2 if it takes both hands, 0 for anything that isn't a weapon\n\n"
        "Keep every melee weapon, ranged weapon, and paired ammunition strictly true to the "
        "world's era and technology (ancient: slings/stones/recurve bows/javelins/bronze blades, "
        "never guns or crossbows; medieval: bows/crossbows/swords/axes; blackpowder: flintlocks/"
        "muskets/blunderbusses; modern: handguns/rifles/shotguns/bullets/shells; scifi: energy "
        "pistols/rail carbines/scatterguns/cells/slugs)."
    ),
    "monsters": (
        "- `glyph`: one letter that stands for it on the map; related creatures may share one\n"
        f"- `kind`: one of {', '.join(KINDS)}\n\n"
        "Vary the creatures. Include people and other kinds where the theme allows it."
    ),
    "places": """- `glyph`: one map symbol for the outdoor ground slots, otherwise an empty string

Also fill `places`:
- `towns`, `dungeons`, `regions`: 16 different names each (2-28 characters) for settlements, \
dangerous sites, and stretches of land
- `first_names`: 16 given names of people in this world
- `town_roles`: exactly 3 one- or two-word jobs: a local leader, someone who heals, and \
someone who makes or repairs equipment
- `town_feelings`, `dungeon_feelings`, `wild_feelings`: 4 atmospheric sentences each, \
at most 100 characters
- `senses`: for `town`, `dungeon`, `wild` (outdoors), `foe` (an enemy appears), and `person` \
(a peaceful person appears), exactly 3 lowercase phrases of at most 60 characters without final \
punctuation: a sound, a smell, and the hero's gut feeling as a full clause
- `sights`: 24 pictures of typical buildings, vehicles, people, objects, and landscapes of this \
world, each as `Name: short visual description`""",
}
_FATAL_ERRORS = ("timeout", "subprocess_timeout", "cancelled")


async def _generate_content_part(
    provider: AIProvider,
    budget: BudgetManager,
    part: str,
    base: dict[str, Any],
    theme: str,
    wc_json: str,
    errors: list[str],
    skipped: Callable[[], bool],
    era: str = "medieval",
) -> dict[str, Any]:
    """Name one part of the world, asking once more for anything missing or invalid."""
    content: dict[str, Any] = {}
    missing, problems = part_slots(part, base, era), []
    for attempt in range(2):
        if skipped() or not budget.can_spend("genesis"):
            break
        repair = ""
        if attempt:
            taken = [
                look["name"]
                for section, looks in content.items()
                if section != "places"
                for look in looks.values()
            ]
            repair = "\nThis is a second pass for what was missing or invalid. " + "; ".join(
                [*problems, f"names already taken: {', '.join(taken) or 'none'}"]
            )
        req = AIRequest(
            role="genesis",
            kind="genesis_content",
            schema_id=_CONTENT_SCHEMAS.get(part, "content_entries"),
            prompt=render_prompt(
                "genesis_content",
                theme=theme,
                world_concept_json=wc_json,
                slots="\n".join(f"{s['slot']}: {s['role']}" for s in missing) or "(none left)",
                part_rules=_PART_RULES[part],
                repair=repair,
            ),
            context={"part": part, "attempt": attempt},
            max_latency_s=150.0,
        )
        resp = await provider.generate(req)
        budget.record("genesis", resp.usage)
        if resp.error is not None or not isinstance(resp.data, dict):
            errors.append(f"content {part}: {resp.error or 'missing data'}")
            if resp.error in _FATAL_ERRORS:
                break
            continue
        if not check_content_ceiling(json.dumps(resp.data))[0]:
            errors.append(f"content {part} failed D-20 content ceiling filter")
            continue
        content = content_from_reply(part, resp.data, base, content, era=era)
        missing, problems = content_gaps(part, content, base)
        if not missing and not problems:
            break
    return content


def _install_content(
    rules_dir: Path, content: dict[str, Any], base: dict[str, Any], created_by: str
) -> None:
    """Write the pack and the themed law wording, then seal the ruleset again."""
    wording = content.pop("laws", {})
    for law in load_json_laws(rules_dir):
        look = wording.get(str(law.get("id", "")))
        if look:
            text = look.get("desc") or law["text"]
            write_law_json(rules_dir / "laws", {**law, "title": look["name"], "text": text})
    write_content(rules_dir, clean_content(content, base))
    write_manifest(rules_dir, build_manifest(rules_dir, version=1, created_by=created_by))


# Better models draw no better scene in the time that the player waits.
_SCENE_MODEL = "gemini-4-neon-low"


async def _generate_scene(
    provider: AIProvider,
    budget: BudgetManager,
    theme: str,
    size: tuple[int, int],
    emit: Callable[..., None],
) -> None:
    """Reuse or draw the loading screen's scene. If that fails, the bundled art stays."""
    width, height = size
    saved = parse_scene(load_scene(theme, size), width, height)
    if saved is not None:
        emit("scene_done", scene=saved, reused=True)
        return
    if not works_online(provider, "genesis") or not budget.can_spend("genesis"):
        return
    req = AIRequest(
        role="genesis",
        kind="loading_scene",
        schema_id="loading_scene",
        prompt=render_prompt(
            "loading_scene", theme=theme, width=width, height=height, sky=height // 4
        ),
        context={"theme": theme},
        model=_SCENE_MODEL,
        max_latency_s=60.0,
    )
    resp = await provider.generate(req)
    budget.record("genesis", resp.usage)
    if resp.error is None and check_content_ceiling(json.dumps(resp.data))[0]:
        scene = parse_scene(resp.data, width, height)
        if scene is not None:
            save_scene(theme, size, resp.data)
            emit("scene_done", scene=scene)
            return
    emit("problem", text=f"loading picture: {resp.error or 'unusable drawing'}")


class _ErrorLog(list[str]):
    """Collected errors that are also reported live as ``problem`` events."""

    def __init__(self, emit: Callable[..., None]) -> None:
        super().__init__()
        self._emit = emit

    def append(self, item: str) -> None:
        super().append(item)
        self._emit("problem", text=item)

    def extend(self, items: Iterable[str]) -> None:
        for item in items:
            self.append(item)


async def _generate_visual_theme(
    provider: AIProvider,
    budget: BudgetManager,
    world_concept: dict[str, Any],
    wc_json: str,
    seed: int,
    emit: Callable[..., None],
) -> dict[str, Any]:
    """Design the look of this world. Without a usable answer its palette decides."""
    theme = fallback_visual_theme(world_concept, seed)
    designed = False
    if budget.can_spend("genesis"):
        req = AIRequest(
            role="genesis",
            kind="visual_theme",
            schema_id="visual_theme",
            prompt=render_prompt("visual_theme", world_concept_json=wc_json),
            context={"world_name": world_concept.get("name", "")},
            max_latency_s=90.0,
        )
        resp = await provider.generate(req)
        budget.record("genesis", resp.usage)
        if (
            resp.error is None
            and isinstance(resp.data, dict)
            and isinstance(resp.data.get("colors"), dict)
            and check_content_ceiling(json.dumps(resp.data))[0]
        ):
            theme = resp.data
            designed = True
    checked = normalize_visual_theme(theme, world_concept, seed) or {}
    emit("visual_theme_done", name=checked.get("name", ""), designed=designed)
    return checked


async def run_genesis(
    provider: AIProvider,
    budget: BudgetManager,
    config: GenesisConfig,
    out_rules_dir: Path,
    *,
    mode: str = "monolithic",
    layered_law_count: int = 2,
    max_repairs: int = 2,
    validate_fn: Callable[[Path], RulesetValidationResult] | None = None,
    on_progress: Callable[[str, dict[str, Any]], None] | None = None,
    should_skip: Callable[[], bool] | None = None,
    themed: bool = False,
    scene_size: tuple[int, int] | None = None,
) -> GenesisResult:
    """Run World Concept -> Ruleset Code (+ repairs) or Layered Laws -> Pantheon.

    With ``themed``, a content pack that renames the stock races, items, monsters, and places
    is generated in parallel with the laws and pantheon. With ``scene_size``, art for the loading
    screen is drawn alongside and reported as a ``scene_done`` event.
    """
    validator = validate_fn or validate_generated_ruleset
    out_dir = Path(out_rules_dir)

    def _emit(event: str, **payload: Any) -> None:
        if on_progress is not None:
            on_progress(event, payload)

    errors: list[str] = _ErrorLog(_emit)

    ai_off = role_is_off(provider, "genesis")
    if ai_off:
        mode = "stock"

    def _user_skipped() -> bool:
        return bool(should_skip is not None and should_skip())

    def _skipped() -> bool:
        return ai_off or _user_skipped()

    scene_task: asyncio.Task[None] | None = None
    if scene_size is not None and not _user_skipped() and not config.surprise:
        scene_task = asyncio.create_task(
            _generate_scene(provider, budget, config.theme, scene_size, _emit)
        )

    # 1. World concept.
    world_concept = default_world_concept(config)
    _emit(
        "concept_start",
        detail="The AI is off for new worlds, so The Old Law applies."
        if ai_off
        else "Envisioning theme and cosmology..."
        if works_online(provider, "genesis")
        else "The local model needs 5 to 10 minutes for a world...",
    )
    if not _skipped() and budget.can_spend("genesis"):
        prompt_theme = (
            "SURPRISE ME — pick a beloved legendary classic video game or iconic cinema/TV "
            "universe (or a bold mashup of classic games/films), and faithfully use its "
            "authentic lore, canonical naming, signature color palette, and core game/plot logic."
            if config.surprise
            else config.theme
        )
        prompt = render_prompt(
            "world_concept",
            theme=prompt_theme,
            tone=config.tone,
            run_length=config.run_length,
            seed=config.seed,
        )
        req_ctx: dict[str, Any] = {
            "theme": prompt_theme,
            "tone": config.tone,
            "seed": config.seed,
        }
        if config.surprise:
            req_ctx["surprise"] = True
        req = AIRequest(
            role="genesis",
            kind="world_concept",
            schema_id="world_concept",
            prompt=prompt,
            context=req_ctx,
            max_latency_s=75.0,
        )
        resp = await provider.generate(req)
        budget.record("genesis", resp.usage)
        if resp.error is None and isinstance(resp.data, dict):
            ok_text, _ = check_content_ceiling(json.dumps(resp.data))
            if ok_text:
                world_concept = resp.data
            else:
                errors.append("world_concept failed D-20 content ceiling filter")
        elif resp.error:
            errors.append(f"world_concept: {resp.error}")
    _emit("concept_done", world_concept=world_concept)

    effective_theme = str(world_concept.get("name") or config.theme)
    if scene_task is None and scene_size is not None and not _user_skipped():
        scene_task = asyncio.create_task(
            _generate_scene(provider, budget, effective_theme, scene_size, _emit)
        )

    wc_json = json.dumps(world_concept, indent=2)

    # The four content calls only need the concept, so they run while laws and gods are made.
    base: dict[str, Any] = {}
    content_tasks: list[asyncio.Task[dict[str, Any]]] = []
    parts_done: list[str] = []
    look_task: asyncio.Task[dict[str, Any]] | None = None

    tech_era = infer_tech_era(world_concept, effective_theme)
    world_concept["tech_era"] = tech_era
    world_concept[VOICES_KEY] = {}  # Creatures get their voices once the game has begun.
    if normalize_cursor_glitter(world_concept.get("cursor_glitter")) is None:
        raw_aes = world_concept.get("aesthetic")
        aes = raw_aes if isinstance(raw_aes, dict) else {}
        world_concept["cursor_glitter"] = fallback_cursor_glitter(
            config.seed,
            world_name=effective_theme,
            motif=str(aes.get("motif", "")),
            palette=list(aes.get("palette", ())),
            tech_era=tech_era,
        )
    # Resolve & validate screen decoration aesthetics during world generation itself.
    deco = resolve_world_deco(
        world_concept,
        setting="auto",
        theme_text=effective_theme,
        tech_era=tech_era,
        seed=config.seed,
    )
    deco_report = validate_deco_aesthetics(deco, title=effective_theme)
    if not deco_report.ok:
        repaired_inner, repaired_outer = resolve_world_deco_colors(
            (), deco_theme=deco.theme, tech_era=tech_era, seed=config.seed
        )
        deco = resolve_world_deco(
            {
                "deco_theme": deco.theme,
                "deco_colors": [repaired_inner, repaired_outer],
            },
            setting=deco.theme,
            theme_text=effective_theme,
            tech_era=tech_era,
            seed=config.seed,
        )
        deco_report = validate_deco_aesthetics(deco, title=effective_theme)
    world_concept["deco_theme"] = deco.theme
    world_concept["deco_colors"] = [deco.inner_color, deco.outer_color]
    _emit(
        "deco_checked",
        deco_theme=deco.theme,
        inner_color=deco.inner_color,
        outer_color=deco.outer_color,
        ok=deco_report.ok,
    )

    async def _content_part(part: str) -> dict[str, Any]:
        found = await _generate_content_part(
            provider,
            budget,
            part,
            base,
            effective_theme,
            wc_json,
            errors,
            _skipped,
            era=tech_era,
        )
        parts_done.append(part)
        _emit(
            "content_part",
            part=part,
            named=sum(len(looks) for looks in found.values()),
            done=len(parts_done),
            total=len(CONTENT_PARTS),
        )
        return found

    if themed and not _skipped():
        with InProcessRules() as stock:
            base = {**stock.define(), "laws": stock.laws}
        content_tasks = [asyncio.create_task(_content_part(part)) for part in CONTENT_PARTS]
        look_task = asyncio.create_task(
            _generate_visual_theme(provider, budget, world_concept, wc_json, config.seed, _emit)
        )

    # 2. Ruleset code (layered split-law mode OR monolithic mode).
    accepted = False
    repair_attempts = 0
    stock_law_ids = [
        "iron_momentum",
        "blood_tithe",
        "ember_ash",
        "arcane_echo",
        "pack_fury",
        "blessed_vigor",
    ]
    law_ids: list[str] = []
    staging = out_dir.parent / f".{out_dir.name}.staging"

    if mode == "stock":
        _emit("ruleset_start", detail="Using The Old Law edicts...")
    elif mode == "layered":
        _emit("ruleset_start", detail="Seeding base laws and forging custom edicts...")
        fallback_reskinned_stock(staging, version=1, created_by="stock_fallback")
        seen_ids = set(stock_law_ids)
        custom_added = 0
        for idx in range(max(0, layered_law_count)):
            if _skipped():
                errors.append("skipped_by_user")
                break
            if not budget.can_spend("genesis"):
                errors.append("genesis budget exhausted during layered laws")
                break
            _emit(
                "ruleset_repair",
                attempt=idx + 1,
                detail=f"Forging World Law {idx + 1}/{layered_law_count}...",
            )
            law_prompt = render_prompt(
                "genesis_law",
                world_concept_json=wc_json,
                law_slot=f"{idx + 1} of {layered_law_count}",
                existing_laws=", ".join(sorted(seen_ids)),
            )
            req = AIRequest(
                role="genesis",
                kind="genesis_law",
                schema_id="law_patch",
                prompt=law_prompt,
                context={"world_name": world_concept.get("name", ""), "slot": idx + 1},
                max_latency_s=75.0,
            )
            resp = await provider.generate(req)
            budget.record("genesis", resp.usage)
            if resp.error is not None or not isinstance(resp.data, dict):
                errors.append(f"law {idx + 1}: {resp.error or 'missing data'}")
                if resp.error in ("timeout", "subprocess_timeout", "cancelled"):
                    break
                continue
            raw_id = str(resp.data.get("law_id", f"genesis_law_{idx + 1}"))
            lid = sanitize_law_id(raw_id)
            if lid in seen_ids:
                errors.append(f"law {idx + 1}: duplicate id {lid!r}")
                continue
            law_obj = {
                "id": lid,
                "title": str(resp.data.get("title", "")).strip() or lid,
                "text": str(resp.data.get("text", "")).strip() or lid,
                "mechanics": str(resp.data.get("mechanics", "")).strip() or lid,
                "god": None,
                "great": False,
                "rules": resp.data.get("rules"),
                **({"gifts": resp.data["gifts"]} if resp.data.get("gifts") else {}),
            }
            schema_errs = validate_law_dict(law_obj)
            if schema_errs:
                errors.append(f"law {idx + 1} ({lid}) law_schema: {schema_errs[0]}")
                continue
            write_law_json(staging / "laws", law_obj)
            seen_ids.add(lid)
            custom_added += 1
            _emit("law_done", title=law_obj["title"])

        if custom_added > 0:
            manifest = build_manifest(staging, version=1, parent=None, created_by="genesis")
            write_manifest(staging, manifest)
            layer_validator = validate_fn or (
                lambda p: validate_generated_ruleset(p, fuzz_iters=20, run_balance=False)
            )
            vres = layer_validator(staging)
            if vres.ok:
                if out_dir.exists():
                    shutil.rmtree(out_dir)
                staging.rename(out_dir)
                law_ids = sorted(seen_ids)
                accepted = True
            else:
                errors.append(f"layered ({vres.stage}): {'; '.join(vres.errors[:3])}")
                if staging.exists():
                    shutil.rmtree(staging, ignore_errors=True)
        elif staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
    else:
        _emit("ruleset_start", detail="Drafting starting declarative laws...")
        if not _skipped() and budget.can_spend("genesis"):
            rc_prompt = render_prompt("ruleset_code", world_concept_json=wc_json)
            design_notes = ""
            for attempt in range(max_repairs + 1):
                if _skipped():
                    errors.append("skipped_by_user")
                    break
                if attempt > 0:
                    if not budget.can_spend("genesis"):
                        errors.append("genesis budget exhausted before repair")
                        break
                    repair_attempts += 1
                    _emit(
                        "ruleset_repair",
                        attempt=attempt,
                        detail=f"Refining laws (pass {attempt})...",
                    )
                req = AIRequest(
                    role="genesis",
                    kind="ruleset_code",
                    schema_id="ruleset_code",
                    prompt=rc_prompt,
                    context={"world_name": world_concept.get("name", ""), "attempt": attempt},
                    max_latency_s=75.0,
                )
                resp = await provider.generate(req)
                budget.record("genesis", resp.usage)
                if resp.error is not None or not isinstance(resp.data, dict):
                    err_msg = resp.error or "missing ruleset_code data"
                    errors.append(f"attempt {attempt}: {err_msg}")
                    if resp.error in ("timeout", "subprocess_timeout", "cancelled"):
                        break
                    rc_prompt = render_prompt(
                        "ruleset_repair",
                        stage="schema",
                        errors=err_msg,
                        design_notes=design_notes,
                    )
                    continue

                laws = list(resp.data.get("laws", ()))
                design_notes = str(resp.data.get("design_notes", ""))
                materialize_ruleset(staging, laws, version=1, created_by="genesis")
                vres = validator(staging)
                if vres.ok:
                    if out_dir.exists():
                        shutil.rmtree(out_dir)
                    staging.rename(out_dir)
                    law_ids = [
                        sanitize_law_id(str(law.get("id", "")))
                        for law in laws
                        if isinstance(law, dict) and law.get("id")
                    ]
                    accepted = True
                    break
                errors.append(f"attempt {attempt} ({vres.stage}): {'; '.join(vres.errors[:3])}")
                rc_prompt = render_prompt(
                    "ruleset_repair",
                    stage=vres.stage,
                    errors="\n".join(f"- {e}" for e in vres.errors),
                    design_notes=design_notes,
                )
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)

    used_fallback = not accepted
    if used_fallback:
        fallback_reskinned_stock(out_dir, version=1, created_by="stock_fallback")
        law_ids = list(stock_law_ids)
    _emit("ruleset_done", used_fallback=used_fallback, laws=law_ids)

    # 3. Pantheon.
    pantheon = list(DEFAULT_PANTHEON)
    _emit("pantheon_start", detail="Carving names upon the first altars...")
    if not _skipped() and budget.can_spend("genesis"):
        pan_prompt = render_prompt(
            "pantheon",
            world_concept_json=wc_json,
            law_ids=", ".join(law_ids),
            deeds="\n".join(f"  - `{code}`: {text}" for code, text in DEEDS.items()),
        )
        req = AIRequest(
            role="genesis",
            kind="pantheon",
            schema_id="pantheon",
            prompt=pan_prompt,
            context={"world_name": world_concept.get("name", ""), "laws": law_ids},
            max_latency_s=75.0,
        )
        resp = await provider.generate(req)
        budget.record("genesis", resp.usage)
        if resp.error is None and isinstance(resp.data, dict):
            ok_pan, pan_errs = validate_pantheon(resp.data)
            if ok_pan:
                pantheon = [_with_deeds(god) for god in resp.data["gods"]]
            else:
                errors.extend(pan_errs)
        elif resp.error:
            errors.append(f"pantheon: {resp.error}")
    _emit("pantheon_done", pantheon=pantheon)

    # 4. Themed content.
    stock_parts: list[str] = []
    if themed:
        _emit("content_start", done=len(parts_done), total=len(CONTENT_PARTS))
        found = await asyncio.gather(*content_tasks)
        content: dict[str, Any] = {}
        for sections in found:
            content.update(sections)
        stock_parts = [
            part
            for part in CONTENT_PARTS
            if not base or any(content_gaps(part, content, base))
        ]
        if pantheon == DEFAULT_PANTHEON:
            stock_parts.append("gods")
        if content:
            content["tech_era"] = tech_era
            _install_content(
                out_dir, content, base, "stock_fallback" if used_fallback else "genesis"
            )
        _emit("content_done", stock_parts=stock_parts)
    visual_theme = (
        await look_task
        if look_task is not None
        else normalize_visual_theme(
            fallback_visual_theme(world_concept, config.seed), world_concept, config.seed
        )
    )

    if scene_task is not None and not scene_task.done():
        scene_task.cancel()
    return GenesisResult(
        world_concept=world_concept,
        rules_dir=out_dir,
        pantheon=pantheon,
        used_fallback=used_fallback,
        repair_attempts=repair_attempts,
        errors=list(errors),
        stock_parts=stock_parts,
        visual_theme=visual_theme,
    )


async def generate_backstory(
    provider: AIProvider | None,
    budget: BudgetManager | None,
    world_concept: dict[str, Any],
    race_def: dict[str, Any],
    class_def: dict[str, Any],
    player_name: str,
) -> dict[str, Any]:
    """Generate character backstory + 2-3 initial story threads, with offline fallback."""
    fallback = {
        "backstory": (
            f"{player_name}, a {race_def.get('name', 'wanderer')} "
            f"{class_def.get('name', 'traveler')}, enters "
            f"{world_concept.get('name', 'this world')} seeking truth among forgotten laws."
        ),
        "starting_situation": "The crossroads lie quiet; a town waits west and a dark delve east.",
        "thread_seeds": [
            {
                "id": "seed_1",
                "title": "The Silent Altar",
                "hook": "An unnamed stone altar hums faintly beneath the sky.",
            },
            {
                "id": "seed_2",
                "title": "Rumors from the Delve",
                "hook": "Travelers speak of iron doors that lock themselves behind the living.",
            },
        ],
        "starting_location_concept": "Starting Reach",
    }
    if provider is None or budget is None or not budget.can_spend("minor"):
        return fallback

    prompt = render_prompt(
        "character_backstory",
        # Played universes also keep their sounds and music here, which would cost many tokens.
        world_concept_json=json.dumps(
            {
                k: v
                for k, v in world_concept.items()
                if k not in (VOICES_KEY, MADE_KEY, SCORE_KEY, PINNACLE_KEY, TRICKS_KEY)
            }
        ),
        player_name=player_name,
        race_name=race_def.get("name", "Human"),
        race_desc=race_def.get("desc", ""),
        class_name=class_def.get("name", "Fighter"),
        class_desc=class_def.get("desc", ""),
    )
    req = AIRequest(
        role="minor",
        kind="character_backstory",
        schema_id="character_backstory",
        prompt=prompt,
        context={"player_name": player_name, "world": world_concept.get("name", "")},
        max_latency_s=30.0,
    )
    resp = await provider.generate(req)
    budget.record("minor", resp.usage)
    if resp.error is None and isinstance(resp.data, dict):
        ok_text, _ = check_content_ceiling(json.dumps(resp.data))
        if ok_text and resp.data.get("backstory"):
            return resp.data
    return fallback
