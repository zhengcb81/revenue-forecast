"""Pathless payload guards shared across the revenue-forecast owner.

Single home for the physical-locator regex, the forbidden path-key set and the
recursive pathless check. The catalog, scope-binding, identity bridge and
lineage readers delegate here instead of carrying their own copies.
"""

from __future__ import annotations

from collections.abc import Collection
import re
from typing import Any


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
    "local_path",
    "raw_path",
    "absolute_path",
})

PHYSICAL_LOCATOR_RE = re.compile(r"(?:(?<![A-Za-z0-9])[A-Za-z]:[\\/]|\\\\|/(?:Users|home|tmp|var)/)")


def is_physical_locator(value: Any) -> bool:
    """Return whether *value* looks like an absolute physical file locator."""
    return isinstance(value, str) and PHYSICAL_LOCATOR_RE.search(value) is not None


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
        elif check_string_values and is_physical_locator(item):
            raise PathLeakError("physical_locator", "payload contains a physical file locator")


def assert_pathless(
    value: Any,
    *,
    forbidden_keys: Collection[str] = DEFAULT_FORBIDDEN_PATH_KEYS,
) -> None:
    """Require *value* to contain neither path keys nor physical locators."""
    check_pathless(value, forbidden_keys=forbidden_keys, check_string_values=True)


__all__ = [
    "DEFAULT_FORBIDDEN_PATH_KEYS",
    "PHYSICAL_LOCATOR_RE",
    "PathLeakError",
    "assert_pathless",
    "check_pathless",
    "is_physical_locator",
]
