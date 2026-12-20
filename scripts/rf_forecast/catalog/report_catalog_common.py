"""Value-level report catalog contracts shared by its readers and writers."""

from __future__ import annotations

import re
from typing import Any

from rf_forecast.common.strict_json import PathLeakError, check_pathless

SCHEMA_VERSION = "rf-report-catalog/1"

SOURCE_REF_FIELDS = frozenset(
    {"document_id", "source_id", "content_sha256", "byte_size", "mime_type", "schema_version"}
)


class CatalogError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def require(condition: bool, code: str, message: str) -> None:
    if not condition:
        raise CatalogError(code, message)


def assert_pathless(value: Any) -> None:
    """Refuse accidental publication of a private Windows/Unix file locator."""
    try:
        check_pathless(value, check_string_values=True)
    except PathLeakError as exc:
        raise CatalogError("path_leak", str(exc)) from exc


def clean_id(value: Any, name: str) -> str:
    require(isinstance(value, str) and bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,191}", value)),
             "invalid_id", f"{name} must be an opaque ID")
    return value


def clean_natural_key_token(value: Any, name: str) -> str:
    """Card 3A natural-key token (market / security code / ticker) validation."""
    require(isinstance(value, str) and bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}", value.strip())),
            "invalid_id", f"{name} must be an opaque natural-key token")
    return value.strip()


def normalize_ticker(market: str, ticker: str) -> str | None:
    """Canonical natural-key ticker normalization (Card 3A contract).

    HK digit codes pad to 5 places (``00700``), CN digit codes pad to 6
    (``603259``), every code goes uppercase.  Returns ``None`` for codes that
    are not ticker-shaped at all (they simply get no ticker index entry).
    """
    text = ticker.strip().upper()
    if not _TICKER_TOKEN_RE.fullmatch(text):
        return None
    if text.isdigit():
        code = market.strip().upper()
        if code == "HK":
            return text.zfill(5)
        if code == "CN":
            return text.zfill(6)
    return text


_TICKER_TOKEN_RE = re.compile(r"[A-Z0-9][A-Z0-9_.:-]{0,63}")


def need(value: Any, message: str, code: str = "lineage_evidence_mismatch") -> None:
    if not value:
        raise CatalogError(code, message)
