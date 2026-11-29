"""Validate one forecast artifact through its separate fact owners."""

from __future__ import annotations

from rf_forecast.contracts.constants import ENGINE_VERSION
from rf_forecast.contracts.evidence import ForecastInputError
from rf_forecast.reporting.forecast_output_confidence import validate_output_confidence
from rf_forecast.reporting.forecast_output_envelope import validate_output_envelope, validate_output_receipts
from rf_forecast.reporting.forecast_output_paths import validate_output_paths
from rf_forecast.reporting.forecast_output_research import validate_output_research
from rf_forecast.reporting.forecast_output_sensitivity import validate_output_sensitivity
from rf_forecast.reporting.revenue_publication import VerificationContext, expected_publication_gates
from rf_forecast.contracts.schema_compatibility import requires_bound_input_schema
from rf_forecast.reporting.trust_anchor import verify_input_binding
from typing import Any


def _validate_forecast_output(result: dict[str, Any], data: dict[str, Any] | None) -> None:
    data, hash_payload = validate_output_envelope(result, data)
    paths = validate_output_paths(result, data)
    coverage = validate_output_research(result, data, paths)
    validate_output_sensitivity(result, data, paths.parameter_index)
    validate_output_confidence(result, data, paths, coverage)
    validate_output_receipts(result, hash_payload)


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
