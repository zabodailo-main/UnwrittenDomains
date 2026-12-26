"""Versioned ruleset manifests and SHA-256 tamper verification."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from udom.rules.api import API_VERSION

MANIFEST_NAME = "manifest.json"


@dataclass(frozen=True)
class RulesetManifest:
    """Integrity manifest describing one versioned ``rules/v{N}/`` directory."""

    api_version: int
    version: int
    parent: int | None
    created_by: str
    files: dict[str, str]
    laws: list[str]


@dataclass
class ManifestVerifyResult:
    """Outcome of verifying a ruleset directory against its ``manifest.json``."""

    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def hash_file(path: Path) -> str:
    """Compute SHA-256 hex digest of ``path``."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _collect_rule_files(rules_dir: Path) -> tuple[dict[str, str], list[str]]:
    files: dict[str, str] = {}
    laws: list[str] = []
    core = rules_dir / "core.py"
    if core.is_file():
        files["core.py"] = hash_file(core)
    laws_dir = rules_dir / "laws"
    if laws_dir.is_dir():
        for py in sorted(laws_dir.glob("*.py")):
            if py.name == "__init__.py":
                continue
            rel = f"laws/{py.name}"
            files[rel] = hash_file(py)
            if py.name.startswith("law_"):
                laws.append(py.stem.removeprefix("law_"))
    return files, laws


def build_manifest(
    rules_dir: Path,
    *,
    version: int = 1,
    parent: int | None = None,
    created_by: str = "stock",
) -> RulesetManifest:
    """Compute a ``RulesetManifest`` covering ``core.py`` and all ``laws/*.py``."""
    target = Path(rules_dir)
    if not (target / "core.py").is_file():
        raise FileNotFoundError(f"core.py not found in {target}")
    files, laws = _collect_rule_files(target)
    return RulesetManifest(
        api_version=API_VERSION,
        version=version,
        parent=parent,
        created_by=created_by,
        files=files,
        laws=laws,
    )


def write_manifest(rules_dir: Path, manifest: RulesetManifest) -> Path:
    """Write ``manifest.json`` inside ``rules_dir``."""
    out = Path(rules_dir) / MANIFEST_NAME
    out.write_text(json.dumps(asdict(manifest), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return out


def verify_manifest(rules_dir: Path) -> ManifestVerifyResult:
    """Verify every file hash and law listing against ``manifest.json``."""
    target = Path(rules_dir)
    manifest_path = target / MANIFEST_NAME
    if not manifest_path.is_file():
        return ManifestVerifyResult([f"missing {MANIFEST_NAME}"])
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return ManifestVerifyResult([f"invalid {MANIFEST_NAME}: {exc}"])
    if not isinstance(data, dict):
        return ManifestVerifyResult([f"{MANIFEST_NAME} must be a JSON object"])

    errors: list[str] = []
    if int(data.get("api_version", -1)) != API_VERSION:
        errors.append(
            f"api_version mismatch: got {data.get('api_version')!r}, expected {API_VERSION}"
        )

    listed_files = data.get("files")
    if not isinstance(listed_files, dict) or not listed_files:
        errors.append("manifest 'files' must be a non-empty dict")
        return ManifestVerifyResult(errors)

    # Check all listed files exist and match SHA-256.
    for rel, expected_hash in sorted(listed_files.items()):
        fp = target / str(rel)
        if not fp.is_file():
            errors.append(f"missing listed file: {rel}")
            continue
        actual_hash = hash_file(fp)
        if actual_hash != expected_hash:
            errors.append(
                f"hash mismatch for {rel}: expected {expected_hash[:12]}, got {actual_hash[:12]}"
            )

    # Check for unexpected extra .py files anywhere under target.
    for py in sorted(target.rglob("*.py")):
        if py.name == "__init__.py":
            continue
        rel = py.relative_to(target).as_posix()
        if rel not in listed_files:
            errors.append(f"unlisted extra python file: {rel}")

    # Check declared law list matches laws/law_*.py files.
    _, actual_laws = _collect_rule_files(target)
    listed_laws = sorted(str(x) for x in data.get("laws", ()))
    if listed_laws != sorted(actual_laws):
        errors.append(f"laws mismatch: manifest={listed_laws}, disk={sorted(actual_laws)}")

    return ManifestVerifyResult(errors)
