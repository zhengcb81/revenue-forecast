"""Regression tests for P1 batch friction fixes (confidence v3, backlog period_flow, BOM CLI)."""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from rf_forecast.contracts.annual_consumption import validate_annual_consumption  # noqa: E402
from rf_forecast.contracts.evidence import ForecastInputError  # noqa: E402
from rf_forecast.contracts.period_flow import (  # noqa: E402
    validate_derived_flow_ancestry,
    validate_windowed_composition,
)
from rf_forecast.engine.analysis.confidence import (  # noqa: E402
    CONFIDENCE_CALCULATION_VERSION,
    SOURCE_EVIDENCE_V2_VERSION,
    calculate_confidence,
)
from rf_forecast.reporting.forecast_application import run_forecast  # noqa: E402
from rf_forecast.reporting.forecast_output_validation import validate_published_forecast  # noqa: E402
from test_recognition_bridge import forecast_document  # noqa: E402


class ConfidenceDerivedLeafTests(unittest.TestCase):
    def test_v3_traverses_derived_fact_leaves_while_v2_stays_locked(self) -> None:
        data = forecast_document()
        # Pick the first Base scenario driver parameter and turn it into a derived_fact = leaf_a + leaf_b.
        first_driver_id = next(iter(data["segments"][0]["scenarios"]["base"]["driver_parameter_ids"].values()))[0]
        base_param = next(p for p in data["parameters"] if p["parameter_id"] == first_driver_id)
        claim_ids = list(base_param["claim_ids"])
        base_claim = next(c for c in data["evidence_claims"] if c["claim_id"] == claim_ids[0])
        half = round(float(base_param["value"]) / 2.0, 10)
        leaf_a_claim = {
            **copy.deepcopy(base_claim),
            "claim_id": "cl_leaf_a",
            "target_type": "parameter",
            "target_id": "p_derived_leaf_a",
        }
        leaf_b_claim = {
            **copy.deepcopy(base_claim),
            "claim_id": "cl_leaf_b",
            "target_type": "parameter",
            "target_id": "p_derived_leaf_b",
        }
        for c in (leaf_a_claim, leaf_b_claim):
            if c.get("support_type") == "exact_value":
                c["extracted_value"] = half if c["claim_id"] == "cl_leaf_a" else round(float(base_param["value"]) - half, 10)
        data["evidence_claims"].extend([leaf_a_claim, leaf_b_claim])
        leaf_a = {
            **copy.deepcopy(base_param),
            "parameter_id": "p_derived_leaf_a",
            "definition": "derived_leaf_a",
            "value": half,
            "kind": "analyst_assumption",
            "claim_ids": ["cl_leaf_a"],
        }
        leaf_b = {
            **copy.deepcopy(base_param),
            "parameter_id": "p_derived_leaf_b",
            "definition": "derived_leaf_b",
            "value": round(float(base_param["value"]) - half, 10),
            "kind": "analyst_assumption",
            "claim_ids": ["cl_leaf_b"],
        }
        base_param["kind"] = "derived_fact"
        base_param["formula"] = "x0 + x1"
        base_param["input_parameter_ids"] = ["p_derived_leaf_a", "p_derived_leaf_b"]
        base_param["claim_ids"] = []  # leaf-only claims
        data["parameters"].extend([leaf_a, leaf_b])
        # Shock ONLY the leaf assumption (not the derived driver directly).
        data["sensitivity_tests"] = [
            {
                "parameter_id": "p_derived_leaf_a",
                "shock_type": "percent",
                "shock_value": 0.10,
                "rationale": "Shock leaf inside derived_fact bridge",
            }
        ]
        result = run_forecast(data, mode="formal")
        self.assertEqual(result["confidence"]["calculation_version"], CONFIDENCE_CALCULATION_VERSION)
        self.assertGreater(result["confidence"]["components"]["revenue_weighted_sensitivity_coverage"], 0.0)
        self.assertEqual(result["confidence"]["driver_evidence_coverage"], 1.0)
        validate_published_forecast(result, data)

        # Verify v2 preserves exact legacy non-recursive semantics.
        param_index = {p["parameter_id"]: p for p in data["parameters"]}
        claim_index = {c["claim_id"]: c for c in data["evidence_claims"]}
        source_index = {s["source_id"]: s for s in data["sources"]}
        from rf_forecast.contracts.evidence import parse_iso_date

        validated = {
            "parameter_index": param_index,
            "claim_index": claim_index,
            "source_index": source_index,
            "as_of_date": parse_iso_date(data["as_of_date"], "as_of_date"),
            "research_coverage": {"counts": {"data_gap": 0}, "missing_dimensions": []},
        }
        v2 = calculate_confidence(
            data, validated, result, result["sensitivities"],
            calculation_version=SOURCE_EVIDENCE_V2_VERSION,
        )
        self.assertEqual(v2["components"]["revenue_weighted_sensitivity_coverage"], 0.0)
        self.assertLess(v2["driver_evidence_coverage"], 1.0)


