"""RF-G12/RF-G13: honest gaps replace hard coverage refusals."""

from __future__ import annotations

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from rf_forecast.contracts.constants import (  # noqa: E402
    MANAGEMENT_COMMUNICATION_CATEGORIES,
    RESEARCH_DIMENSIONS,
)
from rf_forecast.reporting.forecast_application import run_forecast  # noqa: E402
from test_recognition_bridge import forecast_document  # noqa: E402


def _benchmark_parameter() -> dict:
    return {
        "parameter_id": "industry_benchmark",
        "kind": "analyst_assumption",
        "value": 0.35,
        "unit": "ratio",
        "period": "FY2026",
        "definition": "industry benchmark context kept out of the revenue formulas",
        "scenario": "base",
        "rationale": "One industry benchmark parameter is research context only",
        "source_ids": [],
        "dimension": "ratio",
        "time_basis": "annual",
        "claim_ids": [],
    }


def test_four_research_dimensions_and_one_unmodeled_benchmark_compute():
    """RF-G13: four dimensions plus one context-only parameter still compute."""
    data = forecast_document()
    data["research_coverage"] = data["research_coverage"][:4]
    data["parameters"].append(_benchmark_parameter())
    record = data["research_coverage"][2]
    record["status"] = "modeled_driver"
    record["source_ids"] = ["filing"]
    record["parameter_ids"] = ["industry_benchmark"]

    result = run_forecast(data)
    coverage = result["research_coverage"]
    assert coverage["unmodeled_parameter_ids"] == ["industry_benchmark"]
    assert coverage["missing_dimensions"] == list(RESEARCH_DIMENSIONS[4:])
    by_dimension = {row["dimension"]: row for row in coverage["dimensions"]}
    for dimension in RESEARCH_DIMENSIONS[4:]:
        assert by_dimension[dimension]["status"] == "data_gap"
        assert by_dimension[dimension]["conclusion"] == "not_checked"
        assert f"{dimension}: not_checked" in result["data_gaps"]


def test_missing_communication_categories_and_optional_search_event():
    """RF-G12: missing categories become not_checked; not_available needs only text."""
    data = forecast_document()
    coverage = data["management_communication_coverage"]
    absent = coverage[3]
    absent["status"] = "not_available"
    absent.pop("source_ids", None)
    absent["rationale"] = "No investor day was held in the research window."
    data["management_communication_coverage"] = coverage[:4]

    result = run_forecast(data)
    rows = result["management_target_coverage"]["communications"]
    assert [row["category"] for row in rows] == list(MANAGEMENT_COMMUNICATION_CATEGORIES)
    assert rows[3]["status"] == "not_available"
    for row in rows[4:]:
        assert row["status"] == "not_checked"
    assert any(
        message.startswith("management_communication:latest_strategy_communication")
        for message in result["data_gaps"]
    )


def test_future_publication_is_still_refused():
    """KEEP: a strictly future publication date remains a leak, not a gap."""
    import pytest

    from rf_forecast.contracts.evidence import ForecastInputError

    data = forecast_document()
    data["sources"][0]["published_date"] = "2099-01-01"
    with pytest.raises(ForecastInputError, match="future information leak|source_publication_after_asof"):
        run_forecast(data)
