"""Shared hash-chain JSONL line helpers for revenue-forecast owner journals."""

from __future__ import annotations

from typing import Any, Callable, Mapping

from rf_forecast.contracts.evidence import canonical_sha256


class JsonlChainError(ValueError):
    """Structured error raised when a JSONL hash-chain line is invalid."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def line_payload(line: Mapping[str, Any]) -> dict[str, Any]:
    """Return the hashed body of a chain line (everything but line_sha256)."""
    return {key: value for key, value in line.items() if key != "line_sha256"}


def hashed_line(
    payload: Mapping[str, Any],
    *,
    hash_fn: Callable[[Any], str] = canonical_sha256,
) -> dict[str, Any]:
    """Add ``line_sha256`` over *payload* (for unchained index rows)."""
    body = dict(payload)
    return {**body, "line_sha256": hash_fn(body)}


def chain_line(
    payload: Mapping[str, Any],
    previous: str | None,
    *,
    hash_fn: Callable[[Any], str] = canonical_sha256,
) -> dict[str, Any]:
    """Add ``prev_line_sha256`` and ``line_sha256`` to a chained row."""
    body = {**payload, "prev_line_sha256": previous}
    return hashed_line(body, hash_fn=hash_fn)


def verify_chain_line(
    line: Any,
    previous: str | None,
    *,
    require_previous: bool = True,
    hash_fn: Callable[[Any], str] = canonical_sha256,
) -> str:
    """Verify one chain row and return its ``line_sha256``."""
    if not isinstance(line, dict):
        raise JsonlChainError("invalid_line", "JSONL line is not an object")
    claimed = line.get("line_sha256")
    if not isinstance(claimed, str) or not claimed:
        raise JsonlChainError("missing_hash", "JSONL line has no line_sha256")
    if hash_fn(line_payload(line)) != claimed:
        raise JsonlChainError("hash_mismatch", "JSONL line hash mismatch")
    if require_previous and line.get("prev_line_sha256") != previous:
        raise JsonlChainError("chain_mismatch", "JSONL line chain mismatch")
    return claimed


__all__ = [
    "JsonlChainError",
    "chain_line",
    "hashed_line",
    "line_payload",
    "verify_chain_line",
]
