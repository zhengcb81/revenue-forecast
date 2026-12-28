"""Reconstruct scenario and segment revenue paths from the published facts."""

from __future__ import annotations

import math

from rf_forecast.contracts.annual_consumption import validate_annual_consumption
from rf_forecast.contracts.constants import ENGINE_VERSION, SCENARIOS
from rf_forecast.contracts.evidence import (
    project_draft_claims,
    ForecastInputError,
    parse_iso_date,
    period_year,
    require,
    scenario_ordered,
    validate_source_capture,
)
from dataclasses import dataclass
from rf_forecast.engine.forecast.calc import calculate_cagr, opening_base_bridge
from rf_forecast.engine.forecast.segments import calculate_model_path
from rf_forecast.engine.revenue_constraints import RevenueConstraintError, apply_revenue_constraints
from rf_forecast.contracts.schema_compatibility import requires_bound_input_schema
from typing import Any, cast


@dataclass(frozen=True)
class ValidatedPaths:
    base: float
    consolidated: dict[str, Any]
    parameter_index: dict[str, Any]
    segment_index: dict[str, Any]


def effective_revenue_path(segment: dict[str, Any], scenario: str) -> dict[str, Any]:
    output = segment["scenarios"][scenario]
    return output.get("effective_revenue", output["recognized_revenue"])


def _recompute_consolidated_paths(
    consolidated: Any, years: Any, segment_index: Any, base: Any,
    effective_revenue_path: Any,
) -> None:
    """Recompute consolidated annual/CAGR/bridge paths per scenario (FC-1204-b)."""
    for scenario in SCENARIOS:
        forecast = consolidated[scenario]
        annual = forecast["annual_revenue"]
        require(list(annual) == years, f"annual revenue years mismatch in {scenario}")
        values = [float(annual[year]) for year in years]
        require(
            math.isclose(
                float(forecast["terminal_revenue"]),
                values[-1],
                rel_tol=1e-9,
                abs_tol=1e-9,
            ),
            f"terminal revenue mismatch in {scenario}",
        )
        expected_cagr = calculate_cagr(base, values[-1], len(years))
        require(
            (expected_cagr is None and forecast["cagr"] is None)
            or math.isclose(
                float(forecast["cagr"]),
                float(cast("float", expected_cagr)),
                rel_tol=1e-9,
                abs_tol=1e-9,
            ),
            f"CAGR mismatch in {scenario}",
        )
        for year in years:
            previous = (
                base
                if year == years[0]
                else float(annual[years[years.index(year) - 1]])
            )
            expected_growth = (
                None if previous == 0 else float(annual[year]) / previous - 1
            )
            observed_growth = forecast["annual_growth"][year]
            require(
                (expected_growth is None and observed_growth is None)
                or math.isclose(
                    float(observed_growth),
                    float(cast("float", expected_growth)),
                    rel_tol=1e-9,
                    abs_tol=1e-9,
                ),
                f"annual growth mismatch in {scenario}/{year}",
            )
            segment_sum = sum(
                float(segment["annual_revenue"][year])
                for segment in forecast["segment_bridge"]
            )
            adjustment_sum = sum(
                float(adjustment["annual_adjustment"][year])
                for adjustment in forecast["adjustment_bridge"]
            )
            require(
                math.isclose(
                    segment_sum + adjustment_sum,
                    float(annual[year]),
                    rel_tol=1e-9,
                    abs_tol=1e-9,
                ),
                f"company bridge mismatch in {scenario}/{year}",
            )
            for bridge in forecast["segment_bridge"]:
                require(
                    math.isclose(
                        float(bridge["annual_revenue"][year]),
                        float(
                            effective_revenue_path(segment_index[bridge["name"]], scenario)[
                                year
                            ]
                        ),
                        rel_tol=1e-9,
                        abs_tol=1e-9,
                    ),
                    f"segment bridge cross-check mismatch in {scenario}/{bridge['name']}/{year}",
                )
        contribution = forecast["incremental_contribution"]
        require(
            math.isclose(
                float(contribution["total"]),
                float(forecast["incremental_revenue"]),
                rel_tol=1e-9,
                abs_tol=1e-9,
            ),
            f"incremental contribution mismatch in {scenario}",
        )


