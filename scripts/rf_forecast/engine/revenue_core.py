"""Core validation and calculation primitives for revenue-only forecasts."""

from __future__ import annotations

import copy
from typing import Any

from rf_forecast.engine.model_registry import (
    MODEL_RATIO_DRIVERS as REGISTERED_MODEL_RATIO_DRIVERS,
    MODEL_SPECS as REGISTERED_MODEL_SPECS,
    ModelRegistryError,
    calculate_registered_model,
)
from rf_forecast.contracts.evidence import (
    Collector,
    ForecastInputError,
    MultiValidationError,
    build_host_receipt,  # noqa: F401  re-export for consumers
    canonical_sha256,
    collect_mode,
    finite_number,
    parse_iso_date,
    period_year,
    require,
    text_sha256,
    valid_source_url,
    project_draft_claims,
    validate_claim_ids,
    validate_source_capture,
)

from rf_forecast.engine.revenue_constraints import (
    RevenueConstraintError,
    apply_revenue_constraints,
    constraint_parameter_ids,
    validate_revenue_constraints,
)


from rf_forecast.contracts.constants import ENGINE_VERSION, SKILL_VERSION  # noqa: F401  re-export
from rf_forecast.contracts.workflow_receipt import build_workflow_compliance_receipt
from rf_forecast.engine.forecast.calc import (
    MODEL_DRIVER_DIMENSIONS,
    evaluate_derived_formula,
    parameter_values,
    resolve_driver_series,
    calculate_cagr,
    referenced_parameter_ids,
    parameter_driver_roles,
    collect_parameter_roles,
    base_forecast_parameter_ids,
    base_segment_parameter_ids,
)


from rf_forecast.contracts.document import (
    validate_top_level,
    validate_historical_revenue,
    validate_sources,
    validate_parameters,
    validate_evidence_claims,
    validate_scenario_probabilities,
    validate_historical_accuracy_records,
    validate_source_coverage,
    validate_base_reconciliation,
    validate_document,
)


from rf_forecast.contracts.constants import (
    ADJUSTMENT_CATEGORIES,
    DATED_CONTRIBUTION_SCHEMA_VERSION,
    FORECAST_SCHEMA_VERSION,
    GROWTH_DRIVER_COUNTEREVIDENCE_STATUSES,
    GROWTH_DRIVER_INFERENCE_DISTANCES,
    GROWTH_DRIVER_PERSISTENCE,
    GROWTH_DRIVER_TREE_STATUSES,
    MANAGEMENT_COMMUNICATION_CATEGORIES,
    MANAGEMENT_COMMUNICATION_STATUSES,
    MANAGEMENT_TARGET_COMPARISONS,
    MANAGEMENT_TARGET_MEASUREMENT_BASES,
    MANAGEMENT_TARGET_PERIMETERS,
    MANAGEMENT_TARGET_TREATMENTS,
    MECHANISM_ROLE_SCHEMA_VERSIONS,
    MONETARY_DIMENSIONS,
    OPT_IN_SCHEMA_VERSION,
    PARAMETER_DIMENSIONS,
    PARAMETER_KINDS,
    PERIOD_FLOW_SCHEMA_VERSIONS,
    PRESENTATIONS,
    PUBLICATION_RECEIPT_SCHEMA_VERSION,
    RECOGNITION_MODES,
    RECOGNITION_TIMING,
    RESEARCH_COVERAGE_STATUSES,
    RESEARCH_DIMENSIONS,
    SCENARIOS,
    SOURCE_RANKS,
    SUPPORTED_FORECAST_SCHEMA_VERSIONS,
    TIME_BASES,
    WORKFLOW_RECEIPT_SCHEMA_VERSION,  # noqa: F401  re-export
)


from rf_forecast.engine.research.drivers import (
    validate_growth_driver_tree,
    calculate_growth_driver_analysis,
)


from rf_forecast.engine.research.targets import (
    validate_management_target_coverage,
    add_management_target_analysis,
)


from rf_forecast.engine.research.coverage import (
    validate_research_coverage,
)


from rf_forecast.engine.analysis.sensitivity import (
    calculate_sensitivities,
    calculate_theme_analysis,
)


from rf_forecast.engine.analysis.confidence import (
    parameter_revenue_weights,
    calculate_confidence,
)


