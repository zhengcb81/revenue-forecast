"""Strict RFC 8259 JSON decoding shared across RF.

Rejects duplicate object keys, non-finite numbers (NaN/Infinity/float overflow),
invalid UTF-8 bytes, and (when requested) lone Unicode surrogates. The pathless
guards live in :mod:`rf_forecast.common.pathless` and are re-exported here for
historical callers.
"""

from __future__ import annotations

import json
import math
from typing import Any

from .pathless import (
    DEFAULT_FORBIDDEN_PATH_KEYS,
    PHYSICAL_LOCATOR_RE,
    PathLeakError,
    check_pathless,
)

_PHYSICAL_LOCATOR_RE = PHYSICAL_LOCATOR_RE


class StrictJsonError(ValueError):
    """Structured error raised when strict JSON decoding fails."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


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


__all__ = [
    "DEFAULT_FORBIDDEN_PATH_KEYS",
    "PHYSICAL_LOCATOR_RE",
    "PathLeakError",
    "StrictJsonError",
    "check_pathless",
    "loads_strict",
    "loads_strict_object",
]
