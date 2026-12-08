"""Owner admission lock and immutable seal publication shared by RF writers."""

from __future__ import annotations

import os as os
from pathlib import Path

from rf_forecast.common.owner_atomic_io import create_file_bytes
from rf_forecast.common.owner_file_lock import OwnerFileLock
from rf_forecast.catalog.report_catalog_common import CatalogError, require as _require
from rf_forecast.catalog.report_catalog_research_capture import owned_unlinked_path


def acquire_admission_lock(root: Path, path: Path) -> OwnerFileLock:
    """Hold an owner admission lock apart from the catalog append lock."""
    if path.exists():
        owned_unlinked_path(root, path)
    lock = OwnerFileLock(path)
    try:
        if not lock.acquire():
            raise CatalogError("catalog_busy", "another research admission is active")
        owned_unlinked_path(root, path)
    except OSError as exc:
        lock.release()
        raise CatalogError("catalog_unavailable", "research admission lock is unavailable") from exc
    except BaseException:
        lock.release()
        raise
    return lock


def release_admission_lock(lock: OwnerFileLock) -> None:
    lock.release()


def write_admission_seal(root: Path, seal: Path, body: bytes) -> None:
    """Publish complete immutable bytes, never a partially written final name."""
    if seal.exists():
        with owned_unlinked_path(root, seal).open("rb") as existing:
            preserved = existing.read(len(body) + 1)
        _require(
            preserved == body,
            "research_import_conflict",
            "sealed admission bytes disagree",
        )
        return
    owned_unlinked_path(root, seal.parent)
    try:
        try:
            create_file_bytes(
                seal,
                body,
                before_create=lambda: owned_unlinked_path(root, seal.parent),
            )
        except FileExistsError:
            _require(
                owned_unlinked_path(root, seal).read_bytes() == body,
                "research_import_conflict",
                "sealed admission bytes disagree",
            )
    except OSError as exc:
        raise CatalogError(
            "catalog_unavailable", "sealed research evidence cannot be published"
        ) from exc
