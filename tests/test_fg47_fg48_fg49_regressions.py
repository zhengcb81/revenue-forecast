"""Regression tests for FG-47, FG-48, FG-49 (2026-12-30)."""

from __future__ import annotations

import copy
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from test_recognition_bridge import forecast_document  # noqa: E402
from rf_forecast.cli import fix_hashes, lint_input  # noqa: E402
from rf_forecast.contracts.document import validate_evidence_claims, validate_parameters, validate_sources  # noqa: E402
from rf_forecast.contracts.evidence import parse_iso_date  # noqa: E402
from rf_forecast.sources import source_preparation  # noqa: E402


class TestFG47FG48FG49(unittest.TestCase):
    def setUp(self) -> None:
        self.base = forecast_document()

    def test_fg47_value_range_allowed_on_numeric_range_management_target(self) -> None:
        """FG-47: numeric_range management target claim may use evidence_role='value_range' with extracted_value=None."""
        data = copy.deepcopy(self.base)
        src_id = data["sources"][0]["source_id"]
        data["management_targets"] = [
            {
                "target_id": "fy26_rev_range",
                "target_text": "FY2026 revenue is expected to be $11,100M-$11,200M.",
                "commitment_strength": "formal_guidance",
                "raw_value_kind": "numeric_range",
                "raw_range_low": 11100.0,
                "raw_range_high": 11200.0,
                "raw_currency": "USD",
                "raw_unit": "USD million",
                "source_period": "FY2026",
                "measurement_basis": "single_year",
                "model_periods": ["FY2026"],
                "metric_perimeter": "company_recognized_revenue",
                "comparison_basis": "annual_recognized_revenue",
                "comparison_range_low": 11100.0,
                "comparison_range_high": 11200.0,
                "treatment": "unmodeled_data_gap",
                "gap_reason": "illustration",
                "claim_ids": ["claim_mt_range"],
            }
        ]
        data["evidence_claims"].append(
            {
                "claim_id": "claim_mt_range",
                "source_id": src_id,
                "target_type": "management_target",
                "target_id": "fy26_rev_range",
                "support_type": "exact_value",
                "evidence_role": "value_range",
                "locator": "Item 7 p. 1",
                "excerpt": "FY2026 revenue is expected to be $11,100M-$11,200M.",
                "excerpt_sha256": "0" * 64,
                "verified_by": "analyst",
                "verified_date": "2026-07-01",
                "verification_status": "opened_and_checked",
            }
        )
        fix_hashes.apply_hash_fixes(data)
        self.assertEqual(lint_input.lint(data), [])

        as_of = parse_iso_date(data["as_of_date"], "as_of_date")
        src_idx = validate_sources(data, as_of)
        param_idx = validate_parameters(data, src_idx)
        claims_idx = validate_evidence_claims(data, src_idx, param_idx, as_of)
        self.assertIn("claim_mt_range", claims_idx)

    def test_fg48_lint_catches_all_eight_parity_gaps(self) -> None:
        # 1. Duplicate source_ids on a parameter
        d1 = copy.deepcopy(self.base)
        p0 = d1["parameters"][0]
        p0["source_ids"] = [p0["source_ids"][0], p0["source_ids"][0]]
        f1 = lint_input.lint(d1)
        self.assertTrue(any("duplicate source reference" in f["message"] for f in f1), f1)

        # 2. Wrong scenario key 'drivers' instead of 'driver_parameter_ids'
        d2 = copy.deepcopy(self.base)
        sc = d2["segments"][0]["scenarios"]["base"]
        sc["drivers"] = sc.pop("driver_parameter_ids")
        f2 = lint_input.lint(d2)
        self.assertTrue(any(f["category"] == "segment_shape" and "driver_parameter_ids" in f["message"] for f in f2), f2)

        # 3 & 4. numeric_range carrying extracted_value + ambiguous target with out_of_horizon
        d3 = copy.deepcopy(self.base)
        src_id = d3["sources"][0]["source_id"]
        d3["management_targets"] = [
            {
                "target_id": "t_bad",
                "raw_value_kind": "numeric_range",
                "measurement_basis": "ambiguous",
                "treatment": "out_of_horizon",
                "claim_ids": ["c_t_bad"],
            }
        ]
        d3["evidence_claims"].append(
            {
                "claim_id": "c_t_bad",
                "source_id": src_id,
                "target_type": "management_target",
                "target_id": "t_bad",
                "support_type": "exact_value",
                "extracted_value": 100.0,
                "locator": "p.1",
                "excerpt": "range 90-110",
                "excerpt_sha256": "0" * 64,
                "verified_by": "analyst",
                "verified_date": "2026-07-01",
                "verification_status": "opened_and_checked",
            }
        )
        f3 = lint_input.lint(d3)
        self.assertTrue(any(f["category"] == "target_basis" for f in f3), f3)
        self.assertTrue(any(f["category"] == "target_claim" and "cannot carry extracted_value" in f["message"] for f in f3), f3)

        # 5. value_range evidence_role without exact value on a parameter claim
        d5 = copy.deepcopy(self.base)
        claim = next(c for c in d5["evidence_claims"] if c.get("support_type") == "rationale_support")
        claim["evidence_role"] = "value_range"
        f5 = lint_input.lint(d5)
        self.assertTrue(any(f["category"] == "claim_role" and "value_range" in f["message"] for f in f5), f5)

        # 6. growth_driver_tree referencing unused Base parameter
        d6 = copy.deepcopy(self.base)
        d6["parameters"].append(
            {
                "parameter_id": "unused_base_param",
                "kind": "analyst_assumption",
                "value": 1.0,
                "unit": "USD million",
                "dimension": "revenue",
                "period": "FY2026",
                "scenario": "base",
                "definition": "unused",
                "rationale": "unused",
            }
        )
        d6["growth_driver_tree"]["drivers"][0]["parameter_ids"].append("unused_base_param")
        f6 = lint_input.lint(d6)
        self.assertTrue(any("not used by the base forecast" in f["message"] for f in f6), f6)

        # 7. growth_driver_tree attribution weight > 1.0
        d7 = copy.deepcopy(self.base)
        d7["growth_driver_tree"]["drivers"][0]["segment_attribution"][0]["weight"] = 1.25
        f7 = lint_input.lint(d7)
        self.assertTrue(any("must be in [-1, 1]" in f["message"] for f in f7), f7)

        # 8. ancestor ratio sensitivity missing sensitivity_domain
        d8 = copy.deepcopy(self.base)
        seg = d8["segments"][0]
        target_pid = next(iter(seg["scenarios"]["base"]["driver_parameter_ids"].values()))[0]
        target_param = next(p for p in d8["parameters"] if p["parameter_id"] == target_pid)
        d8["parameters"].append(
            {
                "parameter_id": "anc_ratio_nodomain",
                "kind": "analyst_assumption",
                "value": 0.1,
                "unit": "ratio",
                "dimension": "ratio",
                "period": target_param["period"],
                "scenario": "base",
                "definition": "ancestor ratio",
                "rationale": "ancestor ratio",
            }
        )
        target_param["kind"] = "derived_fact"
        target_param["formula"] = "x0"
        target_param["input_parameter_ids"] = ["anc_ratio_nodomain"]
        d8.setdefault("sensitivity_tests", []).append({"parameter_id": "anc_ratio_nodomain", "shock_type": "pct", "low_delta": -0.1, "high_delta": 0.1})
        f8 = lint_input.lint(d8)
        self.assertTrue(any(f["category"] == "sensitivity" and "sensitivity_domain" in f["message"] for f in f8), f8)

        # 9 (FG-50). Missing scenario rationale + CAS/EO non-financial exclusion
        d9 = copy.deepcopy(self.base)
        d9["segments"][0]["scenarios"]["low"].pop("rationale", None)
        f9 = lint_input.lint(d9)
        self.assertTrue(any(f["category"] == "segment_shape" and "rationale" in f["message"] for f in f9), f9)
        self.assertEqual(lint_input._conclusion_digit_tokens("遵循 CAS 14/21 与美国 EO 14421 披露口径"), [])

    def test_fg49_source_preparation_forwards_debug_and_reads_utf8_bom(self) -> None:
        cmd = source_preparation._filing_fetch_command(
            (sys.executable,),
            filing_fetch_root=None,
            company_wiki_config=None,
            allow_download=False,
            timeout_seconds=60.0,
            debug=True,
        )
        self.assertIn("--debug", cmd)
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            req = Path(tmp) / "bom.json"
            req.write_bytes(b"\xef\xbb\xbf" + json.dumps({"company_query": "SNPS"}).encode("utf-8"))

            class _FakeRuntime:
                def note_input(self, _data: str) -> None:
                    pass

            parsed = source_preparation._read_request(_FakeRuntime(), str(req))  # type: ignore[arg-type]
            self.assertEqual(parsed["company_query"], "SNPS")


if __name__ == "__main__":
    unittest.main()
