"""Strict RFC 8259 JSON decoding and pathless wire guards shared across RF.

Rejects duplicate object keys, non-finite numbers (NaN/Infinity/float overflow),
invalid UTF-8 bytes, and (when requested) lone Unicode surrogates.
"""
from __future__ import annotations

from collections.abc import Collection
import json
import math
import re
from typing import Any


class StrictJsonError(ValueError):
    """Structured error raised when strict JSON decoding fails."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class PathLeakError(ValueError):
    """Structured error raised when a pathless payload leaks a physical locator."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


DEFAULT_FORBIDDEN_PATH_KEYS: frozenset[str] = frozenset({
    "path",
    "canonical_path",
    "relative_path",
    "original_path",
    "storage_path",
    "canonical_location_id",
    "root_path",
    "filesystem_path",
    "doc_root",
})

_PHYSICAL_LOCATOR_RE = re.compile(r"(?:[A-Za-z]:[\\/]|\\\\|/(?:Users|home|tmp|var)/)")


def _no_duplicate_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise StrictJsonError("duplicate_key", f"duplicate JSON key: {key!r}")
        result[key] = value
    return result


def _reject_constant(token: str) -> Any:
    raise StrictJsonError("nonfinite_number", f"non-finite JSON constant is forbidden: {token}")


def _finite_float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise StrictJsonError("nonfinite_number", "non-finite JSON float overflow is forbidden")
    return value


def _check_strict_unicode(value: Any) -> None:
    pending: list[Any] = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            try:
                item.encode("utf-8", errors="strict")
            except UnicodeError as exc:
                raise StrictJsonError(
                    "invalid_surrogate", "JSON text contains an invalid Unicode surrogate",
                ) from exc
        elif isinstance(item, dict):
            pending.extend(entry for pair in item.items() for entry in pair)
        elif isinstance(item, list):
            pending.extend(item)


def _decode_text(raw: bytes | str) -> str:
    if isinstance(raw, bytes):
        try:
            return raw.decode("utf-8", errors="strict")
        except UnicodeError as exc:
            raise StrictJsonError("invalid_utf8", "JSON bytes are not valid UTF-8") from exc
    if isinstance(raw, str):
        return raw
    raise StrictJsonError("invalid_input", "JSON input must be bytes or str")


def loads_strict(raw: bytes | str, *, reject_surrogates: bool = False) -> Any:
    """Decode one strict JSON value from UTF-8 bytes or str."""
    text = _decode_text(raw)
    try:
        value = json.loads(
            text,
            object_pairs_hook=_no_duplicate_pairs,
            parse_constant=_reject_constant,
            parse_float=_finite_float,
        )
    except StrictJsonError:
        raise
    except (ValueError, RecursionError) as exc:
        raise StrictJsonError("invalid_json", "input is not valid strict JSON") from exc
    if reject_surrogates:
        _check_strict_unicode(value)
    return value


def loads_strict_object(raw: bytes | str, *, reject_surrogates: bool = False) -> dict[str, Any]:
    """Decode one strict JSON object (dict) from UTF-8 bytes or str."""
    value = loads_strict(raw, reject_surrogates=reject_surrogates)
    if not isinstance(value, dict):
        raise StrictJsonError("not_object", "JSON root must be an object")
    return value


def check_pathless(
    value: Any,
    *,
    forbidden_keys: Collection[str] = DEFAULT_FORBIDDEN_PATH_KEYS,
    check_string_values: bool = False,
) -> None:
    """Refuse storage-location keys (and optionally physical locator strings)."""
    forbidden = frozenset(forbidden_keys)
    pending: list[Any] = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            if forbidden & set(item):
                raise PathLeakError("path_key", "payload contains a forbidden path key")
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
        elif check_string_values and isinstance(item, str) and _PHYSICAL_LOCATOR_RE.search(item):
            raise PathLeakError("physical_locator", "payload contains a physical file locator")