def _validate_segment_opening_bases(
    result: Any, parameter_index: Any, years: Any, data: Any = None  # noqa: ARG001
) -> None:
    """Bind opening identity, signed adjustments and tolerance to authored input.

    The strong path also recomputes the opening residual and each increment
    contribution. This residual explains the reported opening denominator; it
    is never an annual revenue adjustment. Legacy reads retain their old gate.
    """
    segments = result.get("segments")
    require(isinstance(segments, list) and segments, "segments must be a non-empty list")
    base_year = result.get("base_year")
    for position, segment in enumerate(segments):
        require(
            isinstance(segment, dict), f"segments[{position}] must be an object"
        )
        require(
            "base_revenue" in segment,
            f"segments[{position}].base_revenue is required",
        )
        observed = float(segment["base_revenue"])
        parameter_id = segment.get("base_revenue_parameter_id")
        if data is not None:
            authored = next((s for s in data["segments"] if s["name"] == segment.get("name")), None)
            require(authored is not None and parameter_id == authored["base_revenue_parameter_id"],
                    f"segment base revenue identity mismatch: {segment.get('name')}")
        if parameter_id is None:
            continue
        name = segment.get("name")
        parameter = parameter_index.get(parameter_id)
        require(
            isinstance(parameter, dict),
            "segment base revenue mismatch: "
            f"{name} references unknown base_revenue_parameter_id {parameter_id!r}",
        )
        require(
            parameter.get("dimension") == "revenue",
            "segment base revenue mismatch: "
            f"{parameter_id} must use the revenue dimension",
        )
        require(
            period_year(parameter.get("period"), f"{parameter_id}.period") == base_year,
            "segment base revenue mismatch: "
            f"{parameter_id} must be a FY{base_year} parameter",
        )
        require(
            math.isclose(
                float(parameter["value"]),
                observed,
                rel_tol=1e-9,
                abs_tol=1e-9,
            ),
            "segment base revenue mismatch: "
            f"{name} opening base {observed} does not match {parameter_id} "
            f"({parameter['value']})",
        )
    reported_base = float(result["base_revenue"])
    opening_total = sum(
        float(segment["base_revenue"])
        for segment in segments
        if isinstance(segment.get("base_revenue"), (int, float))
        and not isinstance(segment.get("base_revenue"), bool)
    )
    if data is not None:
        expected = opening_base_bridge(data, parameter_index)
        needed = (data.get("base_adjustment_parameter_ids")
                  or expected["reconciliation_tolerance"] != 1e-6
                  or expected["reconciliation_difference"] != 0)
        if needed or "opening_base_bridge" in result:
            require(result.get("opening_base_bridge") == expected,
                    "opening base bridge recomputation mismatch")
        opening_total += expected["base_adjustment_total"]
        tolerance = expected["reconciliation_tolerance"]
        for scenario in SCENARIOS:
            forecast = result["consolidated_forecast"][scenario]
            contribution = forecast["incremental_contribution"]
            expected_segments = [{"name": s["name"], "terminal_incremental_revenue":
                float(list(s["scenarios"][scenario].get("effective_revenue",
                           s["scenarios"][scenario]["recognized_revenue"]).values())[-1])
                - float(s["base_revenue"])} for s in segments]
            expected_adjustment = (float(list(forecast["adjustment_total"].values())[-1])
                                   - expected["base_adjustment_total"]
                                   + expected["reconciliation_difference"])
            require(contribution["segments"] == expected_segments
                    and math.isclose(float(contribution["adjustments"]), expected_adjustment,
                                     rel_tol=1e-9, abs_tol=1e-9)
                    and math.isclose(float(contribution["total"]),
                        sum(s["terminal_incremental_revenue"] for s in expected_segments) + expected_adjustment,
                        rel_tol=1e-9, abs_tol=1e-9),
                    f"opening base bridge incremental contribution mismatch: {scenario}")
    else:
        tolerance = float(result.get("reconciliation_tolerance", 1e-6))
    allowed = max(1.0, abs(reported_base)) * tolerance
    require(
        abs(opening_total - reported_base) <= allowed,
        "segment opening base does not reconcile: "
        f"segments={opening_total}, reported={reported_base}",
    )


def _validate_draft_source_trace(
    result: dict[str, Any], data: dict[str, Any] | None, *, draft: bool,
) -> None:
    """Bind the displayed source and effective claim projection to the original input."""
    if not draft or data is None:
        return
    presented = [
        {key: value for key, value in source.items() if key != "source_rank"}
        for source in result["sources"]
    ]
    submitted = [
        {key: value for key, value in source.items() if key != "source_rank"}
        for source in data["sources"]
    ]
    require(presented == submitted, "draft sources differ from the bound input")
    require(result["evidence_claims"] == project_draft_claims(data["evidence_claims"], submitted),
            "draft claims differ from the bound input")