from rf_forecast.engine.forecast.segments import (
    calculate_model_path,
    calculate_segment_forecasts,
    validate_recognition_metadata,
    apply_revenue_recognition,
    resolve_adjustments,
    calculate_company_forecast,
    calculate_validated_revenue_paths,
    add_scenario_analysis,
)

MODEL_SPECS = REGISTERED_MODEL_SPECS
MODEL_RATIO_DRIVERS = REGISTERED_MODEL_RATIO_DRIVERS


def _history_evidence_gap_messages(validated: dict[str, Any]) -> list[str]:
    """RF-G09/G10: diagnostic text for history limits and source-horizon gaps.

    Structured audit findings, never hard rejects; no value is interpolated to
    cover a missing year or an expired coverage horizon.
    """
    coverage_gaps = list(validated.get("coverage_gaps") or [])
    historical_coverage = validated.get("historical_coverage") or {}
    messages = [
        f"source {gap['source_id']} covers only until {gap['covers_until']} "
        f"but parameter {gap['parameter_id']} requires FY{gap['forecast_year']}"
        for gap in coverage_gaps
    ]
    history_years = historical_coverage.get("historical_years") or []
    if historical_coverage.get("single_year_history"):
        messages.append(
            "historical evidence covers a single year ("
            f"FY{history_years[0] if history_years else 'unknown'}); "
            "period-over-period comparisons have no cross-period basis"
        )
    if historical_coverage.get("non_consecutive_historical_years"):
        messages.append(
            "historical observations are not consecutive ("
            + ", ".join(f"FY{year}" for year in history_years)
            + "); missing-year gaps carry no interpolated values"
        )
    return messages


def _project_history_evidence_keys(
    result: dict[str, Any], validated: dict[str, Any],
) -> None:
    """Project history-evidence findings onto the result when they apply.

    Keys appear only when the finding exists, so a complete-history control
    keeps its previous shape byte for byte.
    """
    coverage_gaps = validated.get("coverage_gaps") or []
    historical_coverage = validated.get("historical_coverage") or {}
    if coverage_gaps:
        result["coverage_gaps"] = list(coverage_gaps)
    if historical_coverage.get("single_year_history"):
        result["single_year_history"] = True
    if historical_coverage.get("non_consecutive_historical_years"):
        result["non_consecutive_historical_years"] = True


def build_forecast_draft(data: dict[str, Any], *, draft: bool = False) -> dict[str, Any]:
    """Compute the revenue forecast result without a publication receipt.

    The draft carries the execution receipt (what the runtime actually ran) but
    no ``publication_receipt`` and no ``result_sha256``. It is private and must
    never be handed to invest-* consumers. The caller owns publication.
    """
    data = copy.deepcopy(data)
    validated = validate_document(data, draft=draft)
    result = calculate_validated_revenue_paths(data, validated)
    result["schema_version"] = data["schema_version"]
    result["engine_version"] = ENGINE_VERSION
    result["research_coverage"] = {
        "dimensions": validated["research_coverage"]["records"],
        "counts": validated["research_coverage"]["counts"],
    }
    # RF-G13: unfilled dimensions and context-only parameters are published as
    # honest limitations so the output validator and confidence gate read the
    # same facts. A complete, fully modeled research keeps its exact payload.
    if validated["research_coverage"]["missing_dimensions"]:
        result["research_coverage"]["missing_dimensions"] = validated[
            "research_coverage"
        ]["missing_dimensions"]
    if validated["research_coverage"]["unmodeled_parameter_ids"]:
        result["research_coverage"]["unmodeled_parameter_ids"] = validated[
            "research_coverage"
        ]["unmodeled_parameter_ids"]
    result["management_target_coverage"] = add_management_target_analysis(
        validated, result
    )
    add_scenario_analysis(data, validated, result)
    result["growth_driver_analysis"] = calculate_growth_driver_analysis(
        validated, result
    )
    sensitivities = calculate_sensitivities(data, result, draft=draft)
    result["sensitivities"] = sensitivities
    result["theme_analysis"] = calculate_theme_analysis(data, validated, result)
    confidence_args = (data, validated, result, sensitivities)
    result["confidence"] = (calculate_confidence(*confidence_args, draft=True)
                            if draft else calculate_confidence(*confidence_args))
    result["forecast_version"] = data.get(
        "forecast_version", f"{data['as_of_date']}-v1"
    )
    result["data_gaps"] = list(
        dict.fromkeys(
            [
                *data.get("data_gaps", []),
                *_history_evidence_gap_messages(validated),
                *validated["research_coverage"]["gap_messages"],
                *validated["growth_driver_tree"]["gap_messages"],
                *validated["management_target_coverage"]["gap_messages"],
            ]
        )
    )
    _project_history_evidence_keys(result, validated)
    # R1.1 (N-01): anchor and embed the input only after every engine step has
    # run — normalization mutates ``data``, so hashing earlier would bind the
    # artifact to a state that no longer exists at validation time (and lets a
    # forged artifact carry an input_document that hashes to nothing).
    result["input_sha256"] = canonical_sha256(data)
    result["input_document"] = copy.deepcopy(data)
    result["disconfirming_indicators"] = list(data.get("disconfirming_indicators", []))
    result["parameter_trace"] = data["parameters"]
    result["sources"] = list(validated["source_index"].values())
    claims = list(validated["claim_index"].values())
    result["evidence_claims"] = project_draft_claims(claims, result["sources"]) if draft else claims
    result["historical_accuracy_records"] = copy.deepcopy(
        data.get("historical_accuracy_records", [])
    )
    result["workflow_compliance_receipt"] = build_workflow_compliance_receipt(
        result["input_sha256"],
        result["sources"],
        result["evidence_claims"],
        result["parameter_trace"],
        result["data_gaps"],
        draft=draft,
    )
    return result


