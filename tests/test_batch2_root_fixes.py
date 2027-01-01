"""Regression tests for P1 Batch 2 root-cause fixes (FIX-RF-01 & FIX-RF-02)."""

from __future__ import annotations

import copy
import json
import subprocess
import sys
from pathlib import Path

from rf_forecast.cli import lint_input

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
SAMPLE_INPUT = ROOT / "tests" / "fixtures" / "valid_sample_input.json"


def _load_valid_sample() -> dict:
    if SAMPLE_INPUT.is_file():
        return json.loads(SAMPLE_INPUT.read_text(encoding="utf-8-sig"))
    # Fallback to any real validated output fixture in repo tests
    for cand in sorted((ROOT / "tests").rglob("*.json")):
        try:
            obj = json.loads(cand.read_text(encoding="utf-8-sig"))
        except Exception:
            continue
        if isinstance(obj, dict) and {"schema_version", "sources", "parameters", "evidence_claims", "segments"} <= set(obj):
            return obj
    raise AssertionError("no sample input fixture found")


def _minimal_doc() -> dict:
    return {
        "schema_version": "3.10",
        "company_name": "Test Corp",
        "as_of_date": "2026-12-31",
        "currency": "USD",
        "unit": "USD million",
        "fiscal_year_end": "12-31",
        "base_year": 2025,
        "forecast_years": [2026],
        "historical_revenue": [
            {
                "year": 2025,
                "revenue": 100.0,
                "source_id": "src_1",
                "claim_ids": ["cl_hist_2025"],
            }
        ],
        "sources": [
            {
                "source_id": "src_1",
                "source_type": "regulatory_filing",
                "title": "FY2025 10-K",
                "publisher": "SEC",
                "published_date": "2026-02-01",
                "capture": {
                    "captured_date": "2026-12-31",
                    "snapshot_sha256": "a" * 64,
                },
            }
        ],
        "parameters": [
            {
                "parameter_id": "p_base",
                "kind": "reported_fact",
                "value": 100.0,
                "unit": "USD million",
                "dimension": "money",
                "period": "FY2025",
                "source_ids": ["src_1"],
                "claim_ids": ["cl_base"],
            },
            {
                "parameter_id": "p_g26",
                "kind": "analyst_assumption",
                "value": 0.1,
                "unit": "ratio",
                "dimension": "ratio",
                "period": "FY2026",
                "source_ids": ["src_1"],
                "claim_ids": ["cl_g26"],
            },
        ],
        "evidence_claims": [
            {
                "claim_id": "cl_hist_2025",
                "source_id": "src_1",
                "target_type": "historical_revenue",
                "target_id": "historical_revenue:2025",
                "support_type": "exact_value",
                "evidence_role": "history_base",
                "extracted_value": 100.0,
                "unit": "USD million",
                "period": "FY2025",
                "locator": "p.1",
                "excerpt": "FY2025 revenue was 100.0",
                "excerpt_sha256": "b" * 64,
                "content_sha256": "a" * 64,
                "verification_status": "opened_and_checked",
                "verified_by": "test",
                "verified_date": "2026-12-31",
            },
            {
                "claim_id": "cl_base",
                "source_id": "src_1",
                "target_type": "parameter",
                "target_id": "p_base",
                "support_type": "exact_value",
                "evidence_role": "history_base",
                "extracted_value": 100.0,
                "unit": "USD million",
                "period": "FY2025",
                "locator": "p.1",
                "excerpt": "Segment revenue 100.0",
                "excerpt_sha256": "b" * 64,
                "content_sha256": "a" * 64,
                "verification_status": "opened_and_checked",
                "verified_by": "test",
                "verified_date": "2026-12-31",
            },
            {
                "claim_id": "cl_g26",
                "source_id": "src_1",
                "target_type": "parameter",
                "target_id": "p_g26",
                "support_type": "rationale_support",
                "evidence_role": "mechanism_direction",
                "locator": "p.2",
                "excerpt": "Demand expanding",
                "excerpt_sha256": "b" * 64,
                "content_sha256": "a" * 64,
                "verification_status": "opened_and_checked",
                "verified_by": "test",
                "verified_date": "2026-12-31",
            },
        ],
        "segments": [],
        "management_targets": [],
        "management_communication_coverage": [],
        "research_coverage": [],
        "sensitivity_tests": [],
        "data_gaps": [],
        "disconfirming_indicators": [],
    }


def _claim_ref_messages(doc: dict) -> list[str]:
    return [
        f["message"]
        for f in lint_input.lint(doc)
        if f["category"] in {"claim_role", "reference"}
    ]