def _validate_output_source_bindings(
    result: dict[str, Any], data: dict[str, Any] | None, *, draft: bool,
) -> None:
    _validate_draft_source_trace(result, data, draft=draft)
    sources = result["sources"]
    as_of = parse_iso_date(result["as_of_date"], "as_of_date")
    captures: dict[str, dict[str, Any] | None] = {}
    for source in sources:
        unbound = draft and source.get("capture") is None and source.get("url") is not None
        if not unbound:
            captures[source["source_id"]] = validate_source_capture(source, as_of)
        else:
            captures[source["source_id"]] = None
    for claim in result["evidence_claims"]:
        source_id = claim.get("source_id")
        capture = captures.get(source_id)
        if draft and source_id in captures and capture is None:
            continue
        require(
            isinstance(capture, dict) and "snapshot_sha256" in capture,
            f"claim source capture is missing: {claim.get('claim_id')}",
        )
        verified_capture = cast(dict[str, Any], capture)
        require(
            claim.get("capture_receipt_sha256") == verified_capture.get("receipt_sha256"),
            f"claim capture receipt mismatch: {claim.get('claim_id')}",
        )
        require(
            claim.get("content_sha256") == verified_capture["snapshot_sha256"],
            f"claim/source snapshot mismatch: {claim.get('claim_id')}",
        )