class BacklogPeriodFlowTests(unittest.TestCase):
    def test_project_backlog_new_bookings_allows_dated_period_flow_composition(self) -> None:
        params = {
            "bk_9m26": {
                "parameter_id": "bk_9m26",
                "kind": "fact",
                "dimension": "backlog",
                "time_basis": "period_flow",
                "period": "FY2026",
                "period_start": "2026-01-01",
                "period_end": "2026-09-30",
                "value": 15000.0,
                "definition": "9M26 actual new bookings",
            },
            "bk_q4_26": {
                "parameter_id": "bk_q4_26",
                "kind": "analyst_assumption",
                "dimension": "backlog",
                "time_basis": "period_flow",
                "period": "FY2026",
                "period_start": "2026-10-01",
                "period_end": "2026-12-31",
                "value": 5500.0,
                "definition": "Q4 2026 estimated new bookings",
            },
            "bk_fy26": {
                "parameter_id": "bk_fy26",
                "kind": "derived_fact",
                "dimension": "backlog",
                "time_basis": "annual",
                "period": "FY2026",
                "formula": "x0 + x1",
                "input_parameter_ids": ["bk_9m26", "bk_q4_26"],
                "value": 20500.0,
                "definition": "FY2026 new bookings composed from 9M26 + Q4E",
            },
        }
        validate_windowed_composition("bk_fy26", params["bk_fy26"], params, "12-31")
        doc = {
            "schema_version": "3.10",
            "fiscal_year_end": "12-31",
            "segments": [
                {
                    "name": "Engineering",
                    "scenarios": {
                        "base": {
                            "model": "project_backlog",
                            "driver_parameter_ids": {"new_bookings": ["bk_fy26"]},
                        }
                    },
                }
            ],
        }
        validate_annual_consumption(doc, params)

    def test_backlog_stock_still_rejected_as_derived_revenue_flow(self) -> None:
        params = {
            "open_bk": {
                "parameter_id": "open_bk",
                "kind": "fact",
                "dimension": "backlog",
                "time_basis": "annual",
                "period": "FY2026",
                "value": 15000.0,
                "definition": "Opening backlog mislabeled annual",
            },
            "fake_rev": {
                "parameter_id": "fake_rev",
                "kind": "derived_fact",
                "dimension": "revenue",
                "time_basis": "annual",
                "period": "FY2026",
                "formula": "x0",
                "input_parameter_ids": ["open_bk"],
                "value": 15000.0,
                "definition": "Attempted stock-as-revenue alias",
            },
        }
        with self.assertRaises(ForecastInputError):
            validate_derived_flow_ancestry("fake_rev", params["fake_rev"], params)


class BomInputCliTests(unittest.TestCase):
    def test_fix_hashes_accepts_utf8_bom_and_utf16_bom(self) -> None:
        from rf_forecast.cli import fix_hashes

        data = forecast_document()
        with tempfile.TemporaryDirectory() as tmp:
            for name, enc in (("utf8bom.json", "utf-8-sig"), ("utf16.json", "utf-16")):
                path = Path(tmp) / name
                path.write_text(json.dumps(data), encoding=enc)
                rc = fix_hashes.main([str(path), "--check"])
                self.assertEqual(rc, 0, f"failed on {enc}")


if __name__ == "__main__":
    unittest.main()
