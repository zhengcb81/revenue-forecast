"""Independently re-run and verify the published sensitivities."""

from __future__ import annotations

import math

from rf_forecast.engine.analysis.sensitivity import calculate_sensitivities
from rf_forecast.contracts.evidence import require
from rf_forecast.engine.forecast.calc import scenario_forecast_parameter_ids
from typing import Any, cast


def validate_output_sensitivity(
    result: dict[str, Any], data: dict[str, Any] | None,
    parameter_index: dict[str, Any], *, draft: bool = False,
) -> None:
    for sensitivity in result.get("sensitivities", []):
        baseline = float(sensitivity["baseline_terminal_revenue"])
        impact = max(
            abs(float(sensitivity["down_terminal_revenue"]) - baseline),
            abs(float(sensitivity["up_terminal_revenue"]) - baseline),
        )
        require(
            math.isclose(
                impact,
                float(sensitivity["max_absolute_terminal_impact"]),
                rel_tol=1e-9,
                abs_tol=1e-9,
            ),
            f"sensitivity impact mismatch: {sensitivity['name']}",
        )
        expected_relative = None if baseline == 0 else impact / baseline
        observed_relative = sensitivity["max_relative_terminal_impact"]
        require(
            (expected_relative is None and observed_relative is None)
            or math.isclose(
                float(cast("float", expected_relative)),
                float(observed_relative),
                rel_tol=1e-9,
                abs_tol=1e-9,
            ),
            f"sensitivity relative impact mismatch: {sensitivity['name']}",
        )
    # When input data is available, independently re-run each sensitivity shock
    # and verify the stored terminals match the model output.  This prevents
    # forged terminals from passing even after all hashes are recomputed.
    if data is not None and result.get("sensitivities"):
        expected_sensitivities = calculate_sensitivities(data, result, draft=draft)
        expected_by_param = {
            item["parameter_id"]: item for item in expected_sensitivities
        }
        for sensitivity in result["sensitivities"]:
            expected = expected_by_param.get(sensitivity["parameter_id"])
            require(expected is not None, f"unexpected sensitivity parameter: {sensitivity['parameter_id']}")
            expected = cast("dict[str, Any]", expected)
            for field in ("requested_values", "effective_values", "clamped", "dependency_recalculation"):
                require(sensitivity.get(field) == expected.get(field),
                        f"sensitivity {field} recomputation mismatch: {sensitivity['name']}")
            require(
                math.isclose(
                    float(sensitivity["down_terminal_revenue"]),
                    float(expected["down_terminal_revenue"]),
                    rel_tol=1e-9,
                    abs_tol=1e-9,
                ),
                f"sensitivity down terminal recomputation mismatch: {sensitivity['name']}",
            )
            require(
                math.isclose(
                    float(sensitivity["up_terminal_revenue"]),
                    float(expected["up_terminal_revenue"]),
                    rel_tol=1e-9,
                    abs_tol=1e-9,
                ),
                f"sensitivity up terminal recomputation mismatch: {sensitivity['name']}",
            )
    # Sensitivity completeness gate (opt-in via data["require_sensitivity_completeness"]):
    # every base-scenario assumption/stress parameter that drives revenue must be
    # either sensitivity-tested or carry a structured exclusion.  Host approval
    # of exclusions is a Phase 8 trust boundary; here we enforce completeness and
    # the exclusion structure (reason + rationale).
    if data is not None and data.get("require_sensitivity_completeness"):
        param_kinds = {p["parameter_id"]: p["kind"] for p in result["parameter_trace"]}
        eligible = {
            pid
            for pid in scenario_forecast_parameter_ids(data, "base", parameter_index)
            if param_kinds.get(pid) in {"analyst_assumption", "scenario_stress"}
        }
        tested = {s["parameter_id"] for s in result.get("sensitivities", [])}
        excluded_ids: set[str] = set()
        for exclusion in data.get("sensitivity_exclusions", []):
            require(
                isinstance(exclusion, dict),
                "sensitivity_exclusions entry must be an object",
            )
            ex_param = exclusion.get("parameter_id")
            require(
                isinstance(ex_param, str) and ex_param.strip(),
                "sensitivity_exclusion parameter_id is required",
            )
            require(
                ex_param not in excluded_ids,
                f"duplicate sensitivity exclusion: {ex_param}",
            )
            excluded_ids.add(ex_param)
            require(
                isinstance(exclusion.get("reason"), str)
                and exclusion["reason"].strip(),
                f"sensitivity exclusion reason is required: {ex_param}",
            )
            require(
                isinstance(exclusion.get("rationale"), str)
                and exclusion["rationale"].strip(),
                f"sensitivity exclusion rationale is required: {ex_param}",
            )
        uncovered = eligible - tested - excluded_ids
        require(
            not uncovered,
            f"sensitivity completeness required: untested parameter(s) without exclusion: {sorted(uncovered)}",
        )
