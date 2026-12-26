"""Genesis & content generation pipeline: call -> validate -> repair -> fallback."""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from udom.ai.budget import BudgetManager
from udom.ai.prompts import render_prompt
from udom.ai.provider import AIProvider, AIRequest
from udom.gen.validators.ruleset import (
    RulesetValidationResult,
    fallback_reskinned_stock,
    materialize_ruleset,
    validate_generated_ruleset,
    validate_pantheon,
)
from udom.ui.views.genesis import GenesisConfig, check_content_ceiling

DEFAULT_PANTHEON: list[dict[str, Any]] = [
    {
        "id": "solen",
        "name": "Solen the Ash-Lantern",
        "domain": "light",
        "alignment": "lawful_good",
        "temperament": "stern",
        "likes": ["mercy", "heal"],
        "dislikes": ["betray", "theft"],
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
        "dislikes": ["spare"],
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
        "dislikes": ["destroy"],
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
        "dislikes": ["mercy"],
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


@dataclass
class GenesisResult:
    """Outputs of a complete world genesis run."""

    world_concept: dict[str, Any]
    rules_dir: Path
    pantheon: list[dict[str, Any]]
    used_fallback: bool
    repair_attempts: int
    errors: list[str] = field(default_factory=list)


def default_world_concept(config: GenesisConfig) -> dict[str, Any]:
    return {
        "name": config.theme,
        "premise": f"An unwritten land shaped by {config.theme.lower()}.",
        "tone": config.tone,
        "cosmology": "Ancient laws govern steel, ash, and prayer until broken at an altar.",
        "seed_conflicts": [
            "Rival shrines vie for the last living oaths.",
            "The wilds remember heroes who never returned.",
            "A sealed vault whispers beneath the starting reach.",
        ],
        "aesthetic": {"palette": ["white", "cyan", "yellow", "red"], "motif": config.theme},
    }


async def run_genesis(
    provider: AIProvider,
    budget: BudgetManager,
    config: GenesisConfig,
    out_rules_dir: Path,
    *,
    max_repairs: int = 2,
    validate_fn: Callable[[Path], RulesetValidationResult] | None = None,
) -> GenesisResult:
    """Run World Concept -> Ruleset Code (+ repairs) -> Pantheon with smooth fallbacks."""
    validator = validate_fn or validate_generated_ruleset
    errors: list[str] = []
    out_dir = Path(out_rules_dir)

    # 1. World concept.
    world_concept = default_world_concept(config)
    if budget.can_spend("genesis"):
        prompt = render_prompt(
            "world_concept",
            theme=config.theme,
            tone=config.tone,
            run_length=config.run_length,
            seed=config.seed,
        )
        req = AIRequest(
            role="genesis",
            kind="world_concept",
            schema_id="world_concept",
            prompt=prompt,
            context={"theme": config.theme, "tone": config.tone, "seed": config.seed},
            max_latency_s=45.0,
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

    wc_json = json.dumps(world_concept, indent=2)

    # 2. Ruleset code + up to max_repairs repair loops.
    accepted = False
    repair_attempts = 0
    law_ids: list[str] = []
    staging = out_dir.parent / f".{out_dir.name}.staging"

    if budget.can_spend("genesis"):
        rc_prompt = render_prompt("ruleset_code", world_concept_json=wc_json)
        design_notes = ""
        for attempt in range(max_repairs + 1):
            if attempt > 0:
                if not budget.can_spend("genesis"):
                    errors.append("genesis budget exhausted before repair")
                    break
                repair_attempts += 1
            req = AIRequest(
                role="genesis",
                kind="ruleset_code",
                schema_id="ruleset_code",
                prompt=rc_prompt,
                context={"world_name": world_concept.get("name", ""), "attempt": attempt},
                max_latency_s=150.0,
            )
            resp = await provider.generate(req)
            budget.record("genesis", resp.usage)
            if resp.error is not None or not isinstance(resp.data, dict):
                err_msg = resp.error or "missing ruleset_code data"
                errors.append(f"attempt {attempt}: {err_msg}")
                rc_prompt = render_prompt(
                    "ruleset_repair",
                    stage="schema",
                    errors=err_msg,
                    design_notes=design_notes,
                )
                continue

            core_py = str(resp.data.get("core_py", ""))
            laws = list(resp.data.get("laws", ()))
            design_notes = str(resp.data.get("design_notes", ""))
            materialize_ruleset(staging, core_py, laws, version=1, created_by="genesis")
            vres = validator(staging)
            if vres.ok:
                if out_dir.exists():
                    shutil.rmtree(out_dir)
                staging.rename(out_dir)
                law_ids = [str(law.get("id", "")) for law in laws if law.get("id")]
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
        law_ids = [
            "iron_momentum",
            "blood_tithe",
            "ember_ash",
            "arcane_echo",
            "pack_fury",
            "blessed_vigor",
        ]

    # 3. Pantheon.
    pantheon = list(DEFAULT_PANTHEON)
    if budget.can_spend("genesis"):
        pan_prompt = render_prompt(
            "pantheon",
            world_concept_json=wc_json,
            law_ids=", ".join(law_ids),
        )
        req = AIRequest(
            role="genesis",
            kind="pantheon",
            schema_id="pantheon",
            prompt=pan_prompt,
            context={"world_name": world_concept.get("name", ""), "laws": law_ids},
            max_latency_s=45.0,
        )
        resp = await provider.generate(req)
        budget.record("genesis", resp.usage)
        if resp.error is None and isinstance(resp.data, dict):
            ok_pan, pan_errs = validate_pantheon(resp.data)
            if ok_pan:
                pantheon = list(resp.data["gods"])
            else:
                errors.extend(pan_errs)
        elif resp.error:
            errors.append(f"pantheon: {resp.error}")

    return GenesisResult(
        world_concept=world_concept,
        rules_dir=out_dir,
        pantheon=pantheon,
        used_fallback=used_fallback,
        repair_attempts=repair_attempts,
        errors=errors,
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
            f"{class_def.get('name', 'traveler')}, enters {world_concept.get('name', 'the realm')} "
            "seeking truth among forgotten laws."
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
    if provider is None or budget is None or not budget.can_spend("flavor"):
        return fallback

    prompt = render_prompt(
        "character_backstory",
        world_concept_json=json.dumps(world_concept),
        player_name=player_name,
        race_name=race_def.get("name", "Human"),
        race_desc=race_def.get("desc", ""),
        class_name=class_def.get("name", "Fighter"),
        class_desc=class_def.get("desc", ""),
    )
    req = AIRequest(
        role="flavor",
        kind="character_backstory",
        schema_id="character_backstory",
        prompt=prompt,
        context={"player_name": player_name, "world": world_concept.get("name", "")},
        max_latency_s=30.0,
    )
    resp = await provider.generate(req)
    budget.record("flavor", resp.usage)
    if resp.error is None and isinstance(resp.data, dict):
        ok_text, _ = check_content_ceiling(json.dumps(resp.data))
        if ok_text and resp.data.get("backstory"):
            return resp.data
    return fallback
