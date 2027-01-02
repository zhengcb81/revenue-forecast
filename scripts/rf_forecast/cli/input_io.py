"""Shared input JSON path resolution and BOM-safe text decoding for RF CLIs."""

from __future__ import annotations

from pathlib import Path

from rf_forecast.contracts.evidence import ForecastInputError


def resolve_input_json_path(path: Path) -> Path:
    """Resolve a bundle directory to ``<dir>/input.json``; pass file paths through.

    Prevents raw Windows ``PermissionError: [Errno 13]`` when a caller passes a
    bundle directory instead of ``<dir>/input.json``.
    """
    if path.is_dir():
        candidate = path / "input.json"
        if candidate.is_file():
            return candidate
        raise ForecastInputError(f"input path is a directory without input.json: {path}")
    return path


def read_json_bytes_text(path: Path) -> str:
    """Read a JSON file tolerating UTF-8, UTF-8 BOM, and UTF-16 BOM encodings."""
    raw_bytes = path.read_bytes()
    if raw_bytes.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw_bytes.decode("utf-16")
    return raw_bytes.decode("utf-8-sig")