def test_fix_rf_01_lint_catches_directional_role_with_extracted_value() -> None:
    doc = _minimal_doc()
    # Clean baseline: history_base + exact_value on reported_fact & historical_revenue is allowed.
    assert _claim_ref_messages(doc) == []

    # Directional history_base on analyst_assumption with extracted_value MUST fail lint.
    bad = copy.deepcopy(doc)
    bad["evidence_claims"][2]["evidence_role"] = "history_base"
    bad["evidence_claims"][2]["extracted_value"] = 0.1
    msgs = _claim_ref_messages(bad)
    assert any("directional evidence_role history_base cannot carry extracted_value" in m for m in msgs)
    assert any("history_base claims alone cannot support assumption p_g26" in m for m in msgs)

    # Directional mechanism_direction carrying extracted_value MUST fail lint.
    bad2 = copy.deepcopy(doc)
    bad2["evidence_claims"][2]["extracted_value"] = 0.1
    msgs2 = _claim_ref_messages(bad2)
    assert any("directional evidence_role mechanism_direction cannot carry extracted_value" in m for m in msgs2)

    # Unknown evidence_role MUST fail lint.
    bad3 = copy.deepcopy(doc)
    bad3["evidence_claims"][2]["evidence_role"] = "leading_indicator"
    msgs3 = _claim_ref_messages(bad3)
    assert any("unsupported evidence_role for cl_g26" in m for m in msgs3)


def test_fix_rf_01_lint_catches_unregistered_param_source_and_exact_value_mismatch() -> None:
    doc = _minimal_doc()
    doc["sources"].append(
        {
            "source_id": "src_2",
            "source_type": "regulatory_filing",
            "title": "Q3 10-Q",
            "publisher": "SEC",
            "published_date": "2026-10-30",
            "capture": {"captured_date": "2026-12-31", "snapshot_sha256": "c" * 64},
        }
    )
    # Claim points at p_g26 using src_2, which is NOT registered in p_g26.source_ids.
    doc["evidence_claims"][2]["source_id"] = "src_2"
    msgs = _claim_ref_messages(doc)
    assert any("claim source src_2 is not registered on parameter p_g26" in m for m in msgs)

    # Exact-value claim value/unit/period mismatch on reported_fact parameter.
    bad_val = _minimal_doc()
    bad_val["evidence_claims"][1]["extracted_value"] = 105.0
    bad_val["evidence_claims"][1]["unit"] = "CNY million"
    bad_val["evidence_claims"][1]["period"] = "FY2024"
    msgs_val = _claim_ref_messages(bad_val)
    assert any("claim value mismatch for parameter p_base" in m for m in msgs_val)
    assert any("claim unit mismatch for parameter p_base" in m for m in msgs_val)
    assert any("claim period mismatch for parameter p_base" in m for m in msgs_val)


def test_fix_rf_01_lint_catches_missing_exact_or_rationale_claim_and_unknown_source() -> None:
    bad = _minimal_doc()
    bad["evidence_claims"][1]["support_type"] = "rationale_support"
    bad["evidence_claims"][1].pop("extracted_value")
    msgs = _claim_ref_messages(bad)
    assert any("reported_fact p_base requires an exact-value claim" in m for m in msgs)

    bad_src = _minimal_doc()
    bad_src["evidence_claims"][2]["source_id"] = "src_missing"
    msgs_src = _claim_ref_messages(bad_src)
    assert any("unknown claim source_id: src_missing" in m for m in msgs_src)


def test_fix_rf_02_cli_json_readers_accept_utf8_bom(tmp_path: Path) -> None:
    bom_file = tmp_path / "bom_input.json"
    bom_file.write_bytes(b"\xef\xbb\xbf" + json.dumps(_minimal_doc()).encode("utf-8"))

    # lint_input.py must NOT fail with JSONDecodeError / Unexpected UTF-8 BOM.
    r_lint = subprocess.run(
        [sys.executable, "-B", str(SCRIPTS / "lint_input.py"), str(bom_file)],
        capture_output=True,
        text=True,
    )
    assert "Unexpected UTF-8 BOM" not in r_lint.stderr
    assert "JSONDecodeError" not in r_lint.stderr

    # revenue_forecast.py --validate-only must NOT fail with Unexpected UTF-8 BOM.
    r_rf = subprocess.run(
        [sys.executable, "-B", str(SCRIPTS / "revenue_forecast.py"), str(bom_file), "--validate-only"],
        capture_output=True,
        text=True,
    )
    assert "Unexpected UTF-8 BOM" not in r_rf.stderr
    assert "JSONDecodeError" not in r_rf.stderr

    # revenue_backtest.py create must NOT fail with Unexpected UTF-8 BOM.
    r_bt = subprocess.run(
        [
            sys.executable,
            "-B",
            str(SCRIPTS / "revenue_backtest.py"),
            "create",
            str(bom_file),
            "--version",
            "bom-test-v1",
            "--output",
            str(tmp_path / "snap.json"),
        ],
        capture_output=True,
        text=True,
    )
    assert "Unexpected UTF-8 BOM" not in r_bt.stderr
    assert "JSONDecodeError" not in r_bt.stderr

    # research_support_diagnostics.py must NOT fail with Unexpected UTF-8 BOM.
    r_diag = subprocess.run(
        [sys.executable, "-B", str(SCRIPTS / "research_support_diagnostics.py"), str(bom_file)],
        capture_output=True,
        text=True,
    )
    assert "Unexpected UTF-8 BOM" not in r_diag.stderr
    assert "JSONDecodeError" not in r_diag.stderr
