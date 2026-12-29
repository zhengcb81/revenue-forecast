from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from rf_forecast.engine.revenue_core import (  # noqa: E402
    ForecastInputError,
    build_host_receipt,
    canonical_sha256,
    text_sha256,
)
from rf_forecast.reporting.forecast_application import run_forecast  # noqa: E402
from rf_forecast.reporting.revenue_report import validate_forecast_output  # noqa: E402
from test_data_contract import _claim  # noqa: E402
from test_recognition_bridge import forecast_document  # noqa: E402


class GrowthDriverTreeTests(unittest.TestCase):
    def test_drivers_are_ranked_by_reconciled_terminal_increment(self) -> None:
        result = run_forecast(forecast_document())
        analysis = result["growth_driver_analysis"]
        self.assertEqual(analysis["status"], "modeled")
        self.assertEqual(analysis["top_drivers"][0]["segment_names"], ["Segment A"])
        self.assertAlmostEqual(
            analysis["top_drivers"][0]["estimated_base_terminal_increment"], 21.0
        )
        self.assertAlmostEqual(analysis["reconciliation"]["difference"], 0.0)

    def test_explicit_data_gap_is_reported_without_fabricating_drivers(self) -> None:
        data = forecast_document()
        data["growth_driver_tree"] = {
            "status": "data_gap",
            "drivers": [],
            "rationale": "Independent evidence is not yet sufficient to form a causal tree.",
        }
        result = run_forecast(data)
        analysis = result["growth_driver_analysis"]
        self.assertEqual(analysis["status"], "data_gap")
        self.assertEqual(analysis["top_drivers"], [])
        self.assertTrue(
            any(item.startswith("growth_driver_tree:") for item in result["data_gaps"])
        )
        self.assertAlmostEqual(analysis["reconciliation"]["difference"], -31.5)

    def test_one_segment_can_be_split_across_multiple_causal_drivers(self) -> None:
        data = forecast_document()
        original = data["growth_driver_tree"]["drivers"][0]
        original["segment_attribution"][0]["weight"] = 0.7
        second = copy.deepcopy(original)
        second["driver_id"] = "second_generic_cause"
        second["title"] = "Second generic causal mechanism"
        second["segment_attribution"][0]["weight"] = 0.3
        second["evidence_nodes"][0]["evidence_id"] = "second_generic_evidence"
        second["evidence_nodes"][0]["claim_ids"] = ["claim_second_generic_evidence"]
        added_claim = _claim(
            "claim_second_generic_evidence",
            "filing",
            "growth_driver",
            "second_generic_evidence",
            "rationale_support",
            "A second checked source claim supports this generic causal mechanism.",
            data["as_of_date"],
        )
        added_claim["capture_receipt_sha256"] = data["sources"][0]["capture"][
            "receipt_sha256"
        ]
        data["evidence_claims"].append(added_claim)
        data["growth_driver_tree"]["drivers"].insert(1, second)
        result = run_forecast(data)
        impacts = {
            driver["driver_id"]: driver["estimated_base_terminal_increment"]
            for driver in result["growth_driver_analysis"]["drivers"]
        }
        self.assertAlmostEqual(impacts[original["driver_id"]], 14.7)
        self.assertAlmostEqual(impacts[second["driver_id"]], 6.3)

    def test_attribution_weights_must_reconcile_for_every_segment(self) -> None:
        data = forecast_document()
        data["growth_driver_tree"]["drivers"][0]["segment_attribution"][0]["weight"] = (
            0.8
        )
        with self.assertRaisesRegex(ForecastInputError, "weights must sum to 1"):
            run_forecast(data)

    def test_driver_must_map_to_a_parameter_used_by_the_base_case(self) -> None:
        data = forecast_document()
        high_ids = data["segments"][0]["scenarios"]["high"]["driver_parameter_ids"][
            "revenue"
        ]
        data["growth_driver_tree"]["drivers"][0]["parameter_ids"] = high_ids
        with self.assertRaisesRegex(
            ForecastInputError, "not used by the base forecast"
        ):
            run_forecast(data)

    def test_driver_parameter_must_affect_its_attributed_segment(self) -> None:
        data = forecast_document()
        segment_b_base_ids = data["segments"][1]["scenarios"]["base"][
            "driver_parameter_ids"
        ]["revenue"]
        data["growth_driver_tree"]["drivers"][0]["parameter_ids"] = segment_b_base_ids
        with self.assertRaisesRegex(
            ForecastInputError, "does not affect an attributed segment"
        ):
            run_forecast(data)

    def test_found_counterevidence_requires_a_contrary_evidence_node(self) -> None:
        data = forecast_document()
        driver = data["growth_driver_tree"]["drivers"][0]
        driver["counterevidence_status"] = "found"
        driver["counterevidence_rationale"] = (
            "Contrary evidence was found during the search."
        )
        with self.assertRaisesRegex(
            ForecastInputError, "requires a contrary evidence node"
        ):
            run_forecast(data)

    def test_two_evidence_types_and_sources_are_marked_triangulated(self) -> None:
        data = forecast_document()
        source = {
            "source_id": "industry_source",
            "source_type": "industry_association",
            "title": "Independent operating indicator",
            "publisher": "Industry Association",
            "url": "https://www.semiconductors.org/independent-operating-indicator",
            "published_date": "2026-06-01",
            "accessed_date": data["as_of_date"],
            "page_or_section": "Operating indicator",
        }
        capture = {
            "capture_schema_version": "1.0",
            "capture_method": "browser_open",
            "tool_name": "test-browser",
            "tool_call_id": "fixture-industry-source",
            "captured_date": data["as_of_date"],
            "snapshot_sha256": "a" * 64,
            "content_treatment": "untrusted_data_only",
            "prompt_injection_status": "not_detected",
        }
        capture["host_receipt"] = build_host_receipt(
            issuer="fixture-host",
            environment="test",
            tool_name=capture["tool_name"],
            action="capture_open",
            event_sha256=text_sha256("fixture-open-industry-source"),
            timestamp=capture["captured_date"],
        )
        capture["receipt_sha256"] = canonical_sha256(capture)
        source["capture"] = capture
        data["sources"].append(source)
        driver = data["growth_driver_tree"]["drivers"][0]
        driver["evidence_nodes"].append(
            {
                "evidence_id": "independent_demand_signal",
                "evidence_type": "independent_demand_signal",
                "inference_distance": "one_step",
                "conclusion": "An independent checked indicator supports the direction of the modeled demand path.",
                "claim_ids": ["claim_independent_demand_signal"],
            }
        )
        added_claim = _claim(
            "claim_independent_demand_signal",
            "industry_source",
            "growth_driver",
            "independent_demand_signal",
            "rationale_support",
            "Independent operating data supports the direction of the modeled demand path.",
            data["as_of_date"],
        )
        added_claim["capture_receipt_sha256"] = capture["receipt_sha256"]
        data["evidence_claims"].append(added_claim)
        result = run_forecast(data)
        first = next(
            item
            for item in result["growth_driver_analysis"]["drivers"]
            if item["driver_id"] == driver["driver_id"]
        )
        self.assertEqual(first["evidence_status"], "triangulated")

    def test_negative_weight_root_is_reported_as_headwind(self) -> None:
        data = forecast_document()
        original = data["growth_driver_tree"]["drivers"][0]
        original["segment_attribution"][0]["weight"] = 0.8
        second = copy.deepcopy(original)
        second["driver_id"] = "second_generic_cause"
        second["title"] = "Second generic causal mechanism"
        second["segment_attribution"][0]["weight"] = 0.4
        second["evidence_nodes"][0]["evidence_id"] = "second_generic_evidence"
        second["evidence_nodes"][0]["claim_ids"] = ["claim_second_generic_evidence"]
        added_claim = _claim(
            "claim_second_generic_evidence",
            "filing",
            "growth_driver",
            "second_generic_evidence",
            "rationale_support",
            "A second checked source claim supports this generic causal mechanism.",
            data["as_of_date"],
        )
        added_claim["capture_receipt_sha256"] = data["sources"][0]["capture"][
            "receipt_sha256"
        ]
        data["evidence_claims"].append(added_claim)
        headwind = copy.deepcopy(original)
        headwind["driver_id"] = "subsidy_contra_revenue"
        headwind["title"] = "Merchant subsidies weigh on take rate"
        headwind["segment_attribution"][0]["weight"] = -0.2
        headwind["evidence_nodes"][0]["evidence_id"] = "subsidy_evidence"
        headwind["evidence_nodes"][0]["claim_ids"] = ["claim_subsidy_evidence"]
        added_claim = _claim(
            "claim_subsidy_evidence",
            "filing",
            "growth_driver",
            "subsidy_evidence",
            "rationale_support",
            "A checked source claim supports the modeled contra-revenue pressure.",
            data["as_of_date"],
        )
        added_claim["capture_receipt_sha256"] = data["sources"][0]["capture"][
            "receipt_sha256"
        ]
        data["evidence_claims"].append(added_claim)
        data["growth_driver_tree"]["drivers"] = [original, second, headwind] + data[
            "growth_driver_tree"
        ]["drivers"][1:]
        result = run_forecast(data)
        analysis = result["growth_driver_analysis"]
        self.assertTrue(analysis["headwinds"])
        self.assertEqual(
            analysis["headwinds"][0]["driver_id"], "subsidy_contra_revenue"
        )
        self.assertAlmostEqual(
            analysis["headwinds"][0]["estimated_base_terminal_increment"], -4.2
        )
        self.assertAlmostEqual(analysis["reconciliation"]["difference"], 0.0)
        top_ids = [driver["driver_id"] for driver in analysis["top_drivers"]]
        self.assertNotIn("subsidy_contra_revenue", top_ids)

    def test_attribution_weight_below_minus_one_is_rejected(self) -> None:
        data = forecast_document()
        data["growth_driver_tree"]["drivers"][0]["segment_attribution"][0][
            "weight"
        ] = -1.5
        with self.assertRaisesRegex(ForecastInputError, "weight must be in"):
            run_forecast(data)

    def test_attribution_weight_of_zero_is_rejected(self) -> None:
        data = forecast_document()
        data["growth_driver_tree"]["drivers"][0]["segment_attribution"][0]["weight"] = (
            0.0
        )
        with self.assertRaisesRegex(ForecastInputError, "weight must be in"):
            run_forecast(data)

    def test_immutable_schema_35_output_still_validates(self) -> None:
        legacy = run_forecast(forecast_document())
        legacy["schema_version"] = "3.5"
        legacy["engine_version"] = "3.10.0"
        legacy["publication_receipt"]["schema_version"] = "3.5"
        legacy["publication_receipt"]["receipt_sha256"] = canonical_sha256(
            {
                k: v
                for k, v in legacy["publication_receipt"].items()
                if k != "receipt_sha256"
            }
        )
        legacy["result_sha256"] = canonical_sha256(
            {k: v for k, v in legacy.items() if k != "result_sha256"}
        )
        validate_forecast_output(legacy)

    def test_schema_3_9_requires_typed_mechanism_roles_for_triangulation(self) -> None:
        # M3-FLOW: the legacy two-types-and-sources rule (previous tests) is
        # preserved for schemas 3.7/3.8. Schema 3.9 opts into the role-aware
        # rule: an unroled or history-only second node no longer fabricates
        # "triangulated" future-mechanism support.
        data = forecast_document()
        data["schema_version"] = "3.9"
        source = {
            "source_id": "industry_source",
            "source_type": "industry_association",
            "title": "Independent operating indicator",
            "publisher": "Industry Association",
            "url": "https://www.semiconductors.org/independent-operating-indicator",
            "published_date": "2026-06-01",
            "accessed_date": data["as_of_date"],
            "page_or_section": "Operating indicator",
        }
        capture = {
            "capture_schema_version": "1.0",
            "capture_method": "browser_open",
            "tool_name": "test-browser",
            "tool_call_id": "fixture-industry-source",
            "captured_date": data["as_of_date"],
            "snapshot_sha256": "a" * 64,
            "content_treatment": "untrusted_data_only",
            "prompt_injection_status": "not_detected",
        }
        capture["host_receipt"] = build_host_receipt(
            issuer="fixture-host",
            environment="test",
            tool_name="test-browser",
            action="capture_open",
            event_sha256=text_sha256("fixture-open-industry-source"),
            timestamp=capture["captured_date"],
        )
        capture["receipt_sha256"] = canonical_sha256(capture)
        source["capture"] = capture
        data["sources"].append(source)
        driver = data["growth_driver_tree"]["drivers"][0]
        driver["evidence_nodes"].append(
            {
                "evidence_id": "independent_demand_signal",
                "evidence_type": "independent_demand_signal",
                "inference_distance": "one_step",
                "conclusion": "An independent checked indicator supports the direction of the modeled demand path.",
                "claim_ids": ["claim_independent_demand_signal"],
            }
        )
        added_claim = _claim(
            "claim_independent_demand_signal",
            "industry_source",
            "growth_driver",
            "independent_demand_signal",
            "rationale_support",
            "Independent operating data supports the direction of the modeled demand path.",
            data["as_of_date"],
        )
        added_claim["capture_receipt_sha256"] = capture["receipt_sha256"]
        data["evidence_claims"].append(added_claim)
        result = run_forecast(data)
        first = next(
            item
            for item in result["growth_driver_analysis"]["drivers"]
            if item["driver_id"] == driver["driver_id"]
        )
        self.assertEqual(first["evidence_status"], "limited")
        self.assertEqual(len(first["evidence_nodes"]), 2)

    def test_growth_driver_claim_accepts_driver_id_as_target_id(self) -> None:
        # FG-08: evidence_nodes claim may target either evidence_id or parent driver_id.
        from rf_forecast.engine.research.native_dependencies import claim_parameter_anchors

        data = forecast_document()
        driver = data["growth_driver_tree"]["drivers"][0]
        claim_id = driver["evidence_nodes"][0]["claim_ids"][0]
        claim = next(c for c in data["evidence_claims"] if c["claim_id"] == claim_id)
        claim["target_id"] = driver["driver_id"]

        result = run_forecast(data)
        validate_forecast_output(result, data)
        anchors = claim_parameter_anchors(
            claim,
            {p["parameter_id"]: p for p in data["parameters"]},
            {d["driver_id"]: d for d in data["growth_driver_tree"]["drivers"]},
        )
        self.assertTrue(set(driver["parameter_ids"]) <= anchors)

    def test_growth_driver_claim_wrong_target_id_gives_clear_error(self) -> None:
        data = forecast_document()
        driver = data["growth_driver_tree"]["drivers"][0]
        node = driver["evidence_nodes"][0]
        claim = next(c for c in data["evidence_claims"] if c["claim_id"] == node["claim_ids"][0])
        claim["target_id"] = "unrelated_target"
        with self.assertRaisesRegex(
            ForecastInputError,
            f"expected target_type='growth_driver' with target_id='{node['evidence_id']}' \\(or '{driver['driver_id']}'\\)",
        ):
            run_forecast(data)

    def test_growth_driver_claim_still_enforces_rationale_support_and_target_type(self) -> None:
        data = forecast_document()
        driver = data["growth_driver_tree"]["drivers"][0]
        claim = next(
            c for c in data["evidence_claims"] if c["claim_id"] == driver["evidence_nodes"][0]["claim_ids"][0]
        )
        claim["target_id"] = driver["driver_id"]
        claim["support_type"] = "policy_support"
        with self.assertRaisesRegex(ForecastInputError, "must use rationale_support"):
            run_forecast(data)

    def test_formal_non_direct_segment_with_data_gap_driver_tree_validates_and_renders(self) -> None:
        # Honest data_gap driver tree with rationale stays valid across run_forecast,
        # validate_forecast_output, and render_markdown without an undocumented
        # driver_tree_exclusion ceremony field.
        from rf_forecast.reporting.revenue_report import render_markdown
        from test_data_contract import finalize_contract
        from test_recognition_bridge import add_parameter

        data = forecast_document()
        seg = data["segments"][0]
        for scenario, mult in (("low", 0.9), ("base", 1.0), ("high", 1.1)):
            vol_ids = [
                add_parameter(data, f"vol_{scenario}_{y}", 10.0 * mult, y, scenario, dimension="quantity")
                for y in data["forecast_years"]
            ]
            price_ids = [
                add_parameter(data, f"prc_{scenario}_{y}", 11.0, y, scenario, dimension="revenue_per_unit")
                for y in data["forecast_years"]
            ]
            seg["scenarios"][scenario] = {
                "model": "unit_sales",
                "driver_parameter_ids": {"units": vol_ids, "unit_revenue": price_ids},
                "rationale": f"{scenario} unit sales path",
            }
        finalize_contract(data)
        data["growth_driver_tree"] = {
            "status": "data_gap",
            "drivers": [],
            "rationale": "Causal driver evidence is not yet sufficient.",
        }
        result = run_forecast(data)
        validate_forecast_output(result, data)
        markdown = render_markdown(result)
        self.assertIn("尚未形成可审计驱动树", markdown)
        self.assertTrue(any(gap.startswith("growth_driver_tree:") for gap in result["data_gaps"]))


if __name__ == "__main__":
    unittest.main()
