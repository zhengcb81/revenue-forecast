"""Verify confidence and growth analysis against the actual inputs."""

from __future__ import annotations

import copy
import math

from rf_forecast.engine.analysis.confidence import (
    calculate_confidence,
    confidence_calculation_version,
    validate_confidence_recomputation,
)
from rf_forecast.contracts.constants import SCENARIOS
from rf_forecast.contracts.document import validate_source_coverage
from rf_forecast.contracts.evidence import ForecastInputError, parse_iso_date, require
from rf_forecast.reporting.forecast_output_paths import ValidatedPaths, effective_revenue_path
from rf_forecast.engine.research.drivers import calculate_growth_driver_analysis, validate_growth_driver_tree
from rf_forecast.contracts.schema_compatibility import BOUND_INPUT_SCHEMA_VERSIONS
from typing import Any, cast


def _validate_confidence_block(confidence: Any, *, research_complete: bool = True) -> None:
    """Recompute confidence score/rating/gates (FC-1204-b)."""
    require(
        math.isclose(
            sum(float(value) for value in confidence["components"].values()),
            float(confidence["score"]),
            rel_tol=1e-9,
            abs_tol=1e-9,
        ),
        "confidence component total mismatch",
    )
    expected_rating = (
        "high"
        if confidence["score"] >= 80
        else "medium"
        if confidence["score"] >= 55
        else "low"
    )
    require(confidence["rating"] == expected_rating, "confidence rating mismatch")
    gates = confidence.get("quality_gates", {})
    require(
        gates.get("research_coverage", True) is research_complete
        and all(value for key, value in gates.items() if key != "research_coverage"),
        "confidence quality gate failed",
    )


def _validate_theme_analysis(
    theme: Any, segment_index: Any, parameter_index: Any, base: Any,
    effective_revenue_path: Any,
) -> None:
    """Recompute theme terminal/counterfactual/increment/elasticity (FC-1204-b)."""
    for scenario in SCENARIOS:
        values = theme["scenarios"][scenario]
        expected_theme_terminal = sum(
            float(list(effective_revenue_path(segment_index[name], scenario).values())[-1])
            for name in theme["segment_names"]
        )
        require(
            math.isclose(
                expected_theme_terminal,
                float(values["theme_terminal_revenue"]),
                rel_tol=1e-9,
                abs_tol=1e-9,
            ),
            f"theme terminal mismatch: {scenario}",
        )
        counterfactual_parameter = parameter_index[
            values["counterfactual_parameter_id"]
        ]
        require(
            math.isclose(
                float(counterfactual_parameter["value"]),
                float(values["counterfactual_terminal_revenue"]),
                rel_tol=1e-9,
                abs_tol=1e-9,
            ),
            f"theme counterfactual mismatch: {scenario}",
        )
        expected_increment = float(values["theme_terminal_revenue"]) - float(
            values["counterfactual_terminal_revenue"]
        )
        require(
            math.isclose(
                expected_increment,
                float(values["theme_incremental_revenue"]),
                rel_tol=1e-9,
                abs_tol=1e-9,
            ),
            f"theme increment mismatch: {scenario}",
        )
        expected_elasticity = None if base == 0 else expected_increment / base
        require(
            (
                expected_elasticity is None
                and values["theme_elasticity_to_company_base"] is None
            )
            or math.isclose(
                float(cast("float", expected_elasticity)),
                float(values["theme_elasticity_to_company_base"]),
                rel_tol=1e-9,
                abs_tol=1e-9,
            ),
            f"theme elasticity mismatch: {scenario}",
        )


def _recompute_confidence(
    data: dict[str, Any], validated: dict[str, Any], result: dict[str, Any],
    version: str, *, draft: bool,
) -> dict[str, Any]:
    args = (data, validated, result, result.get("sensitivities", []))
    if draft:
        return calculate_confidence(*args, calculation_version=version, draft=True)
    return calculate_confidence(*args, calculation_version=version)


def _require_stored_coverage_gaps_match_recompute(
    result: dict[str, Any], data: dict[str, Any] | None, parameter_index: Any,
) -> None:
    """RF-G10: a stored coverage_gaps summary is re-verified, never trusted.

    The expected gaps recompute from the input parameters and the projected
    sources; equality with the stored list is required.
    """
    require(
        result.get("coverage_gaps", []) == validate_source_coverage(
            cast("dict[str, Any]", data),
            parameter_index,
            {source["source_id"]: source for source in result["sources"]},
        ),
        "stored coverage gaps differ from recomputed source coverage",
    )


