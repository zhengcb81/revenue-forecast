"""Shared source metadata fields emitted from CWP source records."""

from datetime import date
import hashlib
import json
from typing import Any


SOURCE_TYPES = {
    "audited_filing",
    "exchange_filing",
    "regulatory_filing",
    "official_statistics",
    "company_release",
    "investor_presentation",
    "earnings_transcript",
    "official_operating_data",
    "contract_award",
    "customer_filing",
    "tender_document",
    "sector_regulator",
    "industry_association",
    "primary_market_dataset",
    "specialist_research",
    "reputable_news",
}


PROMPT_INJECTION_STATUSES = {
    "not_reviewed", "not_detected", "detected_and_ignored",
}


class CompanyWikiSourceError(RuntimeError):
    """Raised when a capture-ready source cannot be built from a handle."""


def capture_fields_sha256(value: Any) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def required_source_text(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise CompanyWikiSourceError(f"{field_name} must be non-empty trimmed text")
    return value


def source_iso_date(value: Any, field_name: str) -> date:
    text = required_source_text(value, field_name)
    try:
        parsed = date.fromisoformat(text)
    except ValueError as exc:
        raise CompanyWikiSourceError(f"{field_name} must use YYYY-MM-DD") from exc
    if parsed.isoformat() != text:
        raise CompanyWikiSourceError(f"{field_name} must be canonical YYYY-MM-DD")
    return parsed
