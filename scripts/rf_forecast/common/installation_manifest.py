"""Owned runtime inventory shared by RF diagnostics and installation tooling.

This module lives inside the distributed runtime. It reads only the previously
owned skill files and never includes output, tests, tools or cache residue.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from rf_forecast.common.runtime_layout import package_directory, skill_root

ROOT_FILES = (".gitignore", "CHANGELOG.md", "SKILL.md")
ROOT_DIRECTORIES = ("agents", "config", "references", "scripts")
IGNORED_PARTS = {"__pycache__", ".mypy_cache", ".pytest_cache", ".ruff_cache"}
# Historical engineering fixtures retained in the repository but never shipped.
# Existing installations may retain an old copy; they are neither owned nor
# imported by the delivered runtime.
RETIRED_RUNTIME_FILES = {
    "scripts/processing_demand.py",
    # WU-1304 canary reads a CWP SQLite catalog and is not a runtime entry.
    # It stays in the repository as historical review material only.
    "scripts/processed_artifact_canary.py",
}


def _owned_file(path: Path, root: Path) -> bool:
    return (path.is_file()
            and not any(part in IGNORED_PARTS or part.endswith(".egg-info")
                        for part in path.relative_to(root).parts)
            and path.suffix not in {".pyc", ".pyo"})


def installable_files(root: Path) -> list[Path]:
    """Return the closed file set owned by this skill's runtime package."""
    files = [root / name for name in ROOT_FILES]
    for directory in ROOT_DIRECTORIES:
        base = root / directory
        if not base.is_dir():
            raise FileNotFoundError(f"missing installable directory: {base}")
        files.extend(path for path in base.rglob("*")
            if _owned_file(path, root) and path.relative_to(root).as_posix() not in RETIRED_RUNTIME_FILES)
    missing = [path for path in files if not path.is_file()]
    if missing:
        raise FileNotFoundError(f"missing installable file: {missing[0]}")
    return sorted(set(files))


def manifest(root: Path) -> dict[str, str]:
    """Bind both the owned path inventory and each actual file's bytes."""
    return {path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in installable_files(root)}


def manifest_sha256(root: Path) -> str:
    content = json.dumps(manifest(root), ensure_ascii=False, sort_keys=True,
                         separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(content).hexdigest()


def runtime_manifest_sha256() -> str:
    """Hash the plain skill closure or the installed distribution's own bytes."""
    root = skill_root()
    if root is not None:
        return manifest_sha256(root)
    package = package_directory()
    files = sorted(path for path in package.rglob("*") if _owned_file(path, package))
    digest = hashlib.sha256()
    for path in files:
        digest.update(path.relative_to(package).as_posix().encode("utf-8"))
        digest.update(b"\x00")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()
