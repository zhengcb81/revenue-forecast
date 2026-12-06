"""Verify coverage and source-linked management target claims."""

from __future__ import annotations

import math

from rf_forecast.contracts.constants import (
    MANAGEMENT_COMMUNICATION_CATEGORIES,
    MANAGEMENT_COMMUNICATION_STATUSES,
    MANAGEMENT_TARGET_MEASUREMENT_BASES,
    MANAGEMENT_TARGET_TREATMENTS,
    RESEARCH_COVERAGE_STATUSES,
    RESEARCH_DIMENSIONS,
)
from rf_forecast.contracts.evidence import parse_iso_date, require
from rf_forecast.reporting.forecast_output_paths import ValidatedPaths, effective_revenue_path
from rf_forecast.engine.research.coverage import validate_research_coverage
from rf_forecast.engine.research.target_comparison import (
    LEGACY_COMPARISON_ROW_KEYS,
    LEGACY_COMPARISON_ROW_KEYS_31,
    compare_target_measurement,
    is_typed_target,
)
from rf_forecast.engine.research.targets import (
    add_management_target_analysis,
    management_ledger_content,
    validate_management_target_coverage,
)
from rf_forecast.contracts.schema_compatibility import BOUND_INPUT_SCHEMA_VERSIONS
from typing import Any, cast


def _require_target_decision_identity(actual: dict, expected: dict, target_id: str) -> None:
    """Keep JSON boolean decisions and typed unknown/null distinct from numbers.

    Python dictionary equality treats 0/1 as False/True. Compare the owner's
    bool/None singleton directly after row/scenario shape checks instead.
    """
    for scenario, row in actual.items():
        require(
            row["meets_target"] is expected[scenario]["meets_target"],
            f"management target meets_target mismatch: {target_id}/{scenario}",
        )


def _model_view_without_comparison_rows(result: dict) -> dict:
    """A view of ``result`` with every published comparison row removed.

    Report validation recomputes each management-target decision by handing
    the comparison owner the model it just verified. An implementation that
    answered with the artifact's own rows — the shape three successive
    adversarial reviews used to make the check tautological — can no longer do
    so: both arguments are stripped of the published verdicts, so the only way
    to produce them is to recompute from the revenue paths.

    Everything the comparison actually reads (``consolidated_forecast``,
    ``segments``, ``parameter_trace``, ``schema_version``, ``currency``,
    ``unit``) is preserved untouched. The copy is shallow and small: one new
    coverage dict and one new target list.
    """
    coverage = result.get("management_target_coverage")
    targets = coverage.get("targets") if isinstance(coverage, dict) else None
    if not isinstance(targets, list) or not any(
        isinstance(item, dict) and "scenario_comparison" in item for item in targets
    ):
        return result
    stripped = [
        ({key: value for key, value in item.items() if key != "scenario_comparison"}
         if isinstance(item, dict) else item)
        for item in targets
    ]
    # Reaching here means coverage was a mapping: `targets` came from it.
    view = dict(result)
    view["management_target_coverage"] = dict(cast("dict[str, Any]", coverage), targets=stripped)
    return view


