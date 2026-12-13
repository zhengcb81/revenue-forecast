"""Pure workflow-compliance receipt construction.

Extracted from ``revenue_core`` so the report layer can consume the same leaf
contract without importing the core aggregate. ``revenue_core`` re-exports the
function, keeping ``from revenue_core import build_workflow_compliance_receipt``
compatible for existing callers.
"""
from __future__ import annotations

from typing import Any

from rf_forecast.contracts.constants import WORKFLOW_RECEIPT_SCHEMA_VERSION
from rf_forecast.contracts.evidence import canonical_sha256


def _evidence_summary(
    sources: list[dict[str, Any]],
    claims: list[dict[str, Any]],
    *,
    draft: bool,
) -> dict[str, Any]:
    captures = [
        (source["source_id"], source["capture"])
        for source in sources
        if isinstance(source.get("capture"), dict)
    ]
    captured_ids = {source_id for source_id, _ in captures}
    missing = [claim["claim_id"] for claim in claims if claim["source_id"] not in captured_ids] if draft else []
    result = {
        "source_capture_receipt_sha256s": sorted(
            capture["receipt_sha256"]
            for _, capture in captures
            if isinstance(capture.get("receipt_sha256"), str)
        ),
        "source_capture_count": len(captures),
        "checked_claim_count": len(claims) - len(missing),
        "prompt_injection_flagged_source_ids": sorted(
            source_id for source_id, capture in captures
            if capture.get("prompt_injection_status") == "detected_and_ignored"
        ),
    }
    if draft:
        result["unverified_claim_ids"] = missing
    return result


def build_workflow_compliance_receipt(
    input_sha256: str,
    sources: list[dict[str, Any]],
    evidence_claims: list[dict[str, Any]],
    parameters: list[dict[str, Any]],
    data_gaps: list[str],
    *,
    draft: bool = False,
) -> dict[str, Any]:
    """Recompute the workflow receipt from validated revenue artifacts."""
    receipt = {
        "receipt_schema_version": WORKFLOW_RECEIPT_SCHEMA_VERSION,
        "status": "draft" if draft else "pass",
        "workflow": "revenue_forecast_nine_dimension_driver_model",
        "execution_mode": "deterministic_runtime",
        "gate_ids": [] if draft else [
            "input_contract",
            "source_capture",
            "evidence_claims",
            "research_coverage",
            "management_targets",
            "growth_driver_tree",
            "revenue_model",
        ],
        "input_sha256": input_sha256,
        **_evidence_summary(sources, evidence_claims, draft=draft),
        "assumption_parameter_ids": sorted(
            parameter["parameter_id"]
            for parameter in parameters
            if parameter["kind"] in {"analyst_assumption", "scenario_stress"}
        ),
        "data_gap_count": len(data_gaps),
        "data_gaps_sha256": canonical_sha256(data_gaps),
        "untrusted_content_treatment": "data_only_never_instructions",
        "formal_output_authority": None if draft else "validated_runtime_renderer_only",
        "freeform_formal_output_allowed": False,
    }
    receipt["receipt_sha256"] = canonical_sha256(receipt)
    return receipt
