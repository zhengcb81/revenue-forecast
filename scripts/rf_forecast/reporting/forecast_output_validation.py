"""Validate one forecast artifact through its separate fact owners."""

from __future__ import annotations

from rf_forecast.contracts.constants import ENGINE_VERSION, RESEARCH_DIMENSIONS
from rf_forecast.contracts.evidence import ForecastInputError, require
from rf_forecast.reporting.forecast_output_confidence import validate_output_confidence
from rf_forecast.reporting.forecast_output_envelope import validate_output_envelope, validate_output_receipts
from rf_forecast.reporting.forecast_output_paths import validate_output_paths
from rf_forecast.reporting.forecast_output_research import validate_output_research
from rf_forecast.reporting.forecast_output_sensitivity import validate_output_sensitivity
from rf_forecast.reporting.revenue_publication import VerificationContext, expected_publication_gates
from rf_forecast.contracts.schema_compatibility import requires_bound_input_schema
from rf_forecast.reporting.trust_anchor import verify_input_binding
from typing import Any


def _validate_forecast_output(
    result: dict[str, Any], data: dict[str, Any] | None, *, draft: bool = False, legacy_draft: bool = False,
) -> None:
    if not draft:
        require(
            "draft_limitations" not in result,
            "draft_limitations are forbidden in formal forecast outputs",
        )
    data, hash_payload = validate_output_envelope(result, data)
    paths = validate_output_paths(result, data, draft=draft)
    coverage = validate_output_research(result, data, paths, draft=draft)
    validate_output_sensitivity(result, data, paths.parameter_index, draft=draft)
    validate_output_confidence(result, data, paths, coverage, draft=draft)
    validate_output_receipts(result, hash_payload, draft=draft, legacy_draft=legacy_draft)


def validate_published_forecast(
    result: dict[str, Any], data: dict[str, Any] | None
) -> VerificationContext:
    """Strong, formal-only entry point for published forecast output.

    Requires the original input document so every input-gated gate (sensitivity
    shock recomputation, completeness, driver-tree exclusion) is re-run from the
    model, not trusted from stored fields.  Returns the ``VerificationContext``
    that ``build_publication_receipt`` requires; a forged artifact cannot obtain
    one because the strong validation rejects it first (RED for F-01/F-02).
    """
    if data is None:
        raise TypeError(
            "validate_published_forecast requires the original input document"
        )
    # R1.1 (N-01): bind the validator to the input it actually re-runs — the
    # anchor must be the hash of this exact document, not a self-reported one.
    verify_input_binding(result, data)
    _validate_forecast_output(result, data)
    return VerificationContext(
        result["input_sha256"],
        expected_publication_gates(result),
        ENGINE_VERSION,
    )


def draft_publication_limitations(data: dict[str, Any]) -> list[str]:
    """Report publication evidence absent from the unchanged bound input."""
    presented = {row["dimension"] for row in data["research_coverage"]}
    notes = [
        f"Research coverage not provided: {dimension}"
        for dimension in RESEARCH_DIMENSIONS if dimension not in presented
    ]
    uncaptured = [source["source_id"] for source in data["sources"] if source.get("capture") is None]
    notes.extend(f"Source capture not provided: {source_id}" for source_id in uncaptured)
    unverified = set(uncaptured)
    notes.extend(
        f"Draft claim lacks original capture verification: {claim['claim_id']}"
        for claim in data["evidence_claims"] if claim["source_id"] in unverified
    )
    return notes or ["Draft mode requested"]


def validate_draft_forecast(result: dict[str, Any], data: dict[str, Any]) -> None:
    """Recompute a bounded draft without issuing formal verification authority."""
    verify_input_binding(result, data)
    observed = result.get("draft_limitations")
    expected = draft_publication_limitations(data)
    legacy = (observed == ["formal publication gates passed; draft mode requested"]
              and expected == ["Draft mode requested"])
    require(observed == expected or legacy, "draft limitations differ from the bound input")
    _validate_forecast_output(result, data, draft=True, legacy_draft=legacy)


def validate_legacy_output(result: dict[str, Any]) -> None:
    """Restricted legacy read-only entry point (schema <= current read-only).

    Runs the structural and output-only recomputation gates without the original
    input.  It never claims the input-gated gates (sensitivity shocks /
    completeness), so consumers must use ``validate_published_forecast`` for
    formal, invest-consumable artifacts.
    """
    if requires_bound_input_schema(result["schema_version"]):
        # R1.1 (N-01): a current-schema artifact carries no input at all —
        # there is nothing to bind, so it cannot be validated, only rejected.
        raise ForecastInputError(
            "current-schema artifact without a bound input cannot be validated"
        )
    _validate_forecast_output(result, None)


def validate_forecast_output(
    result: dict[str, Any], data: dict[str, Any] | None = None
) -> None:
    """Backward-compatible dispatcher.

    With the original input (or the self-contained ``input_document`` embedded
    by ``run_forecast``) the strong formal path runs; otherwise the restricted
    legacy read-only path runs.
    """
    if data is None:
        data = result.get("input_document")
    if data is not None:
        validate_published_forecast(result, data)
    else:
        validate_legacy_output(result)
