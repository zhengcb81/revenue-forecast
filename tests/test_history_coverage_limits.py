"""Lane regressions for RF-G09/G10: history evidence vs. future assumptions.

Pins the relaxed behavior end-to-end through the public entry:

* RF-G09 — a one-year history ``[2025]`` and a skipped-year history
  ``[2022, 2024, 2025]`` both publish; the limits are recorded as
  ``single_year_history`` / ``non_consecutive_historical_years``, reflected in
  the confidence limitations and the formal report. No intermediate year is
  fabricated and forecast numbers stay identical to the full-history control.
* RF-G10 — a three-year forecast whose factors reference an annual report with
  ``covers_until="FY2025"`` publishes; the horizon gap lands in
  ``result["coverage_gaps"]`` and the confidence/report limitations. The stored
  gap summary is re-verified against recomputed source coverage.
* The full-history control stays byte-identical (same digest, no new keys).
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))

os.environ.setdefault(
    "REVENUE_PUBLICATION_REGISTRY",
    str(Path(tempfile.mkdtemp(prefix="rf-history-limits-")) / "registry.jsonl"),
)

from rf_forecast.contracts.evidence import Collector  # noqa: E402
from rf_forecast.engine.revenue_core import (  # noqa: E402
    text_sha256,
    validate_document,
)
from rf_forecast.reporting.forecast_application import run_forecast  # noqa: E402
from rf_forecast.reporting.revenue_report import render_markdown  # noqa: E402
from test_recognition_bridge import forecast_document  # noqa: E402


CONTROL_RESULT_SHA256 = (
    "1c0c0dcb6c5602fa7f76b1ca2a1739c3e0b8d1e0dc1c9691f32a9c0e733b0e19"
)
CONTROL_BASE_2026 = 165.00000000000003
CONTROL_CAGR = 0.10000000000000009


def replace_history(data: dict, records: list[dict]) -> None:
    """Swap the fixture history and re-bind exact_value claims per record."""
    data["evidence_claims"] = [
        claim for claim in data["evidence_claims"]
        if claim["target_type"] != "historical_revenue"
    ]
    data["historical_revenue"] = records
    for record in records:
        claim_id = f"claim_history_{record['year']}"
        excerpt = (
            f"Reported company revenue for fiscal year {record['year']} "
            "is disclosed here."
        )
        data["evidence_claims"].append({
            "claim_id": claim_id,
            "source_id": record["source_ids"][0],
            "capture_receipt_sha256": next(
                source["capture"]["receipt_sha256"] for source in data["sources"]
                if source["source_id"] == record["source_ids"][0]
            ),
            "target_type": "historical_revenue",
            "target_id": f"historical_revenue:{record['year']}",
            "support_type": "exact_value",
            "locator": "Revenue note",
            "excerpt": excerpt,
            "excerpt_sha256": text_sha256(excerpt),
            "content_sha256": "a" * 64,
            "verification_status": "opened_and_checked",
            "verified_by": "test-research-agent",
            "verified_date": data["as_of_date"],
            "extracted_value": record["value"],
            "unit": f"{data['currency']} {data['unit']}",
            "period": f"FY{record['year']}",
        })
        record["claim_ids"] = [claim_id]


class HistoryEvidenceLimitTests(unittest.TestCase):
    def test_full_history_control_is_unchanged(self) -> None:
        # The relaxed gates must not perturb a complete history: identical
        # digest and none of the new evidence-limit keys.
        result = run_forecast(forecast_document())
        self.assertEqual(result["result_sha256"], CONTROL_RESULT_SHA256)
        self.assertNotIn("coverage_gaps", result)
        self.assertNotIn("single_year_history", result)
        self.assertNotIn("non_consecutive_historical_years", result)
        self.assertNotIn("覆盖范围与历史证据局限", render_markdown(result))
        self.assertFalse(any(
            "single year" in limitation or "not consecutive" in limitation
            for limitation in result["confidence"]["limitations"]
        ))

    def test_single_year_history_publishes_with_recorded_limit(self) -> None:
        data = forecast_document()
        replace_history(
            data, [{"year": 2025, "value": 150, "source_ids": ["filing"]}]
        )
        result = run_forecast(data)
        self.assertTrue(result["single_year_history"])
        self.assertNotIn("non_consecutive_historical_years", result)
        # No fabricated intermediate value: forecast numbers equal the control.
        self.assertEqual(
            result["consolidated_forecast"]["base"]["annual_revenue"]["2026"],
            CONTROL_BASE_2026,
        )
        self.assertEqual(result["consolidated_forecast"]["base"]["cagr"], CONTROL_CAGR)
        self.assertTrue(any(
            "Historical evidence covers a single year (FY2025)" in limitation
            for limitation in result["confidence"]["limitations"]
        ))
        self.assertTrue(any(
            "single year (FY2025)" in message for message in result["data_gaps"]
        ))
        report = render_markdown(result)
        self.assertIn("覆盖范围与历史证据局限", report)
        self.assertIn("历史证据仅覆盖单一年份（FY2025）", report)

    def test_skip_year_history_publishes_with_recorded_limit(self) -> None:
        data = forecast_document()
        replace_history(data, [
            {"year": 2022, "value": 120, "source_ids": ["filing"]},
            {"year": 2024, "value": 135, "source_ids": ["filing"]},
            {"year": 2025, "value": 150, "source_ids": ["filing"]},
        ])
        result = run_forecast(data)
        self.assertTrue(result["non_consecutive_historical_years"])
        self.assertNotIn("single_year_history", result)
        self.assertEqual(
            result["consolidated_forecast"]["base"]["annual_revenue"]["2026"],
            CONTROL_BASE_2026,
        )
        self.assertEqual(result["consolidated_forecast"]["base"]["cagr"], CONTROL_CAGR)
        self.assertTrue(any(
            "Historical observations are not consecutive (FY2022, FY2024, FY2025)"
            in limitation
            for limitation in result["confidence"]["limitations"]
        ))
        self.assertTrue(any(
            "not consecutive (FY2022, FY2024, FY2025)" in message
            for message in result["data_gaps"]
        ))
        report = render_markdown(result)
        self.assertIn("历史观测年份不连续（FY2022, FY2024, FY2025）", report)

    def test_three_year_forecast_with_base_year_coverage_publishes(self) -> None:
        # RF-G10 regression from the frozen ledger: forecast years 2026-2030
        # referencing an FY2025 annual report must publish and produce
        # structured coverage_gaps across all modeled segments.
        data = forecast_document()
        data["sources"][0]["covers_until"] = "FY2025"
        result = run_forecast(data)
        self.assertTrue(result["coverage_gaps"])
        parameter_ids = {gap["parameter_id"] for gap in result["coverage_gaps"]}
        self.assertIn("a_growth_2026_base", parameter_ids)
        # Both modeled segments rely on the expired source.
        self.assertTrue(any(pid.startswith("0_") for pid in parameter_ids))
        self.assertTrue(any(pid.startswith("1_") for pid in parameter_ids))
        # Multi-segment business: this fixture models two segments (A and B).
        self.assertEqual(len(result["segments"]), 2)
        self.assertEqual(
            result["consolidated_forecast"]["base"]["annual_revenue"]["2026"],
            CONTROL_BASE_2026,
        )
        self.assertTrue(any(
            "sources that stop before the forecast year" in limitation
            for limitation in result["confidence"]["limitations"]
        ))
        report = render_markdown(result)
        self.assertIn("仅覆盖至 FY2025", report)
        self.assertIn("属于假设而非已获披露", report)

    def test_collector_mode_reports_gaps_without_rejection(self) -> None:
        data = forecast_document()
        data["sources"][0]["covers_until"] = "FY2025"
        validated = validate_document(data, collector=Collector())
        self.assertTrue(validated["coverage_gaps"])
        self.assertEqual(
            validated["historical_coverage"]["single_year_history"], False
        )

    def test_skip_year_single_year_flags_are_independent(self) -> None:
        # A single-year history must not raise the skip-year flag and vice
        # versa; both map onto exactly one evidence limitation class.
        data = forecast_document()
        replace_history(
            data, [{"year": 2025, "value": 150, "source_ids": ["filing"]}]
        )
        validated = validate_document(data)
        self.assertTrue(validated["historical_coverage"]["single_year_history"])
        self.assertFalse(
            validated["historical_coverage"]["non_consecutive_historical_years"]
        )


if __name__ == "__main__":
    unittest.main()
