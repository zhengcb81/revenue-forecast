"""Regression tests for FG-20 (float-dust snap), FG-21a (safe failure reason
preservation & ISO-2 market candidates), and FG-25 (global ISO-4217 currencies)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from rf_forecast.engine.research.input_quantities import (  # noqa: E402
    convert_input_quantity,
    money_currency,
    same_money_currency,
)
from rf_forecast.reporting.revenue_report import _num  # noqa: E402
from rf_forecast.sources.filing_upstream_cause import (  # noqa: E402
    safe_failure_message,
    validated_failure_candidates,
)


def test_fg20_num_snaps_ieee754_subtraction_dust_to_zero():
    assert _num(8.3266727e-15) == "0.00"
    assert _num(-8.3266727e-15) == "0.00"
    assert _num(1e-13) == "0.00"
    # Genuine small coefficients must NOT be erased
    assert _num(0.0004) == "0.0004"
    assert _num(-0.00125) == "-0.00125"
    assert _num(1234.56) == "1,234.56"


def test_fg21a_safe_failure_message_preserves_snake_case_reason_and_blocks_raw_leaks():
    # Known upstream cause codes stay intact instead of collapsing to 'unspecified'
    msg = safe_failure_message(
        {
            "status": "ambiguous",
            "reason": "multiple_local_matches",
            "upstream_cause": {"code": "multiple_local_matches"},
        },
        prefix="filing_fetch",
    )
    assert msg == "filing_fetch: status=ambiguous: multiple_local_matches"

    msg_novel = safe_failure_message(
        {"status": "not_found", "reason": "reported_fiscal_year_unconfirmed"},
        prefix="filing_fetch",
    )
    assert msg_novel == "filing_fetch: status=not_found: reported_fiscal_year_unconfirmed"

    # Dirty strings (paths, URLs, spaces, uppercase) still collapse safely to unspecified
    msg_dirty = safe_failure_message(
        {"status": "not_found", "reason": "https://secret.example/token=abc failed"},
        prefix="filing_fetch",
    )
    assert msg_dirty == "filing_fetch: status=not_found: unspecified"


def test_fg21a_validated_failure_candidates_accepts_global_iso2_markets():
    candidates = validated_failure_candidates(
        [
            {"ticker": "EUZ.DE", "canonical_name": "Eckert & Ziegler SE", "market": "DE", "exchange": "XETRA"},
            {"ticker": "6861.T", "canonical_name": "Keyence Corp", "market": "JP", "exchange": "TSE"},
            {"ticker": "MSFT", "canonical_name": "Microsoft", "market": "US", "exchange": "NASDAQ"},
            {"ticker": "BAD", "canonical_name": "Invalid Market", "market": "EUROPE", "exchange": "X"},
        ]
    )
    assert candidates is not None
    assert [c["market"] for c in candidates] == ["DE", "JP", "US"]


@pytest.mark.parametrize("code", ["EUR", "GBP", "JPY", "CHF", "DKK", "TWD", "KRW", "CAD", "AUD", "SGD"])
def test_fg25_global_iso4217_currencies_supported(code: str):
    assert money_currency(code) == code.lower()
    assert same_money_currency(code, code.lower()) is True
    assert same_money_currency(code, "USD") is False
    rec = convert_input_quantity(1.5, input_unit=f"{code.lower()}_billion", engine_unit=f"{code.lower()}_million")
    assert rec["engine_value"] == pytest.approx(1500.0)


def test_fg26_qualitative_range_target_accepts_rationale_support_and_preserves_source_ids():
    from rf_forecast.engine.revenue_core import text_sha256
    from rf_forecast.reporting.forecast_application import run_forecast
    from rf_forecast.reporting.revenue_report import validate_published_forecast
    from test_recognition_bridge import forecast_document

    data = forecast_document()
    excerpt = "Management targets mid- to high-single-digit system sales CAGR over 2026-2028."
    data["evidence_claims"].append(
        {
            "claim_id": "claim_qual_tgt",
            "source_id": "filing",
            "target_type": "management_target",
            "target_id": "qual_sys_sales_cagr",
            "support_type": "rationale_support",
            "locator": "Investor Day press release",
            "excerpt": excerpt,
            "excerpt_sha256": text_sha256(excerpt),
            "content_sha256": "a" * 64,
            "verification_status": "opened_and_checked",
            "verified_by": "fg26-test",
            "verified_date": data["as_of_date"],
            "capture_receipt_sha256": data["sources"][0]["capture"]["receipt_sha256"],
        }
    )
    data["management_targets"] = [
        {
            "target_id": "qual_sys_sales_cagr",
            "statement": excerpt,
            "metric_name": "system sales CAGR",
            "metric_definition": "constant-currency system sales CAGR (Company + Franchisees)",
            "target_period": "FY2026-FY2028",
            "raw_value_kind": "qualitative_range",
            "raw_label": "mid- to high-single-digit",
            "raw_target_value": None,
            "raw_unit": "qualitative growth range",
            "raw_currency": "dimensionless",
            "raw_scale": "ratio",
            "measurement_basis": "ambiguous",
            "measurement_periods": [],
            "measurement_rationale": "Qualitative and perimeter-mismatched.",
            "materiality": "material",
            "commitment_strength": "goal",
            "scope": {"type": "custom", "name": "System sales"},
            "perimeter_status": "mismatch",
            "perimeter_notes": "System sales include franchisee retail sales.",
            "comparison": "approximately",
            "comparison_value": None,
            "comparison_currency": None,
            "comparison_scale": None,
            "normalization_rationale": "Unmodeled perimeter mismatch.",
            "treatment": "unmodeled_data_gap",
            "unmodeled_reason": "qualitative_and_perimeter_mismatch",
            "mapped_parameter_ids": [],
            "mapped_scenarios": [],
            "claim_ids": ["claim_qual_tgt"],
            "rationale": "Recorded honestly as an unmodeled qualitative gap.",
        }
    ]
    data["management_communication_coverage"][0]["material_revenue_target_ids"] = ["qual_sys_sales_cagr"]
    result = run_forecast(data)
    validate_published_forecast(result, data)
    tgt = result["management_target_coverage"]["targets"][0]
    assert tgt["source_ids"] == ["filing"]
    assert tgt["treatment"] == "unmodeled_data_gap"


def test_fg30_lint_input_catches_source_type_persistence_recognition_and_target_support():
    from rf_forecast.cli import lint_input

    data = {
        "sources": [{"source_id": "s1", "source_type": "earnings_call", "capture": {"captured_date": "2026-12-29", "snapshot_sha256": "0" * 64}}],
        "evidence_claims": [
            {"claim_id": "c_rec", "target_type": "recognition_policy", "target_id": "SegA", "support_type": "rationale_support"},
            {"claim_id": "c_tgt", "target_type": "management_target", "target_id": "t1", "support_type": "rationale_support"},
        ],
        "parameters": [],
        "segments": [{"name": "SegA", "recognition": {"accounting_policy_claim_ids": ["c_rec"]}}],
        "management_targets": [{"target_id": "t1", "raw_value_kind": "numeric_range", "claim_ids": ["c_tgt"]}],
        "growth_driver_tree": {"drivers": [{"driver_id": "d1", "persistence": "cyclical_plus_structural", "evidence_nodes": []}]},
    }
    claim_index = {c["claim_id"]: c for c in data["evidence_claims"]}
    cap_findings = lint_input._check_capture_shape(data)
    assert any(f["category"] == "source_type" for f in cap_findings)

    ref_findings = lint_input._check_references(data, {"s1"}, claim_index, {})
    cats = {f["category"] for f in ref_findings}
    assert "reference" in cats
    assert "target_claim" in cats
    assert "driver_enum" in cats


def test_fg32_revenue_report_preserves_bps_ratio_precision_in_sensitivities_and_trace():
    from rf_forecast.reporting.revenue_report import _param_num

    assert _param_num(0.0397, "ratio") == "0.0397"
    assert _param_num(0.0427, "ratio") == "0.0427"
    assert _param_num(0.0251, "ratio") == "0.0251"
    assert _param_num(0.0281, "ratio") == "0.0281"
    assert _param_num(0.04, "ratio") == "0.04"
    assert _param_num(1234.56, "revenue") == "1,234.56"
    assert _param_num(8.3e-15, "ratio") == "0.00"
    assert _param_num(3.6379788e-12, "revenue") == "0.00"


def test_fg36_lint_input_catches_policy_support_counterevidence_conclusion_and_mixed_boundary():
    from rf_forecast.cli import lint_input

    data = {
        "sources": [{"source_id": "s1", "source_type": "regulatory_filing", "capture": {"captured_date": "2026-12-29", "snapshot_sha256": "0" * 64}}],
        "evidence_claims": [
            {"claim_id": "c_p", "target_type": "parameter", "target_id": "p1", "support_type": "exact_value", "evidence_role": "counterevidence"},
            {"claim_id": "c_rec", "target_type": "recognition_policy", "target_id": "recognition:SegA", "support_type": "rationale_support"},
        ],
        "parameters": [{"parameter_id": "p1", "source_ids": ["s1"], "claim_ids": ["c_p"]}],
        "segments": [{"name": "SegA", "recognition": {"timing": "mixed", "presentation": "gross", "accounting_policy_claim_ids": ["c_rec"]}}],
        "research_coverage": [{"dimension": "demand", "status": "mapped"}],
    }
    claim_index = {c["claim_id"]: c for c in data["evidence_claims"]}
    param_index = {p["parameter_id"]: p for p in data["parameters"]}
    findings = lint_input._check_references(data, {"s1"}, claim_index, param_index)
    msgs = " | ".join(f["message"] for f in findings)
    assert "counterevidence" in msgs
    assert "aggregation_boundary" in msgs
    assert "policy_support" in msgs
    assert "conclusion" in msgs


def test_fg40_confidence_quality_gates_include_targets_and_drivers_on_schema_3_10():
    import copy
    from rf_forecast.cli.revenue_forecast import run_forecast
    from test_recognition_bridge import forecast_document

    data = copy.deepcopy(forecast_document())
    data["schema_version"] = "3.10"
    result = run_forecast(data)
    gates = result["confidence"]["quality_gates"]
    assert gates["management_target_coverage"] is True
    assert gates["growth_driver_tree"] is True


def test_fg41_unmodeled_data_gap_target_allows_strict_relative_comparison():
    import copy
    from rf_forecast.cli.revenue_forecast import run_forecast
    from rf_forecast.contracts.evidence import text_sha256
    from rf_forecast.reporting.forecast_output_validation import validate_published_forecast
    from test_recognition_bridge import forecast_document

    data = copy.deepcopy(forecast_document())
    excerpt = "Management aspires to more than 50% platform volume share over the long term."
    base_claim = copy.deepcopy(data["evidence_claims"][0])
    base_claim.update(
        {
            "claim_id": "claim_gt_aspiration",
            "source_id": "filing",
            "target_type": "management_target",
            "target_id": "unmodeled_gt_aspiration",
            "locator": "Annual report p. 12",
            "excerpt": excerpt,
            "excerpt_sha256": text_sha256(excerpt),
            "support_type": "rationale_support",
            "extracted_value": None,
            "extracted_unit": None,
            "extracted_period": None,
        }
    )
    data["evidence_claims"].append(base_claim)
    data["management_targets"] = [
        {
            "target_id": "unmodeled_gt_aspiration",
            "statement": excerpt,
            "metric_name": "platform volume share",
            "metric_definition": "share of total cross-border volume",
            "target_period": "long-term undated",
            "raw_value_kind": "qualitative_range",
            "raw_label": "more than 50%",
            "raw_target_value": None,
            "raw_unit": "share",
            "raw_currency": "dimensionless",
            "raw_scale": "ratio",
            "measurement_basis": "ambiguous",
            "measurement_periods": [],
            "measurement_rationale": "Undated volume-share aspiration.",
            "materiality": "material",
            "commitment_strength": "aspiration",
            "scope": {"type": "custom", "name": "Platform volume share"},
            "perimeter_status": "mismatch",
            "perimeter_notes": "Volume share is not recognized revenue.",
            "comparison": "greater_than",
            "comparison_value": None,
            "comparison_currency": None,
            "comparison_scale": None,
            "normalization_rationale": "Unmodeled non-revenue aspiration.",
            "treatment": "unmodeled_data_gap",
            "unmodeled_reason": "undated_volume_share_aspiration",
            "mapped_parameter_ids": [],
            "mapped_scenarios": [],
            "claim_ids": ["claim_gt_aspiration"],
            "rationale": "Preserves verbatim greater_than wording on unmodeled gap.",
        }
    ]
    data["management_communication_coverage"][0]["material_revenue_target_ids"] = [
        "unmodeled_gt_aspiration"
    ]
    result = run_forecast(data)
    validate_published_forecast(result, data)
    tgt = result["management_target_coverage"]["targets"][0]
    assert tgt["target_id"] == "unmodeled_gt_aspiration"
    assert tgt["comparison"] == "greater_than"
    assert tgt["treatment"] == "unmodeled_data_gap"



