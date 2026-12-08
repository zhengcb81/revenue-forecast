"""Drift patrol (R6.4) — scheduled self-checks across versions, installations,
configs, docs, and dependencies.  Any red item -> exit code 1.

Checks:
  1. Version drift: Unreleased CHANGELOG entries older than 14 days (N-08).
  2. Installation drift: revenue sync check (all targets).
  3. Config drift: company-wiki config_doctor (adjacent checkout, when present).
  4. Doc drift: SKILL.md still references removed/legacy modules (R3 guard).
  5. Dependency drift: filing-fetch CLI contract snapshot vs installed copy.

Usage:
    python tools/drift_patrol.py [--json]
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING or __package__:
    from .rf_owner_runtime import cli_bootstrap
else:
    from rf_owner_runtime import cli_bootstrap


import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from rf_forecast.common.settings import (
    ENV_COMPANY_WIKI_ROOT,
    ENV_FILING_FETCH_ROOT,
    SettingsError,
    parse_optional_path,
)

ROOT = Path(__file__).resolve().parents[1]


def _resolve_optional_root(explicit: Path | None, env_name: str) -> Path | None:
    if explicit is not None:
        return explicit
    return parse_optional_path(os.environ.get(env_name), name=env_name)


def _run(command: list[str], cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        command,
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )


def check_version_drift() -> list[str]:
    """Unreleased entries older than 14 days are versioning debt (N-08)."""
    changelog = ROOT / "CHANGELOG.md"
    if not changelog.is_file():
        return ["CHANGELOG.md missing"]
    text = changelog.read_text(encoding="utf-8")
    if "Unreleased" not in text:
        return []
    problems: list[str] = []
    from datetime import date

    today = date.today()
    for match in re.finditer(r"(\d{4}-\d{2}-\d{2})", text):
        year, month, day = map(int, match.groups()[0].split("-"))
        age = (today - date(year, month, day)).days
        if age > 14:
            problems.append(
                f"CHANGELOG entry {match.group(1)} is {age} days old while still "
                "marked Unreleased — bump the version (R7 discipline)"
            )
            break
    return problems


def check_installation_drift() -> list[str]:
    completed = _run(
        [sys.executable, str(ROOT / "tools" / "sync_installations.py")], ROOT
    )
    if completed.returncode != 0:
        return ["installation sync drift:" + completed.stdout[-400:]]
    return []


def check_config_drift(company_wiki_root: Path | None = None) -> list[str]:
    try:
        wiki = _resolve_optional_root(company_wiki_root, ENV_COMPANY_WIKI_ROOT)
    except SettingsError as exc:
        return [str(exc)]
    if wiki is None:
        return []  # explicit company-wiki root not supplied; standalone mode
    doctor = wiki / "scripts" / "config_doctor.py"
    if not doctor.is_file():
        return [f"configured company-wiki root lacks scripts/config_doctor.py: {wiki}"]
    completed = _run([sys.executable, str(doctor)], wiki)
    if completed.returncode != 0:
        return ["company-wiki config unhealthy:" + completed.stdout[-400:]]
    return []


def check_doc_drift() -> list[str]:
    skill = ROOT / "SKILL.md"
    if skill.is_file() and "filing_acquisition" in skill.read_text(encoding="utf-8"):
        return ["SKILL.md still references the removed legacy filing owner (R3)"]
    return []


def check_dependency_drift(filing_fetch_root: Path | None = None) -> list[str]:
    try:
        filing = _resolve_optional_root(filing_fetch_root, ENV_FILING_FETCH_ROOT)
    except SettingsError as exc:
        return [str(exc)]
    if filing is None:
        return []  # explicit filing-fetch root not supplied; standalone mode
    installed_path = filing / "scripts" / "filing_fetch_client.py"
    if not installed_path.is_file():
        return [f"configured filing-fetch root lacks scripts/filing_fetch_client.py: {filing}"]
    client = ROOT / "scripts" / "filing_fetch_client.py"
    canonical = client.read_text(encoding="utf-8") if client.is_file() else ""
    installed = installed_path.read_text(encoding="utf-8")
    if canonical and canonical != installed:
        return ["filing-fetch client contract drifted from revenue's copy"]
    return []


# --- ZR-907: schema version literal + manifest reference-hash gates ---------

# "3.6" was purged from docs/help by ZR-703; the only legal remaining
# occurrences are the SUPPORTED/EMIT enums in constants.py and
# schema_compatibility.py (schema source of truth).
KNOWN_LEGACY_SCHEMAS = ("3.6",)
SCHEMA_SOURCE_FILES = {"constants.py", "schema_compatibility.py"}


def check_schema_drift() -> list[str]:
    """Stale 'schema 3.6' doc/help literals outside the schema source files
    are drift (ZR-703 cleaned them once; this gate keeps them gone)."""
    problems: list[str] = []
    for path in sorted((ROOT / "scripts").rglob("*.py")):
        if path.name in SCHEMA_SOURCE_FILES:
            continue
        for number, line in enumerate(
                path.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r'["\']3\.6["\']', line):
                problems.append(
                    f"{path.relative_to(ROOT)}:{number}: stale schema "
                    f"literal '3.6'")
    return problems


def check_manifest_drift() -> list[str]:
    """Referenced-file hashes must match the machine manifest (uc).
    Uses --mtime off (clean-checkout mode) because git operations on Windows
    touch file mtimes without changing content, causing false positives."""
    uc_root = ROOT / "assurance" / "unified_completion"
    completed = _run(
        [sys.executable, "-m", "uc.cli", "manifest-verify", "--mtime", "off"],
        uc_root,
    )
    if completed.returncode != 0:
        return ["machine manifest drift:" + (completed.stderr or completed.stdout)[-300:]]
    return []


def patrol(
    *,
    company_wiki_root: Path | None = None,
    filing_fetch_root: Path | None = None,
) -> list[dict]:
    checks = {
        "version": check_version_drift,
        "installation": check_installation_drift,
        "config": lambda: check_config_drift(company_wiki_root),
        "docs": check_doc_drift,
        "dependencies": lambda: check_dependency_drift(filing_fetch_root),
        "schema": check_schema_drift,      # ZR-907
        "manifest": check_manifest_drift,  # ZR-907
    }
    results = []
    for name, fn in checks.items():
        problems = fn()
        results.append({"check": name, "problems": problems, "ok": not problems})
    return results


def main() -> int:
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None:
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):  # pragma: no cover - non-reconfigurable
            pass
    parser = argparse.ArgumentParser(description="Drift patrol (R6.4)")
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--company-wiki-root",
        type=Path,
        default=None,
        help=f"explicit company-wiki checkout root (or set {ENV_COMPANY_WIKI_ROOT})",
    )
    parser.add_argument(
        "--filing-fetch-root",
        type=Path,
        default=None,
        help=f"explicit filing-fetch checkout root (or set {ENV_FILING_FETCH_ROOT})",
    )
    parser.add_argument(
        "--require-siblings",
        action="store_true",
        help="fail fast if company-wiki or filing-fetch root is not explicitly configured",
    )
    args = parser.parse_args()
    if args.require_siblings:
        try:
            wiki = _resolve_optional_root(args.company_wiki_root, ENV_COMPANY_WIKI_ROOT)
            filing = _resolve_optional_root(args.filing_fetch_root, ENV_FILING_FETCH_ROOT)
        except SettingsError as exc:
            parser.error(str(exc))
        if wiki is None or filing is None:
            parser.error(
                f"--require-siblings requires both --company-wiki-root/{ENV_COMPANY_WIKI_ROOT} "
                f"and --filing-fetch-root/{ENV_FILING_FETCH_ROOT}"
            )
    results = patrol(
        company_wiki_root=args.company_wiki_root,
        filing_fetch_root=args.filing_fetch_root,
    )
    problems = [entry for entry in results if entry["problems"]]
    if args.json:
        print(json.dumps({"ok": not problems, "results": results}, indent=2, sort_keys=True))
        return 1 if problems else 0
    for entry in results:
        marker = "OK  " if not entry["problems"] else "FAIL"
        print(f"{marker} {entry['check']}")
        for problem in entry["problems"]:
            print(f"     {problem}")
    return 1 if problems else 0


if __name__ == "__main__":
    with cli_bootstrap(__file__):
        sys.exit(main())