def validate_output_paths(
    result: dict[str, Any], data: dict[str, Any] | None, *, draft: bool = False,
) -> ValidatedPaths:
    years = list(map(str, result["forecast_years"]))
    base = float(result["base_revenue"])
    consolidated = result["consolidated_forecast"]
    parameter_index = {
        parameter["parameter_id"]: parameter for parameter in result["parameter_trace"]
    }
    if data is not None:
        validate_annual_consumption(data, parameter_index)
    segment_index = {segment["name"]: segment for segment in result["segments"]}
    require(
        len(segment_index) == len(result["segments"]),
        "forecast output contains duplicate segment names",
    )
    for segment in result["segments"]:
        for scenario in SCENARIOS:
            output = segment["scenarios"][scenario]
            recalculated = calculate_model_path(
                output["model"],
                float(segment["base_revenue"]),
                output["driver_parameter_ids"],
                parameter_index,
                list(map(int, result["forecast_years"])),
                scenario,
            )
            require(
                recalculated["annual_revenue"] == output["modeled_activity"],
                f"segment modeled activity mismatch: {segment['name']}/{scenario}",
            )
            modeled = list(output["modeled_activity"].values())
            recognition = segment["recognition"]
            if recognition["timing"] == "over_time":
                if recognition.get("progress_parameter_ids") is not None:
                    require(
                        isinstance(output.get("progress_values"), dict),
                        f"segment progress values missing: {segment['name']}/{scenario}",
                    )
                    progress = list(output["progress_values"].values())
                    expected_recognized = [
                        value * factor for value, factor in zip(modeled, progress)
                    ]
                else:
                    require(
                        output.get("progress_values") is None,
                        f"segment progress values unexpected without progress_parameter_ids: {segment['name']}/{scenario}",
                    )
                    expected_recognized = modeled
            elif recognition["mode"] == "lagged_activity":
                lag = recognition["lag_years"]
                expected_recognized = list(output["carry_in_revenue"]) + modeled[:-lag]
            else:
                expected_recognized = modeled
            observed_recognized = list(output["recognized_revenue"].values())
            require(
                all(
                    math.isclose(left, right, rel_tol=1e-9, abs_tol=1e-9)
                    for left, right in zip(expected_recognized, observed_recognized)
                ),
                f"segment recognized revenue mismatch: {segment['name']}/{scenario}",
            )
        for year in years:
            require(
                scenario_ordered(segment["scenarios"]["low"]["recognized_revenue"][year],
                                 segment["scenarios"]["base"]["recognized_revenue"][year],
                                 segment["scenarios"]["high"]["recognized_revenue"][year]),
                f"segment scenario ordering mismatch: {segment['name']}/{year}",
            )

    # Opening presentation and incremental denominators must use the same
    # authored foundation as the forecast calculation.
    _validate_segment_opening_bases(result, parameter_index, years, data)

    current_constraint_contract = requires_bound_input_schema(result["schema_version"]) or (
        result["schema_version"],
        result["engine_version"],
    ) in {
        ("3.2", "3.3.0"),
        ("3.3", "3.4.0"),
        ("3.5", ENGINE_VERSION),
    }
    if current_constraint_contract:
        require(
            isinstance(result.get("revenue_constraints"), list),
            "forecast output missing revenue_constraints",
        )
        require(
            isinstance(result.get("constraint_audit"), list),
            "forecast output missing constraint_audit",
        )
        try:
            expected_segments, expected_audit = apply_revenue_constraints(
                result["segments"],
                result["revenue_constraints"],
                parameter_index,
                list(map(int, result["forecast_years"])),
            )
        except RevenueConstraintError as exc:
            raise ForecastInputError(str(exc)) from exc
        require(
            expected_audit == result["constraint_audit"],
            "constraint audit recomputation mismatch",
        )
        expected_index = {segment["name"]: segment for segment in expected_segments}
        for segment in result["segments"]:
            for scenario in SCENARIOS:
                require(
                    segment["scenarios"][scenario].get("effective_revenue")
                    == expected_index[segment["name"]]["scenarios"][scenario][
                        "effective_revenue"
                    ],
                    f"segment effective revenue mismatch: {segment['name']}/{scenario}",
                )
    else:
        require(
            not result.get("revenue_constraints"),
            "legacy forecast cannot contain revenue_constraints",
        )

    for segment in result["segments"]:
        for year in years:
            require(
                scenario_ordered(effective_revenue_path(segment, "low")[year],
                                 effective_revenue_path(segment, "base")[year],
                                 effective_revenue_path(segment, "high")[year]),
                f"segment effective scenario ordering mismatch: {segment['name']}/{year}",
            )
    require(
        set(consolidated) == set(SCENARIOS),
        "consolidated_forecast must contain low/base/high",
    )
    _recompute_consolidated_paths(consolidated, years, segment_index, base, effective_revenue_path)
    for year in years:
        require(
            scenario_ordered(consolidated["low"]["annual_revenue"][year],
                             consolidated["base"]["annual_revenue"][year],
                             consolidated["high"]["annual_revenue"][year]),
            f"scenario ordering mismatch in output/{year}",
        )
    weighted = result.get("probability_weighted_forecast")
    probabilities = result.get("scenario_probabilities")
    require(
        (weighted is None) == (probabilities is None),
        "probability output is inconsistent",
    )
    if probabilities is not None:
        require(
            isinstance(probabilities, dict), "scenario_probabilities must be an object"
        )
        require(
            set(probabilities.keys()) == set(SCENARIOS),
            "scenario_probabilities must contain exactly low/base/high",
        )
        for scenario in SCENARIOS:
            prob_value = probabilities[scenario]
            require(
                isinstance(prob_value, (int, float))
                and not isinstance(prob_value, bool),
                f"scenario_probabilities.{scenario} must be a number",
            )
            require(
                math.isfinite(float(prob_value)),
                f"scenario_probabilities.{scenario} must be finite",
            )
            require(
                float(prob_value) >= 0,
                f"scenario_probabilities.{scenario} cannot be negative",
            )
        prob_sum = sum(float(probabilities[s]) for s in SCENARIOS)
        require(
            math.isclose(prob_sum, 1.0, rel_tol=1e-9, abs_tol=1e-9),
            f"scenario_probabilities must sum to 1, got {prob_sum}",
        )
    if weighted is not None:
        for year in years:
            expected = sum(
                float(cast("dict[str, float]", probabilities)[scenario])
                * consolidated[scenario]["annual_revenue"][year]
                for scenario in SCENARIOS
            )
            require(
                math.isclose(
                    expected,
                    float(weighted["annual_revenue"][year]),
                    rel_tol=1e-9,
                    abs_tol=1e-9,
                ),
                f"probability-weighted revenue mismatch in {year}",
            )
        terminal = float(weighted["annual_revenue"][years[-1]])
        require(
            math.isclose(
                terminal,
                float(weighted["terminal_revenue"]),
                rel_tol=1e-9,
                abs_tol=1e-9,
            ),
            "probability-weighted terminal mismatch",
        )
        expected_cagr = calculate_cagr(base, terminal, len(years))
        require(
            (
                expected_cagr is None
                and weighted["expected_terminal_implied_cagr"] is None
            )
            or math.isclose(
                float(cast("float", expected_cagr)),
                float(weighted["expected_terminal_implied_cagr"]),
                rel_tol=1e-9,
                abs_tol=1e-9,
            ),
            "probability-weighted CAGR mismatch",
        )
        require(
            math.isclose(
                terminal - base,
                float(weighted["incremental_revenue"]),
                rel_tol=1e-9,
                abs_tol=1e-9,
            ),
            "probability-weighted increment mismatch",
        )
    require(
        isinstance(result["sources"], list) and result["sources"],
        "forecast output requires sources",
    )
    require(
        isinstance(result["parameter_trace"], list) and result["parameter_trace"],
        "forecast output requires parameter trace",
    )
    require(
        isinstance(result["evidence_claims"], list) and result["evidence_claims"],
        "forecast output requires evidence claims",
    )
    if requires_bound_input_schema(result["schema_version"]):
        _validate_output_source_bindings(result, data, draft=draft)
    return ValidatedPaths(base, consolidated, parameter_index, segment_index)