def _published_research_dimensions(
    coverage: dict[str, Any], data: dict[str, Any] | None,
    parameter_index: dict[str, Any], *, draft: bool,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Bind draft dimensions to submitted evidence or require the formal dimensions."""
    dimensions = coverage.get("dimensions")
    if draft and data is not None:
        sources = {source["source_id"]: source for source in data["sources"]}
        expected = validate_research_coverage(data, sources, parameter_index, allow_incomplete=True)
        require(dimensions == expected["records"], "draft research_coverage differs from submitted evidence")
        return expected["records"], expected["missing_dimensions"]
    require(
        isinstance(dimensions, list) and len(dimensions) >= len(RESEARCH_DIMENSIONS),
        "research_coverage output must contain at least nine dimensions",
    )
    published = cast(list[dict[str, Any]], dimensions)
    observed_dims = [record.get("dimension") for record in published]
    require(
        observed_dims[: len(RESEARCH_DIMENSIONS)] == list(RESEARCH_DIMENSIONS),
        "research_coverage core dimensions are missing or out of order",
    )
    # RF-G13: an unfilled dimension is published honestly, so the result keeps
    # the engine's own missing-dimension list instead of forcing an empty one.
    reported = coverage.get("missing_dimensions", [])
    require(isinstance(reported, list), "research_coverage missing_dimensions must be a list")
    return published, [dimension for dimension in reported if dimension in RESEARCH_DIMENSIONS]


def validate_output_research(
    result: dict[str, Any], data: dict[str, Any] | None, paths: ValidatedPaths, *, draft: bool = False,
) -> dict[str, Any]:
    parameter_index = paths.parameter_index
    segment_index = paths.segment_index
    coverage = result["research_coverage"]
    require(isinstance(coverage, dict), "research_coverage output must be an object")
    dimensions, missing_dimensions = _published_research_dimensions(coverage, data, parameter_index, draft=draft)
    parameter_ids = {
        parameter["parameter_id"] for parameter in result["parameter_trace"]
    }
    source_ids = {source["source_id"] for source in result["sources"]}
    recomputed_counts = {status: 0 for status in RESEARCH_COVERAGE_STATUSES}
    seen_dims: set[str] = set()
    for record in dimensions:
        dim_name = record.get("dimension")
        require(
            isinstance(dim_name, str) and dim_name.strip(),
            "research_coverage dimension must be a non-empty string",
        )
        require(dim_name not in seen_dims, f"duplicate research dimension: {dim_name}")
        seen_dims.add(cast(str, dim_name))
        status = record.get("status")
        require(
            status in RESEARCH_COVERAGE_STATUSES,
            f"invalid research coverage status: {status}",
        )
        recomputed_counts[cast("str", status)] += 1
        require(
            isinstance(record.get("conclusion"), str) and record["conclusion"].strip(),
            f"research coverage conclusion is required for {dim_name}",
        )
        require(
            isinstance(record.get("revenue_mechanism"), str)
            and record["revenue_mechanism"].strip(),
            f"research coverage revenue mechanism is required for {dim_name}",
        )
        require(
            set(record.get("parameter_ids", [])) <= parameter_ids,
            f"research coverage contains unknown parameter for {dim_name}",
        )
        require(
            set(record.get("source_ids", [])) <= source_ids,
            f"research coverage contains unknown source for {dim_name}",
        )
        if status == "data_gap":
            expected_gap = f"{dim_name}: {record['conclusion']}"
            require(
                expected_gap in result.get("data_gaps", []),
                f"research data gap missing from output: {dim_name}",
            )
    require(
        coverage.get("counts") == recomputed_counts, "research_coverage counts mismatch"
    )
    if result["schema_version"] in ({"3.1", "3.2", "3.3"} | BOUND_INPUT_SCHEMA_VERSIONS):
        target_coverage = result["management_target_coverage"]
        require(
            isinstance(target_coverage, dict),
            "management_target_coverage output must be an object",
        )
        communications = target_coverage.get("communications")
        targets = target_coverage.get("targets")
        counts = target_coverage.get("counts")
        require(
            isinstance(communications, list)
            and len(communications) == len(MANAGEMENT_COMMUNICATION_CATEGORIES),
            "management communication output is incomplete",
        )
        require(
            [record.get("category") for record in communications]
            == list(MANAGEMENT_COMMUNICATION_CATEGORIES),
            "management communication categories are missing or out of order",
        )
        observed_target_ids: set[str] = set()
        for record in communications:
            require(
                record.get("status") in MANAGEMENT_COMMUNICATION_STATUSES,
                f"invalid management communication status: {record.get('category')}",
            )
            require(
                isinstance(record.get("conclusion"), str)
                and record["conclusion"].strip(),
                f"management communication conclusion is required: {record.get('category')}",
            )
            require(
                set(record.get("source_ids", [])) <= source_ids,
                f"management communication contains unknown source: {record.get('category')}",
            )
            observed_target_ids.update(record.get("material_revenue_target_ids", []))
        require(isinstance(targets, list), "management target output must be a list")
        target_ids = {target.get("target_id") for target in targets}
        require(
            len(target_ids) == len(targets) and None not in target_ids,
            "management target IDs must be unique",
        )
        require(
            target_ids == observed_target_ids,
            "management communication and target output IDs do not match",
        )
        recomputed_target_counts = {
            "communications_checked": sum(
                record["status"] == "checked" for record in communications
            ),
            "targets_total": len(targets),
            "targets_modeled": sum(
                target.get("treatment") in {"modeled_scenario", "scenario_boundary"}
                for target in targets
            ),
            "targets_unmodeled": sum(
                target.get("treatment") not in {"modeled_scenario", "scenario_boundary", "independent_benchmark"}
                for target in targets
            ),
        }
        benchmark_count = sum(target.get("treatment") == "independent_benchmark" for target in targets)
        if benchmark_count:
            recomputed_target_counts["targets_independent_benchmarks"] = benchmark_count
        require(
            counts == recomputed_target_counts,
            "management target coverage counts mismatch",
        )
        for target in targets:
            target_id = target["target_id"]
            require(
                target.get("treatment") in MANAGEMENT_TARGET_TREATMENTS,
                f"invalid management target treatment: {target_id}",
            )
            comparisons = target.get("scenario_comparison")
            require(
                isinstance(comparisons, dict),
                f"management target scenario comparison must be an object: {target_id}",
            )
            if result["schema_version"] in ({"3.2", "3.3"} | BOUND_INPUT_SCHEMA_VERSIONS):
                require(
                    target.get("measurement_basis")
                    in MANAGEMENT_TARGET_MEASUREMENT_BASES,
                    f"invalid management target measurement basis: {target_id}",
                )
                require(
                    isinstance(target.get("measurement_periods"), list),
                    f"invalid management target measurement periods: {target_id}",
                )
            if is_typed_target(target):
                # Same withholding rule as the legacy branch: the typed owner
                # ignores `scenario_comparison`, so stripping it cannot change
                # a genuine result, while it denies an echo-shaped wrapper the
                # artifact's own verdicts.
                expected_rows = compare_target_measurement(
                    dict(target, scenario_comparison=None),
                    _model_view_without_comparison_rows(result),
                )
                require(
                    comparisons == expected_rows,
                    f"typed management target comparison recomputation mismatch: {target_id}",
                )
                _require_target_decision_identity(comparisons, expected_rows, target_id)
                continue
            if target["treatment"] in {"modeled_scenario", "scenario_boundary", "independent_benchmark"}:
                require(
                    set(comparisons) == set(target.get("mapped_scenarios", [])),
                    f"management target scenario comparison mismatch: {target_id}",
                )
                # Independent input binding first: the row is rebuilt from the
                # result's own revenue paths and the target's declared periods,
                # so a fabricated row cannot be laundered by re-running the
                # owner on the fabricated value. Only after that binding holds
                # is the owner's decision compared.
                for scenario, comparison in comparisons.items():
                    # Schema 3.1 published a four-key comparison row; 3.2+
                    # added the measurement basis/periods/period values. Both
                    # shapes are frozen and neither may gain or lose a key.
                    expected_keys = (
                        LEGACY_COMPARISON_ROW_KEYS_31
                        if result["schema_version"] == "3.1"
                        else LEGACY_COMPARISON_ROW_KEYS
                    )
                    require(
                        set(comparison) == expected_keys,
                        f"management target comparison row shape mismatch: {target_id}/{scenario}",
                    )
                    if target["scope"]["type"] == "company":
                        revenue_path = result["consolidated_forecast"][scenario][
                            "annual_revenue"
                        ]
                    else:
                        revenue_path = effective_revenue_path(
                            segment_index[target["scope"]["name"]], scenario
                        )
                    if result["schema_version"] == "3.1":
                        periods = [target["target_period"]]
                        year = str(int(target["target_period"][2:]))
                        modeled_value = float(revenue_path[year])
                    else:
                        periods = target["measurement_periods"]
                        period_values = {
                            period: float(revenue_path[period[2:]])
                            for period in periods
                        }
                        require(
                            comparison.get("measurement_basis")
                            == target["measurement_basis"],
                            f"management target comparison basis mismatch: {target_id}/{scenario}",
                        )
                        require(
                            comparison.get("measurement_periods") == periods,
                            f"management target comparison periods mismatch: {target_id}/{scenario}",
                        )
                        require(
                            comparison.get("modeled_period_values") == period_values,
                            f"management target period values mismatch: {target_id}/{scenario}",
                        )
                        modeled_value = (
                            sum(period_values.values())
                            if target["measurement_basis"] == "cumulative_periods"
                            else period_values[periods[0]]
                        )
                    require(
                        math.isclose(
                            modeled_value,
                            float(comparison["modeled_value"]),
                            rel_tol=1e-9,
                            abs_tol=1e-9,
                        ),
                        f"management target modeled value mismatch: {target_id}/{scenario}",
                    )
                    target_value = float(target["comparison_value"])
                    require(
                        math.isclose(
                            target_value,
                            float(comparison["target_value"]),
                            rel_tol=1e-9,
                            abs_tol=1e-9,
                        ),
                        f"management target comparison value mismatch: {target_id}/{scenario}",
                    )
                # The decision itself is re-derived by the one owner from the
                # report's OWN reading of the model, then compared row by row.
                # The published rows are withheld from BOTH arguments — the
                # target's own `scenario_comparison` and the same field inside
                # `result["management_target_coverage"]` — so an echo wrapper
                # that derives its return value from the artifact under check
                # (the shape three adversarial reviews used) has no published
                # answer left to read and fails closed.
                # Every field the owner actually needs — revenue paths,
                # parameters, schema, currency — is untouched by this view;
                # only the comparison verdicts are removed.
                expected_rows = compare_target_measurement(
                    dict(target, scenario_comparison=None),
                    _model_view_without_comparison_rows(result),
                    periods=[target["target_period"]]
                    if result["schema_version"] == "3.1"
                    else target["measurement_periods"],
                )
                require(
                    set(comparisons) <= set(expected_rows),
                    f"management target comparison scenario set mismatch: {target_id}",
                )
                _require_target_decision_identity(comparisons, expected_rows, target_id)
                for scenario, comparison in comparisons.items():
                    expected_row = expected_rows[scenario]
                    actual_ratio = comparison["attainment_ratio"]
                    expected_ratio = expected_row["attainment_ratio"]
                    require(
                        (actual_ratio is None) == (expected_ratio is None)
                        and (
                            actual_ratio is None
                            or math.isclose(
                                float(actual_ratio),
                                float(expected_ratio),
                                rel_tol=1e-9,
                                abs_tol=1e-9,
                            )
                        ),
                        f"management target attainment mismatch: {target_id}/{scenario}",
                    )
            else:
                require(
                    not comparisons,
                    f"unmodeled management target cannot contain scenario comparisons: {target_id}",
                )
                expected_gap_prefix = f"management_target:{target_id}:"
                require(
                    any(
                        str(gap).startswith(expected_gap_prefix)
                        for gap in result.get("data_gaps", [])
                    ),
                    f"unmodeled management target gap missing from output: {target_id}",
                )
        # Bind forecast targets and original communication inputs after
        # the specific per-field checks. Scope diagnostics are derived views
        # and may evolve on a genuine archive without restating the forecast.
        # The 3.1-3.3 ledger predates some current mandatory fields.
        if data is not None and (data.get("audit_communication_coverage") or
                                 any(is_typed_target(t) for t in data.get("management_targets", [])) or
                                 any(c.get("checked_scope") is not None for c in data.get("management_communication_coverage", [])) or
                                 (data.get("management_targets") and
                                  result["schema_version"] not in {"3.1", "3.2", "3.3"})):
            checked = validate_management_target_coverage(
                data, {s["source_id"]: s for s in result["sources"]}, parameter_index,
                {c["claim_id"]: c for c in result["evidence_claims"]}, parse_iso_date(result["as_of_date"], "as_of_date"),
            )
            expected = add_management_target_analysis({"management_target_coverage": checked,
                                                       "parameter_index": parameter_index}, result)
            authored = data["management_communication_coverage"]
            require(
                management_ledger_content(target_coverage, authored) == management_ledger_content(expected, authored),
                "typed management coverage/input binding mismatch",
            )
    return {**coverage, "missing_dimensions": missing_dimensions}
