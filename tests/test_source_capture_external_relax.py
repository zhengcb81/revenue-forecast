"""RF-G11: secondary external sources may omit a CWP capture; filings may not."""

from __future__ import annotations

from datetime import date
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from rf_forecast.contracts.document import validate_sources  # noqa: E402
from rf_forecast.contracts.evidence import (  # noqa: E402
    ForecastInputError,
    validate_source_capture,
)

AS_OF = date(2026, 10, 8)


def _source(source_type: str) -> dict:
    return {
        "source_id": "benchmark",
        "source_type": source_type,
        "title": "Industry benchmark note",
        "publisher": "Industry association",
        "url": "https://www.example-industry.org/report",
        "published_date": "2026-10-01",
        "page_or_section": "Summary",
    }


def test_secondary_source_without_capture_is_marked_external():
    marker = validate_source_capture(_source("industry_association"), AS_OF)
    assert marker["verification_status"] == "unverified_external"
    validated = validate_sources(
        {"sources": [_source("industry_association")]}, AS_OF, require_capture=True
    )
    assert set(validated) == {"benchmark"}


@pytest.mark.parametrize(
    "source_type", ["exchange_filing", "regulatory_filing", "audited_filing"]
)
def test_authoritative_filing_still_requires_its_capture(source_type):
    with pytest.raises(ForecastInputError, match="capture is required"):
        validate_sources({"sources": [_source(source_type)]}, AS_OF, require_capture=True)


def test_present_capture_is_still_fully_validated():
    source = _source("industry_association")
    source["capture"] = {"capture_schema_version": "1.0"}
    with pytest.raises(ForecastInputError, match="invalid capture fields"):
        validate_sources({"sources": [source]}, AS_OF, require_capture=True)
