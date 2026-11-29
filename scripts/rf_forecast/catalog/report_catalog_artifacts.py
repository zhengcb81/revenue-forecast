"""Own physical catalog artifact locators, reads and byte identity."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path, PurePosixPath
from typing import Any

from rf_forecast.catalog.report_catalog_common import CatalogError
from rf_forecast.catalog.report_catalog_common import require as _require

MAX_ARTIFACT_BYTES = 64 * 1024 * 1024


def artifact_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def bounded_artifact_bytes(path: Path) -> bytes:
    """Inspect size first, then read at most the limit plus one byte."""
    _require(path.stat().st_size <= MAX_ARTIFACT_BYTES, "artifact_too_large",
             "artifact exceeds catalog limit")
    with path.open("rb") as handle:
        data = handle.read(MAX_ARTIFACT_BYTES + 1)
    _require(len(data) <= MAX_ARTIFACT_BYTES, "artifact_too_large",
             "artifact exceeds catalog limit")
    return data

class CatalogArtifactStore:
    def __init__(self, root: Path) -> None:
        self.__root = root

    def _path(self, ref: dict[str, Any]) -> Path:
        relative = ref.get("relative_path")
        _require(isinstance(relative, str) and bool(relative) and "\\" not in relative,
                 "invalid_artifact_ref", "registered artifact locator is invalid")
        assert isinstance(relative, str)
        parts = PurePosixPath(relative)
        _require(not parts.is_absolute() and not any(part in {"..", "."} for part in parts.parts),
                 "invalid_artifact_ref", "registered artifact locator is invalid")
        path = (self.__root / Path(*parts.parts)).resolve()
        _require(path.is_relative_to(self.__root), "invalid_artifact_ref",
                 "registered artifact escapes owner root")
        return path

    def bind(self, path: Path) -> dict[str, Any]:
        """Construct a private locator from an explicit owner-selected file."""
        resolved = path.resolve()
        _require(resolved.is_relative_to(self.__root), "invalid_artifact_ref",
                 "artifact must stay under owner root")
        data = bounded_artifact_bytes(resolved)
        return {"relative_path": resolved.relative_to(self.__root).as_posix(),
                "bytes_sha256": artifact_sha256(data)}

    def read_bytes(self, ref: dict[str, Any]) -> bytes:
        path = self._path(ref)
        try:
            data = bounded_artifact_bytes(path)
        except CatalogError:
            raise
        except OSError as exc:
            raise CatalogError("artifact_unavailable", "registered artifact is unavailable") from exc
        _require(artifact_sha256(data) == ref.get("bytes_sha256"), "artifact_sha_mismatch",
                 "registered artifact byte SHA changed")
        return data

    def read_json(self, ref: dict[str, Any]) -> dict[str, Any]:
        try:
            value = json.loads(self.read_bytes(ref))
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise CatalogError("artifact_invalid_json", "registered artifact is not JSON") from exc
        _require(isinstance(value, dict), "artifact_invalid_json", "registered artifact must be an object")
        return value