__all__ = [
    'ADJUSTMENT_CATEGORIES',
    'Collector',
    'DATED_CONTRIBUTION_SCHEMA_VERSION',
    'FORECAST_SCHEMA_VERSION',
    'ForecastInputError',
    'GROWTH_DRIVER_COUNTEREVIDENCE_STATUSES',
    'GROWTH_DRIVER_INFERENCE_DISTANCES',
    'GROWTH_DRIVER_PERSISTENCE',
    'GROWTH_DRIVER_TREE_STATUSES',
    'MANAGEMENT_COMMUNICATION_CATEGORIES',
    'MANAGEMENT_COMMUNICATION_STATUSES',
    'MANAGEMENT_TARGET_COMPARISONS',
    'MANAGEMENT_TARGET_MEASUREMENT_BASES',
    'MANAGEMENT_TARGET_PERIMETERS',
    'MANAGEMENT_TARGET_TREATMENTS',
    'MECHANISM_ROLE_SCHEMA_VERSIONS',
    'MODEL_DRIVER_DIMENSIONS',
    'MONETARY_DIMENSIONS',
    'OPT_IN_SCHEMA_VERSION',
    'ModelRegistryError',
    'MultiValidationError',
    'PARAMETER_DIMENSIONS',
    'PARAMETER_KINDS',
    'PERIOD_FLOW_SCHEMA_VERSIONS',
    'PRESENTATIONS',
    'PUBLICATION_RECEIPT_SCHEMA_VERSION',
    'RECOGNITION_MODES',
    'RECOGNITION_TIMING',
    'RESEARCH_COVERAGE_STATUSES',
    'RESEARCH_DIMENSIONS',
    'RevenueConstraintError',
    'SCENARIOS',
    'SOURCE_RANKS',
    'SUPPORTED_FORECAST_SCHEMA_VERSIONS',
    'TIME_BASES',
    'apply_revenue_constraints',
    'apply_revenue_recognition',
    'base_forecast_parameter_ids',
    'base_segment_parameter_ids',
    'calculate_cagr',
    'calculate_company_forecast',
    'calculate_model_path',
    'calculate_registered_model',
    'calculate_segment_forecasts',
    'collect_mode',
    'collect_parameter_roles',
    'constraint_parameter_ids',
    'evaluate_derived_formula',
    'finite_number',
    'parameter_driver_roles',
    'parameter_revenue_weights',
    'parameter_values',
    'parse_iso_date',
    'period_year',
    'referenced_parameter_ids',
    'require',
    'resolve_adjustments',
    'resolve_driver_series',
    'text_sha256',
    'valid_source_url',
    'validate_base_reconciliation',
    'validate_claim_ids',
    'validate_evidence_claims',
    'validate_growth_driver_tree',
    'validate_historical_accuracy_records',
    'validate_historical_revenue',
    'validate_management_target_coverage',
    'validate_parameters',
    'validate_recognition_metadata',
    'validate_research_coverage',
    'validate_revenue_constraints',
    'validate_scenario_probabilities',
    'validate_source_capture',
    'validate_source_coverage',
    'validate_sources',
    'validate_top_level',
]