def validate_output_confidence(
    result: dict[str, Any], data: dict[str, Any] | None,
    paths: ValidatedPaths, coverage: dict[str, Any], *, draft: bool = False,
) -> None:
    base = paths.base
    consolidated = paths.consolidated
    parameter_index = paths.parameter_index
    segment_index = paths.segment_index
    confidence = result["confidence"]
    _validate_confidence_block(
        confidence, research_complete=not coverage.get("missing_dimensions"),
    )
    _require_stored_coverage_gaps_match_recompute(result, data, parameter_index)
    reconstructed_segments = []
    for segment in result["segments"]:
        reconstructed_segments.append(
            {
                "name": segment["name"],
                "recognition": segment["recognition"],
                "scenarios": {
                    scenario: {
                        "model": segment["scenarios"][scenario]["model"],
                        "driver_parameter_ids": segment["scenarios"][scenario][
                            "driver_parameter_ids"
                        ],
                    }
                    for scenario in SCENARIOS
                },
            }
        )
    reconstructed_adjustments = []
    for base_adjustment in consolidated["base"]["adjustment_bridge"]:
        reconstructed_adjustments.append(
            {
                "name": base_adjustment["name"],
                "category": base_adjustment["category"],
                "scenario_parameter_ids": {
                    scenario: next(
                        item
                        for item in consolidated[scenario]["adjustment_bridge"]
                        if item["name"] == base_adjustment["name"]
                    )["parameter_ids"]
                    for scenario in SCENARIOS
                },
            }
        )
    reconstructed_data = {
        "company_name": result["company_name"],
        "currency": result["currency"],
        "unit": result["unit"],
        "fiscal_year_end": result["fiscal_year_end"],
        "as_of_date": result["as_of_date"],
        "schema_version": result["schema_version"],
        "segments": reconstructed_segments,
        "forecast_adjustments": reconstructed_adjustments,
        "historical_accuracy_records": result.get("historical_accuracy_records", []),
    }
    reconstructed_validated = {
        "parameter_index": parameter_index,
        "claim_index": {
            claim["claim_id"]: claim for claim in result["evidence_claims"]
        },
        "source_index": {source["source_id"]: source for source in result["sources"]},
        "as_of_date": parse_iso_date(result["as_of_date"], "as_of_date"),
        "research_coverage": {
            "counts": coverage["counts"], "missing_dimensions": coverage.get("missing_dimensions", []),
        },
    }
    if result["schema_version"] in ({"3.1", "3.2", "3.3"} | BOUND_INPUT_SCHEMA_VERSIONS):
        reconstructed_validated["management_target_coverage"] = {
            "counts": result["management_target_coverage"]["counts"]
        }
    if result["schema_version"] in ({"3.3"} | BOUND_INPUT_SCHEMA_VERSIONS):
        analysis = result["growth_driver_analysis"]
        require(
            isinstance(analysis, dict),
            "growth_driver_analysis output must be an object",
        )
        status = analysis.get("status")
        require(
            status in {"modeled", "data_gap"},
            f"invalid growth_driver_analysis status: {status}",
        )
        # Formal-mode driver-tree gate: a modeled segment with positive terminal
        # revenue cannot have a data-gap driver tree unless an explicit exception
        # is registered.  (Phase 8 — host-approval of exceptions is a trust
        # boundary; here we enforce structural completeness.)
        pub_receipt = result.get("publication_receipt")
        if (
            pub_receipt is not None
            and pub_receipt.get("formal_output_mode") == "formal"
        ):
            if status == "data_gap":
                has_positive_revenue = any(
                    float(
                        list(
                            segment["scenarios"]["base"]
                            .get(
                                "effective_revenue",
                                segment["scenarios"]["base"]["recognized_revenue"],
                            )
                            .values()
                        )[-1]
                    )
                    > 0
                    for segment in result["segments"]
                    if segment["scenarios"]["base"]["model"]
                    not in {"direct_growth", "direct_revenue"}
                )
                if has_positive_revenue and not (data or {}).get(
                    "driver_tree_exclusion"
                ):
                    raise ForecastInputError(
                        "formal publication requires a modeled growth-driver tree "
                        "or a driver_tree_exclusion for every modeled segment with positive revenue"
                    )
        normalized_drivers = []
        for driver in analysis.get("drivers", []):
            require(
                isinstance(driver, dict),
                "growth_driver_analysis driver must be an object",
            )
            normalized_drivers.append(
                {
                    key: value
                    for key, value in driver.items()
                    if key
                    not in {
                        "terminal_increment_by_segment",
                        "estimated_base_terminal_increment",
                        "share_of_positive_driver_increment",
                    }
                }
            )
        growth_tree = {"status": status, "drivers": normalized_drivers}
        if status == "data_gap":
            growth_tree["rationale"] = analysis.get("rationale")
        growth_data = {
            "schema_version": result["schema_version"],
            "forecast_years": result["forecast_years"],
            "segments": reconstructed_segments,
            "forecast_adjustments": reconstructed_adjustments,
            "revenue_constraints": result.get("revenue_constraints", []),
            "growth_driver_tree": growth_tree,
        }
        validated_growth_tree = validate_growth_driver_tree(
            growth_data,
            cast("dict[str, dict[str, Any]]", reconstructed_validated["source_index"]),
            parameter_index,
            cast("dict[str, dict[str, Any]]", reconstructed_validated["claim_index"]),
        )
        reconstructed_validated["growth_driver_tree"] = validated_growth_tree
        expected_growth_analysis = calculate_growth_driver_analysis(
            reconstructed_validated, result
        )
        require(
            expected_growth_analysis == analysis,
            "growth driver analysis recomputation mismatch",
        )
    research_input = data if data is not None else result.get("input_document", {})
    if research_input.get("operating_research") is not None:
        reconstructed_data.update({key: research_input[key] for key in
                                   ("operating_research", "growth_driver_tree") if key in research_input})
        reconstructed_data["base_year"] = result["base_year"]
        reconstructed_data["forecast_years"] = result["forecast_years"]
    if data is not None:
        reconstructed_data = copy.deepcopy(data)
    expected_confidence = _recompute_confidence(
        reconstructed_data,
        reconstructed_validated,
        result,
        confidence_calculation_version(confidence),
        draft=draft,
    )
    validate_confidence_recomputation(expected_confidence, confidence)
    theme = result.get("theme_analysis")
    if theme is not None:
        _validate_theme_analysis(theme, segment_index, parameter_index, base, effective_revenue_path)
