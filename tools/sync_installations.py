"""Hash-check or atomically synchronize the installable revenue skill.

Packaging responsibility (G3-RF-ASSURANCE): the package is delimited by what
the skill's own entry points actually need — ``SKILL.md``, ``agents/``,
``config/``, ``references/`` and ``scripts/``.  Repository engineering
controls (``tools/``, ``tests/``, ``assurance/``, ``audit_review/``,
``.github/``) stay in the repository: an installation that was byte-equal
to a copy of them was never thereby usable, and copying the engineering
control plane into every installation is not a fix.  A static closure scan
of the shipped runtime confirms nothing under it imports or opens
``tests/`` or ``tools/``.

``check`` (the default) never writes.  An explicit ``--apply`` updates only
the files this package owns, staging them under a tmp directory and
replacing them one at a time, so unknown files, user configuration,
``output`` and any repository-only residue already on disk survive.
``installation_diff`` compares the responsible runtime only: residue is
neither drift nor a licence to keep shipping it.

Selective installation (G5-RF-INSTALL): a repeatable ``--file <relative>``
restricts check, ``--plan`` and ``--apply`` to that subset of the installable
closure, ``--plan`` prints a zero-write ``rf-install-plan/1`` value, and
``--json`` prints exactly one ``rf-install-result/1`` value on stdout with
diagnostics on stderr.  Only files whose bytes actually differ are staged and
replaced, each replacement is a single atomic ``os.replace``, a failed batch
reports written / not-written / conflict lists without claiming a rollback,
and re-running against the current differences converges on the remainder.
This tool is an explicit engineering command: nothing here runs implicitly
while a forecast executes.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING or __package__:
    from .rf_owner_runtime import cli_bootstrap
else:
    from rf_owner_runtime import cli_bootstrap


import argparse
import contextlib
import hashlib
import json
import os
import shutil
import stat
import sys
import tempfile
from pathlib import Path, PurePosixPath
from typing import Any


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from rf_forecast.common.installation_manifest import (  # noqa: E402
    IGNORED_PARTS as IGNORED_PARTS,
    ROOT_DIRECTORIES as ROOT_DIRECTORIES,
    ROOT_FILES as ROOT_FILES,
    installable_files as installable_files,
    manifest as manifest,
)
from rf_forecast.common.owner_atomic_io import replace_file_bytes  # noqa: E402
from rf_forecast.common.strict_json import StrictJsonError, loads_strict_object  # noqa: E402

SKILL_NAME = "revenue-forecast"
PRESERVED_INSTALLATION_DIRECTORIES = {"output"}
INSTALL_MANIFEST_FILE = ".skill-install-manifest.json"
INSTALL_MANIFEST_SCHEMA = "rf-install-manifest/1"
# Phase 4 RF-02: all four supported global skill roots, resolved lazily so an
# explicit --destination never touches Path.home().
DEFAULT_DESTINATION_SUFFIXES: tuple[tuple[str, ...], ...] = (
    (".agents", "skills"),
    (".claude", "skills"),
    (".codex", "skills"),
    (".gemini", "config", "skills"),
)


def default_destinations(home: Path | None = None) -> tuple[Path, ...]:
    """Resolve all four global skill installation roots lazily."""
    base = Path.home() if home is None else Path(home)
    return tuple(base.joinpath(*parts) for parts in DEFAULT_DESTINATION_SUFFIXES)


def __getattr__(name: str) -> Any:
    if name == "DEFAULT_DESTINATIONS":
        return default_destinations()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | {"DEFAULT_DESTINATIONS"})

PLAN_SCHEMA = "rf-install-plan/1"
RESULT_SCHEMA = "rf-install-result/1"

_STATUS_ORDER = {"completed": 0, "partial": 1, "failed": 2}


class ScopeError(ValueError):
    """A requested ``--file`` scope entry is not an installable relative path."""


class _SourceChangedError(Exception):
    """The bytes read from the canonical source changed during this operation."""


def _is_owned_subtree(relative: str) -> bool:
    if not relative or relative.startswith("/") or "\\" in relative:
        return False
    parts = PurePosixPath(relative).parts
    if not parts or any(part in ("", ".", "..") for part in parts):
        return False
    if relative in ROOT_FILES:
        return True
    return len(parts) >= 2 and parts[0] in ROOT_DIRECTORIES


def _is_reparse_point(info: os.stat_result) -> bool:
    flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    return bool(flag and (getattr(info, "st_file_attributes", 0) & flag))


def _validate_manifest_path(target: Path, *, allow_missing: bool) -> Path | None:
    """Return the install manifest path after rejecting symlinks/reparse points and escapes."""
    base = os.path.realpath(target)
    manifest_path = target / INSTALL_MANIFEST_FILE
    info: os.stat_result | None = None
    try:
        info = os.lstat(manifest_path)
    except FileNotFoundError:
        info = None
    if info is None:
        if not allow_missing:
            return None
        if not _within(base, os.path.realpath(manifest_path.parent)):
            raise OSError(f"install manifest parent escapes installation target: {manifest_path}")
        return manifest_path
    if stat.S_ISLNK(info.st_mode) or _is_reparse_point(info):
        raise OSError(f"install manifest must not be a symlink: {manifest_path}")
    if not stat.S_ISREG(info.st_mode):
        raise OSError(f"install manifest must be a regular file: {manifest_path}")
    if not _within(base, os.path.realpath(manifest_path)):
        raise OSError(f"install manifest escapes installation target: {manifest_path}")
    return manifest_path


def _present_owned_entry(target: Path, relative: str) -> bool:
    """Return True if ``relative`` exists as a file or symlink strictly within ``target``."""
    if not _is_owned_subtree(relative):
        return False
    base = os.path.realpath(target)
    current = target
    parts = PurePosixPath(relative).parts
    for part in parts[:-1]:
        current = current / part
        try:
            info = os.lstat(current)
        except OSError:
            return False
        if not _within(base, os.path.realpath(current)):
            return False
        if stat.S_ISLNK(info.st_mode) or _is_reparse_point(info):
            if not current.is_dir():
                return False
        elif not stat.S_ISDIR(info.st_mode):
            return False
    leaf = current / parts[-1]
    try:
        leaf_info = os.lstat(leaf)
    except OSError:
        return False
    if stat.S_ISLNK(leaf_info.st_mode) or _is_reparse_point(leaf_info):
        return True
    if stat.S_ISREG(leaf_info.st_mode):
        return _within(base, os.path.realpath(leaf))
    return False


def read_install_manifest(target: Path) -> set[str] | None:
    """Read the persisted managed-file inventory from an installed target, if present."""
    try:
        manifest_path = _validate_manifest_path(target, allow_missing=False)
    except OSError:
        return None
    if manifest_path is None:
        return None
    try:
        payload = loads_strict_object(manifest_path.read_bytes())
    except (OSError, StrictJsonError):
        return None
    if payload.get("schema") != INSTALL_MANIFEST_SCHEMA:
        return None
    files = payload.get("managed_files")
    if not isinstance(files, list):
        return None
    return {item for item in files if isinstance(item, str) and _is_owned_subtree(item)}


def _persist_install_manifest(target: Path, managed_paths: list[str]) -> None:
    """Atomically record managed paths inside owned subtrees after a write or full seed."""
    if not managed_paths:
        return
    manifest_path = _validate_manifest_path(target, allow_missing=True)
    if manifest_path is None:
        raise OSError(f"install manifest path unavailable: {target}")
    existing = read_install_manifest(target) or set()
    kept_existing = {
        rel for rel in existing if _present_owned_entry(target, rel)
    }
    managed = sorted(
        kept_existing | {rel for rel in managed_paths if _is_owned_subtree(rel)}
    )
    payload = (
        json.dumps(
            {
                "schema": INSTALL_MANIFEST_SCHEMA,
                "skill": SKILL_NAME,
                "managed_files": managed,
            },
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n"
    ).encode("utf-8")
    if manifest_path.is_file():
        try:
            if manifest_path.read_bytes() == payload:
                return
        except OSError:
            pass
    replace_file_bytes(
        manifest_path,
        payload,
        before_replace=lambda: _validate_manifest_path(target, allow_missing=True),
    )


def orphan_files(canonical: Path, destination: Path) -> list[str]:
    """Return retired previously-managed files still present inside owned subtrees.

    User-created files (e.g. ``config/user_local.json``, ``output/*``,
    ``NOTES.md``) are never in ``.skill-install-manifest.json`` and are never
    flagged or touched.
    """
    target = Path(destination) / SKILL_NAME
    if not target.is_dir():
        return []
    previous = read_install_manifest(target)
    if previous is None:
        return []
    expected = set(manifest(canonical))
    return sorted(
        rel
        for rel in (previous - expected)
        if _present_owned_entry(target, rel)
    )


def _installed_manifest(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in root.rglob("*")
        if path.is_file()
        and path.relative_to(root).as_posix() != INSTALL_MANIFEST_FILE
        and not (set(path.relative_to(root).parts) & IGNORED_PARTS)
        and not (set(path.relative_to(root).parts) & PRESERVED_INSTALLATION_DIRECTORIES)
        and path.suffix not in {".pyc", ".pyo"}
    }


def installation_diff(canonical: Path, destination: Path) -> list[str]:
    """Drift of the RESPONSIBLE runtime plus retired managed orphans.

    Only files this package owns (or previously installed per
    ``.skill-install-manifest.json`` inside owned subtrees) are compared.
    User configuration, credentials, ``output``, and untracked residue are
    never flagged or touched.
    """
    expected = manifest(canonical)
    target = destination / SKILL_NAME
    if not target.is_dir():
        # No installation at this target = nothing to drift (CI runners and
        # fresh machines have no copies; pre-commit on the author machine does).
        return []
    actual = _installed_manifest(target)
    drifted = {key for key, digest in expected.items() if actual.get(key) != digest}
    orphans = set(orphan_files(canonical, destination))
    return sorted(drifted | orphans)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _sha_or_none(path: Path) -> str | None:
    """SHA-256 of ``path`` when it is a readable regular file, else ``None``.

    ``None`` means "there is no regular file here".  An existing file that
    cannot be read raises, so a target whose bytes cannot be verified is never
    mistaken for an empty one and never silently overwritten.
    """
    if path.is_file():
        return _sha(path)
    return None


def _within(base: str, candidate: str) -> bool:
    base_folded = os.path.normcase(base)
    candidate_folded = os.path.normcase(candidate)
    return candidate_folded == base_folded or candidate_folded.startswith(
        base_folded + os.sep
    )


def _target_file(target: Path, relative: str) -> Path:
    """Locate ``relative`` under ``target``, rejecting an escaping link.

    A symlink or Windows reparse point on any component that leaves the
    installation target is a bad input, not a permission problem, so it is
    rejected while the whole scope is still being validated — before any
    destination is written.
    """
    base = os.path.realpath(target)
    current = target
    for part in PurePosixPath(relative).parts:
        current = current / part
        if not _within(base, os.path.realpath(current)):
            raise ScopeError(
                f"--file escapes the installation target through a link: {relative}"
            )
    return target / relative


def resolve_file_scope(canonical: Path, requested: list[str]) -> list[str]:
    """Validate, deduplicate and sort a requested ``--file`` scope.

    Every entry must be a repository-relative path that belongs to
    ``installable_files(canonical)``.  Absolute paths, ``..``, directory names
    and anything outside the closure are rejected here, so a bad scope never
    reaches a destination.
    """
    closure = {
        path.relative_to(canonical).as_posix() for path in installable_files(canonical)
    }
    chosen: set[str] = set()
    for raw in requested:
        text = str(raw).strip()
        if not text:
            raise ScopeError("--file requires a non-empty relative path")
        text = text.replace("\\", "/")
        while text.startswith("./"):
            text = text[2:]
        if text.startswith("/") or (len(text) > 1 and text[1] == ":"):
            raise ScopeError(
                f"--file must be a relative path inside the skill package: {raw}"
            )
        parts = [part for part in text.split("/") if part not in ("", ".")]
        if any(part == ".." for part in parts):
            raise ScopeError(f"--file must not contain '..': {raw}")
        relative = "/".join(parts)
        if not relative:
            raise ScopeError(f"--file must name a file: {raw}")
        source = canonical / relative
        if source.is_dir():
            raise ScopeError(f"--file names a directory: {relative}")
        if relative not in closure:
            raise ScopeError(
                f"--file is outside the installable runtime closure: {relative}"
            )
        chosen.add(relative)
    if not chosen:
        raise ScopeError("--file requires at least one path")
    return sorted(chosen)


def _scope_paths(canonical: Path, selected: list[str] | None) -> list[str]:
    if selected is not None:
        return list(selected)
    return [
        path.relative_to(canonical).as_posix() for path in installable_files(canonical)
    ]


def plan_target(
    canonical: Path, destination: Path, selected: list[str] | None = None
) -> dict:
    """Read-only per-destination plan.  Creates nothing, writes nothing.

    For every selected relative path the entry records ``operation`` (one of
    ``new`` / ``replace`` / ``unchanged``), ``before_sha256`` (``None`` when
    there is no readable installed file), ``source_sha256`` and ``size``, plus
    the target's ``selected_drift`` and ``unselected_drift`` counts.
    """
    destination = Path(destination)
    target = destination / SKILL_NAME
    scope = _scope_paths(canonical, selected)
    installed = target.is_dir()
    entries: list[dict] = []
    selected_drift = 0
    for relative in scope:
        source_bytes = (canonical / relative).read_bytes()
        source_sha = hashlib.sha256(source_bytes).hexdigest()
        if installed:
            path = _target_file(target, relative)
            exists = path.exists()
            before = _sha_or_none(path)
        else:
            exists = False
            before = None
        if before is None:
            operation = "new" if not exists else "replace"
        elif before == source_sha:
            operation = "unchanged"
        else:
            operation = "replace"
        if operation != "unchanged":
            selected_drift += 1
        entries.append(
            {
                "path": relative,
                "operation": operation,
                "before_sha256": before,
                "source_sha256": source_sha,
                "size": len(source_bytes),
            }
        )
    drift = set(installation_diff(canonical, destination))
    return {
        "destination": str(destination),
        "target": str(target),
        "installed": installed,
        "selected_drift": selected_drift,
        "unselected_drift": len(drift - set(scope)),
        "files": entries,
    }


def build_plan(
    canonical: Path, selected: list[str] | None, targets: list[dict]
) -> dict:
    """Assemble the ``rf-install-plan/1`` document for one invocation."""
    return {
        "schema": PLAN_SCHEMA,
        "canonical": str(canonical),
        "selected": _scope_paths(canonical, selected),
        "targets": list(targets),
    }


def _stage_and_replace(
    source: Path, staged: Path, final: Path, expected_sha: str
) -> None:
    """Stage ``source`` and swap it in atomically via ``owner_atomic_io``.

    The staged bytes are hashed before they are published, so a source that
    changed while it was being copied surfaces as an explicit conflict instead
    of silently landing.  ``replace_file_bytes`` fsyncs the temp file, retries
    transient Windows WinError {5, 32, 33} locks, and cleans up temp residue.
    """
    staged.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, staged)
    data = staged.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected_sha:
        raise _SourceChangedError("canonical source changed during this operation")
    replace_file_bytes(final, data)


def apply_target(
    canonical: Path,
    destination: Path,
    target_plan: dict,
    *,
    seed_manifest: bool = False,
) -> dict:
    """Execute one planned target, re-verifying bytes immediately before each swap.

    Nothing is written from a stale plan: the canonical source and the
    installed target are re-hashed right before the replacement, and a
    difference on either side is reported as a conflict rather than
    overwritten.  Files whose bytes already match are left completely alone —
    no staging copy, no ``os.replace``, mtime and size untouched.
    """
    destination = Path(destination)
    target = Path(target_plan["target"])
    planned = {entry["path"]: entry for entry in target_plan["files"]}
    scope = [entry["path"] for entry in target_plan["files"]]

    written: list[str] = []
    unchanged: list[str] = []
    failed: list[dict] = []
    conflicts: list[str] = []

    to_write = [
        relative for relative in scope if planned[relative]["operation"] != "unchanged"
    ]
    # ExitStack owns exactly this invocation's stage directory, so only that
    # directory is cleaned — never another process's ``.syncing`` siblings.
    with contextlib.ExitStack() as stack:
        stage: Path | None = None
        if to_write:
            destination.mkdir(parents=True, exist_ok=True)
            target.mkdir(parents=True, exist_ok=True)
            stage = (
                Path(
                    stack.enter_context(
                        tempfile.TemporaryDirectory(
                            prefix=f".{SKILL_NAME}-stage-", dir=destination
                        )
                    )
                )
                / SKILL_NAME
            )
            stage.mkdir()
        for relative in scope:
            entry = planned[relative]
            source = canonical / relative
            final = target / relative
            try:
                source_sha = _sha(source)
            except OSError as exc:
                failed.append(
                    {
                        "path": relative,
                        "reason": "read_error",
                        "detail": f"{type(exc).__name__}: {exc}",
                    }
                )
                continue
            if source_sha != entry["source_sha256"]:
                failed.append(
                    {
                        "path": relative,
                        "reason": "conflict",
                        "detail": "canonical source changed during this operation",
                    }
                )
                conflicts.append(relative)
                continue
            try:
                current_sha = _sha_or_none(final)
            except OSError as exc:
                failed.append(
                    {
                        "path": relative,
                        "reason": "conflict",
                        "detail": f"installation target unreadable: {type(exc).__name__}: {exc}",
                    }
                )
                conflicts.append(relative)
                continue
            if current_sha != entry["before_sha256"]:
                failed.append(
                    {
                        "path": relative,
                        "reason": "conflict",
                        "detail": "installation target changed during this operation",
                    }
                )
                conflicts.append(relative)
                continue
            if entry["operation"] == "unchanged":
                unchanged.append(relative)
                continue
            if stage is None:
                # unreachable: the stage is prepared exactly when a file differs
                failed.append(
                    {
                        "path": relative,
                        "reason": "write_error",
                        "detail": "staging directory unavailable for a pending write",
                    }
                )
                continue
            try:
                _stage_and_replace(
                    source, stage / relative, final, entry["source_sha256"]
                )
            except _SourceChangedError as exc:
                failed.append(
                    {"path": relative, "reason": "conflict", "detail": str(exc)}
                )
                conflicts.append(relative)
            except OSError as exc:
                failed.append(
                    {
                        "path": relative,
                        "reason": "write_error",
                        "detail": f"{type(exc).__name__}: {exc}",
                    }
                )
            else:
                written.append(relative)

    whole_runtime = set(scope) == set(manifest(canonical))
    manifest_candidates: list[str] = []
    if written:
        manifest_candidates = (
            sorted(set(written) | set(unchanged)) if whole_runtime else list(written)
        )
    elif seed_manifest and whole_runtime and not failed and target.is_dir():
        if read_install_manifest(target) is None:
            manifest_candidates = list(unchanged)
    if manifest_candidates:
        try:
            _persist_install_manifest(target, manifest_candidates)
        except OSError as exc:
            failed.append(
                {
                    "path": INSTALL_MANIFEST_FILE,
                    "reason": "write_error",
                    "detail": f"{type(exc).__name__}: {exc}",
                }
            )

    return _finish_target(
        canonical,
        destination,
        target,
        scope,
        written,
        unchanged,
        failed,
        conflicts,
        selective=not whole_runtime,
    )


def check_target(
    canonical: Path, destination: Path, selected: list[str] | None = None
) -> dict:
    """Read-only selected-scope check (including retired managed orphan drift).

    A missing installation keeps the historical "not drifted" semantics, so a
    check never reports a target that does not exist as a failure.  An explicit
    ``--plan`` is the path that may report ``new`` there instead.
    """
    destination = Path(destination)
    target = destination / SKILL_NAME
    scope = _scope_paths(canonical, selected)
    drift = set(installation_diff(canonical, destination))
    orphans = orphan_files(canonical, destination)
    selected_set = set(scope)
    if selected is None:
        drifted = sorted(drift)
        unselected: list[str] = []
    else:
        drifted = sorted(drift & selected_set)
        unselected = sorted(drift - selected_set)
    drifted_set = set(drifted)
    return _finish_target(
        canonical,
        destination,
        target,
        scope,
        [],
        [relative for relative in scope if relative not in drifted_set],
        [],
        [],
        drifted=drifted,
        unselected=unselected,
        orphans=orphans,
        selective=selected is not None,
    )


def _finish_target(
    canonical: Path,
    destination: Path,
    target: Path,
    scope: list[str],
    written: list[str],
    unchanged: list[str],
    failed: list[dict],
    conflicts: list[str],
    drifted: list[str] | None = None,
    unselected: list[str] | None = None,
    orphans: list[str] | None = None,
    *,
    selective: bool = False,
) -> dict:
    """Recompute the real post-operation byte state and package the result."""
    if orphans is None:
        orphans = orphan_files(canonical, destination)
    if drifted is None or unselected is None:
        drift = set(installation_diff(canonical, destination))
        selected_set = set(scope)
        if selective:
            drifted = sorted(drift & selected_set)
            unselected = sorted(drift - selected_set)
        else:
            drifted = sorted(drift)
            unselected = []
    if not failed:
        status = "completed"
    elif written or unchanged:
        status = "partial"
    else:
        status = "failed"
    return {
        "destination": str(destination),
        "target": str(target),
        "selected": list(scope),
        "written": written,
        "unchanged": unchanged,
        "failed": failed,
        "conflicts": conflicts,
        "orphans": list(orphans),
        "drifted": list(drifted),
        "remaining_selected_drift": len(drifted),
        "remaining_unselected_drift": len(unselected),
        "status": status,
    }


def build_result(mode: str, selected: list[str] | None, targets: list[dict]) -> dict:
    """Assemble the ``rf-install-result/1`` document for one invocation."""
    status = "completed"
    for entry in targets:
        if _STATUS_ORDER[entry["status"]] > _STATUS_ORDER[status]:
            status = entry["status"]
    return {
        "schema": RESULT_SCHEMA,
        "mode": mode,
        "selected": _scope_paths_from_targets(selected, targets),
        "status": status,
        "targets": list(targets),
    }


def _scope_paths_from_targets(
    selected: list[str] | None, targets: list[dict]
) -> list[str]:
    if selected is not None:
        return list(selected)
    if targets:
        return list(targets[0]["selected"])
    return []


def sync_installation(canonical: Path, destination: Path) -> dict:
    """Update the files this package owns, in place, through a tmp stage.

    Every owned file whose bytes differ is copied into a staging directory
    under ``destination`` first and then swapped in one atomic ``os.replace``.
    Owned files whose bytes already match are not touched at all.  Nothing else
    in the installation is written or removed: unknown files, user
    configuration, ``output`` and any repository-only residue left by an older
    installation all survive, and there is no whole-directory replacement.

    The per-target result is returned; if any selected file could not be
    written the incomplete state is reported by raising ``OSError``, so a
    library caller still fails loudly instead of reading a silent partial.
    """
    destination = Path(destination)
    result = apply_target(canonical, destination, plan_target(canonical, destination))
    if result["failed"]:
        detail = "; ".join(
            f"{item['path']}: {item['detail']}" for item in result["failed"]
        )
        raise OSError(
            f"incomplete installation sync at {result['target']} "
            f"({len(result['written'])} written, {len(result['failed'])} failed): {detail}"
        )
    return result


def import_installation(source: Path, canonical: Path) -> None:
    """Copy the installable skill surface into a canonical source repository.

    Repository-only files such as ``tools/`` remain untouched. Canonical files
    absent from the source are not deleted; callers must audit the resulting
    Git diff before committing.
    """

    source = source.resolve(strict=True)
    canonical = canonical.resolve(strict=True)
    if source == canonical:
        raise ValueError("source installation and canonical root must differ")
    with tempfile.TemporaryDirectory(prefix=f".{SKILL_NAME}-import-") as directory:
        staged_root = Path(directory) / SKILL_NAME
        staged_root.mkdir()
        for path in installable_files(source):
            relative = path.relative_to(source)
            staged = staged_root / relative
            staged.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, staged)
        for staged in staged_root.rglob("*"):
            if not staged.is_file():
                continue
            relative = staged.relative_to(staged_root)
            output = canonical / relative
            replace_file_bytes(output, staged.read_bytes())


def unique_destinations(destinations: list[Path]) -> list[Path]:
    """Deduplicate destinations that resolve to the same installed skill."""

    result: list[Path] = []
    seen: set[Path] = set()
    for destination in destinations:
        resolved = destination.resolve()
        target = (resolved / SKILL_NAME).resolve(strict=False)
        if target in seen:
            continue
        seen.add(target)
        result.append(resolved)
    return result


def _legacy_report(canonical: Path, destinations: list[Path]) -> bool:
    """The original human-readable whole-runtime report.  Returns True on drift."""
    failed = False
    expected_count = len(manifest(canonical))
    for destination in destinations:
        differences = installation_diff(canonical, destination)
        if differences:
            failed = True
            print(f"DIFF {destination}: {len(differences)} files")
            for path in differences[:50]:
                print(f"  {path}")
        else:
            print(f"MATCH {destination}: {expected_count} files")
    return failed


def _report_selected_check(targets: list[dict]) -> None:
    for entry in targets:
        if entry["remaining_selected_drift"]:
            print(
                f"DIFF {entry['destination']}: {entry['remaining_selected_drift']} of "
                f"{len(entry['selected'])} selected files"
            )
            for path in entry["drifted"][:50]:
                print(f"  {path}")
        else:
            print(
                f"MATCH {entry['destination']}: {len(entry['selected'])} selected files"
            )
        if entry["remaining_unselected_drift"]:
            print(
                f"NOTE {entry['destination']}: {entry['remaining_unselected_drift']} "
                "unselected files differ (outside --file scope)"
            )


def _report_selected_apply(targets: list[dict]) -> None:
    for entry in targets:
        print(
            f"APPLIED {entry['destination']}: {len(entry['written'])} written, "
            f"{len(entry['unchanged'])} unchanged, {len(entry['failed'])} failed "
            f"(of {len(entry['selected'])} selected)"
        )
        for item in entry["failed"]:
            print(f"  FAILED {item['path']}: {item['reason']}: {item['detail']}")
        if entry["remaining_unselected_drift"]:
            print(
                f"NOTE {entry['destination']}: {entry['remaining_unselected_drift']} "
                "unselected files differ (outside --file scope)"
            )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Check or synchronize installed revenue-forecast skills"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--apply",
        action="store_true",
        help="apply a per-file atomic sync (whole runtime unless --file selects a subset)",
    )
    mode.add_argument(
        "--print-manifest",
        action="store_true",
        help="print the canonical SHA-256 manifest",
    )
    mode.add_argument(
        "--import-from",
        type=Path,
        help="import an installed skill into the canonical repository",
    )
    mode.add_argument(
        "--plan",
        action="store_true",
        help="print one zero-write rf-install-plan/1 JSON value and exit 0",
    )
    parser.add_argument(
        "--canonical", type=Path, default=Path(__file__).resolve().parents[1]
    )
    parser.add_argument("--destination", type=Path, action="append")
    parser.add_argument(
        "--file",
        action="append",
        metavar="RELATIVE",
        help="restrict check/plan/apply to this installable relative path (repeatable)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="print exactly one rf-install-result/1 JSON value on stdout",
    )
    args = parser.parse_args()

    if (args.file or args.json) and (
        args.import_from is not None or args.print_manifest
    ):
        parser.error(
            "--file/--json cannot be combined with --import-from/--print-manifest"
        )

    canonical = args.canonical.resolve()
    if args.print_manifest:
        print(json.dumps(manifest(canonical), indent=2, sort_keys=True))
        return 0

    selected: list[str] | None = None
    if args.file:
        try:
            selected = resolve_file_scope(canonical, args.file)
        except ScopeError as exc:
            parser.error(str(exc))

    if args.import_from is not None:
        import_installation(args.import_from, canonical)

    destinations = [
        Path(destination).resolve()
        for destination in unique_destinations(
            args.destination or list(default_destinations())
        )
    ]

    if args.plan:
        try:
            plans = [plan_target(canonical, item, selected) for item in destinations]
        except ScopeError as exc:
            parser.error(str(exc))
        print(
            json.dumps(build_plan(canonical, selected, plans), indent=2, sort_keys=True)
        )
        return 0

    if args.apply:
        try:
            # every destination is planned read-only first, so a bad scope is
            # rejected before any installation is touched
            plans = [plan_target(canonical, item, selected) for item in destinations]
        except ScopeError as exc:
            parser.error(str(exc))
        results = [
            apply_target(canonical, item, plan, seed_manifest=(selected is None))
            for item, plan in zip(destinations, plans)
        ]
        if args.json:
            print(
                json.dumps(
                    build_result("apply", selected, results), indent=2, sort_keys=True
                )
            )
        elif selected is None:
            drift_failed = _legacy_report(canonical, destinations)
            return 1 if (drift_failed or any(item["failed"] for item in results)) else 0
        else:
            _report_selected_apply(results)
        return (
            1
            if any(item["remaining_selected_drift"] or item["failed"] for item in results)
            else 0
        )

    if args.json or selected is not None:
        results = [check_target(canonical, item, selected) for item in destinations]
        if args.json:
            print(
                json.dumps(
                    build_result("check", selected, results), indent=2, sort_keys=True
                )
            )
        else:
            _report_selected_check(results)
        return 1 if any(item["remaining_selected_drift"] for item in results) else 0

    return 1 if _legacy_report(canonical, destinations) else 0


if __name__ == "__main__":
    with cli_bootstrap(__file__):
        raise SystemExit(main())
