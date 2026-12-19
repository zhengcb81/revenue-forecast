"""Compute, validate and publish a revenue-only forecast through owner ports."""
from __future__ import annotations

from typing import Any

from rf_forecast.contracts.evidence import canonical_sha256
from rf_forecast.reporting.publication_registry import register_publication
from rf_forecast.reporting.revenue_attestation import request_publication_attestation
from rf_forecast.engine.revenue_core import build_forecast_draft
from rf_forecast.reporting.revenue_publication import (
    build_draft_receipt,
    build_publication_receipt,
    validate_publication_receipt,
)
from rf_forecast.reporting.forecast_output_validation import (
    draft_publication_limitations, validate_draft_forecast, validate_published_forecast,
)


def run_forecast(
    data: dict[str, Any],
    *,
    mode: str = "formal",
    include_publication_receipt: bool = True,
    include_workflow_receipt: bool = True,
) -> dict[str, Any]:
    """Run the complete revenue forecast and return the published result.

    The result is computed as a private draft and only published after passing
    the self-contained output validator; any validation failure raises before a
    caller ever sees a published result.

    *mode* may be ``"formal"`` (default — all hard gates must pass) or
    ``"draft"`` (unresolved data gaps are recorded as structured limitations
    and the result is marked draft).

    Publication receipts, workflow compliance receipts, and Ed25519 host
    attestation are optional and non-blocking: ``input_sha256`` and
    ``result_sha256`` always bind the exact input and result payload.
    """

    if mode not in {"formal", "draft"}:
        raise ValueError("mode must be 'formal' or 'draft'")
    result = build_forecast_draft(data, draft=mode == "draft")
    if not include_workflow_receipt:
        result.pop("workflow_compliance_receipt", None)
    bound_input = result["input_document"]
    if mode == "draft":
        result["draft_limitations"] = draft_publication_limitations(bound_input)
        validate_draft_forecast(result, bound_input)
        if include_publication_receipt:
            result["publication_receipt"] = build_draft_receipt(result)
    else:
        context = validate_published_forecast(result, bound_input)
        if include_publication_receipt:
            attestation_record = request_publication_attestation(result)
            attestation_status = (
                "host_signed" if attestation_record is not None else "unattested"
            )
            result["publication_receipt"] = build_publication_receipt(
                result,
                context,
                attestation_status=attestation_status,
                publication_attestation=attestation_record,
            )
    result["result_sha256"] = canonical_sha256(result)
    if mode == "formal":
        validate_publication_receipt(result, require_current_engine=True)
        # A self-contained validated artifact is usable independently of the
        # rebuildable discovery index. Its owner returns a diagnostic on I/O
        # failure; no history-wide permission or signing requirement is added.
        register_publication(result)
    return result


def validate_formal_candidate(data: dict[str, Any]) -> None:
    """Check formal evidence and computations without publishing anything."""
    result = build_forecast_draft(data)
    validate_published_forecast(result, result["input_document"])
