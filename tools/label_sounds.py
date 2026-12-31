"""Let models listen to the sounds of places and label them (development only, needs ``agy``).

The models get numbered files in random order and never see the names, so that they judge what is
heard and not what was meant. The answers go to a JSON file; ``--apply`` writes the labels that
two models agree on into ``places.json``.
"""

from __future__ import annotations

import argparse
import json
import random
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from udom.sound.library import FLAVORS, place_names, place_sounds
from udom.sound.synth import render_sound, write_wav

PLACES = Path(__file__).resolve().parents[1] / "src/udom/sound/places.json"
MODELS = ("gemini-helium-medium", "gemini-4-neon-medium")
BATCH = 10
SETTINGS = {
    "permissions": {
        "deny": ["command(*)", "write_file(*)", "write(*)", "edit_file(*)", "search_web(*)"],
        "allow": ["read_file(*)", "read(*)", "view_file(*)"],
    }
}
SCHEMA = {
    "type": "object",
    "properties": {
        "sounds": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "file": {"type": "string"},
                    "heard": {"type": "string"},
                    **{flavor: {"type": "integer"} for flavor in FLAVORS},
                },
                "required": ["file", "heard", *FLAVORS],
            },
        }
    },
    "required": ["sounds"],
}
PROMPT = f"""Open each of these audio files with your file viewing tool and listen to it:
{{files}}

They are synthetic background sounds of a game. For each file give:
- heard: what a player would take it for, in a few words. Be honest: if it sounds like an engine, \
a passing car, an alarm or another machine, say so.
- a score from 0 (not at all) to 3 (strongly) for each of: {", ".join(FLAVORS)}.
  technological = machine, engine, electronics, laser, alarm, modern vehicle. A bell, a cart or a \
hammer is not technological.
  epic = vast and mighty. heroic = noble, bright, rousing. awkward = funny, clumsy, silly.
  eerie = uncanny, threatening. peaceful = calm, pleasant.
Judge only what you hear. If you can't hear a file, leave it out."""


def _listen(folder: Path, files: list[str], model: str) -> dict[str, dict[str, Any]]:
    done = subprocess.run(
        [
            "agy", "-p", PROMPT.format(files=" ".join(files)), "--model", model,
            "--settings", json.dumps(SETTINGS), "--json-schema", json.dumps(SCHEMA),
            "--output-format", "json", "--print-timeout", "280s",
        ],
        cwd=folder, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False,
    )  # fmt: skip
    try:
        answer = json.loads(done.stdout)
        data = answer.get("structured_output") or json.loads(answer["response"])
        found = {Path(s["file"]).name: s for s in data["sounds"]}
    except (KeyError, TypeError, ValueError):
        print(f"{model}: no answer for {files[0]}...: {done.stdout[:200]} {done.stderr[:200]}")
        return {}
    print(f"{model}: {len(found)} of {len(files)}, {answer.get('usage', {}).get('total_tokens')}")
    return found


def listen(out: Path) -> None:
    """Ask every model about every sound and store what it says."""
    names = [(place, name) for place in place_names() for name in place_sounds(place)]
    random.Random(7).shuffle(names)
    result: dict[str, dict[str, Any]] = {f"{place}/{name}": {} for place, name in names}
    with tempfile.TemporaryDirectory(prefix="udom-ear-") as tmp:
        folder = Path(tmp)
        files = {f"{n:03}.wav": f"{place}/{name}" for n, (place, name) in enumerate(names)}
        for file, (place, name) in zip(files, names, strict=True):
            samples = render_sound(place_sounds(place)[name])
            write_wav(folder / file, samples, gain=0.8 / max(map(abs, samples)))
        batches = [list(files)[i : i + BATCH] for i in range(0, len(files), BATCH)]
        jobs = [(batch, model) for model in MODELS for batch in batches]
        with ThreadPoolExecutor(4) as pool:
            for (_, model), found in zip(
                jobs, pool.map(lambda job: _listen(folder, *job), jobs), strict=True
            ):
                for file, said in found.items():
                    if file in files:
                        result[files[file]][model] = {k: said.get(k) for k in ("heard", *FLAVORS)}
    out.write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")


def flavors_of(said: dict[str, dict[str, Any]]) -> list[str]:
    """Return the labels that all models agree on. A machine must be heard clearly."""
    labels = []
    for flavor in FLAVORS:
        scores = [int(s.get(flavor) or 0) for s in said.values()]
        enough = 4 if flavor == "technological" else 3
        if len(scores) > 1 and min(scores) >= 1 and sum(scores) >= enough:
            labels.append(flavor)
    return labels


def apply(source: Path) -> None:
    """Write the labels into ``places.json``, one sound per line as before."""
    lines = PLACES.read_text(encoding="utf-8").split("\n")
    said = json.loads(source.read_text(encoding="utf-8"))
    place = ""
    for at, line in enumerate(lines):
        if line.startswith('  "'):
            place = line.split('"')[1]
        if line.startswith('      "'):
            comma = "," if line.endswith(",") else ""
            entry = json.loads("{" + line.strip().rstrip(",") + "}")
            ((name, recipe),) = entry.items()
            recipe["flavors"] = flavors_of(said.get(f"{place}/{name}", {}))
            lines[at] = f"      {json.dumps(name)}: {json.dumps(recipe)}{comma}"
    PLACES.write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path, help="where the answers are kept")
    parser.add_argument("--apply", action="store_true", help="use the answers in the file")
    args = parser.parse_args()
    if args.apply:
        apply(args.file)
    else:
        listen(args.file)
